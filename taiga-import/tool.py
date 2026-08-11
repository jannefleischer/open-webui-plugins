"""
title: Taiga Funding Call Radar Importer
author: jannefleischer
version: 1.0.0
description: Trägt Projektproposals aus "Funding Call Radar"-Mails als User Stories in ein Taiga-Board ein. Liest Board-Struktur (Status-Spalten, Swimlanes, Custom Attributes) aus und importiert Einträge idempotent, mit Dry-Run zuerst. Für die genaue Vorgehensweise/Feld-Mapping den zugehörigen Skill "taiga-import" nutzen.
"""

import hashlib
import json
import re
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta

from pydantic import BaseModel, Field

DEFAULT_URL = "https://taiga.ils-geomonitoring.de/api/v1"
# Marker im external_reference-Array; erkennt bereits importierte Stories wieder.
SOURCE_TAG = "funding-call-radar"


# --------------------------------------------------------------------------- API


class TaigaError(RuntimeError):
    pass


class _Taiga:
    def __init__(self, base_url, app_token):
        self.base = base_url.rstrip("/")
        # Application-Token: eigenes Auth-Schema, kein "Bearer" (external_apps/auth_backends.py)
        self.auth_header = f"Application {app_token}"

    def _request(self, method, path, payload=None, headers=None):
        url = path if path.startswith("http") else f"{self.base}/{path.lstrip('/')}"
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", self.auth_header)
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                body = resp.read().decode()
                return json.loads(body) if body else None
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode()[:800]
            raise TaigaError(f"{method} {url} -> HTTP {exc.code}: {detail}") from None
        except urllib.error.URLError as exc:
            raise TaigaError(f"{method} {url} -> {exc.reason}") from None

    def get(self, path, **params):
        if params:
            path = f"{path}?{urllib.parse.urlencode(params)}"
        # x-disable-pagination liefert alle Treffer in einer Antwort.
        return self._request("GET", path, headers={"x-disable-pagination": "True"})

    def post(self, path, payload):
        return self._request("POST", path, payload)

    def patch(self, path, payload):
        return self._request("PATCH", path, payload)

    def project_by_slug(self, slug):
        return self.get("projects/by_slug", slug=slug)

    def userstories(self, project_id):
        return self.get("userstories", project=project_id) or []

    def create_userstory(self, payload):
        return self.post("userstories", payload)

    def set_custom_attributes(self, story_id, values):
        """PATCH auf userstories/custom-attributes-values/<id>; version ist Pflicht (OCC)."""
        current = self.get(f"userstories/custom-attributes-values/{story_id}")
        merged = dict(current.get("attributes_values") or {})
        merged.update({str(k): v for k, v in values.items()})
        return self.patch(
            f"userstories/custom-attributes-values/{story_id}",
            {"attributes_values": merged, "version": current["version"]},
        )


# ------------------------------------------------------------------------ Mapping


def _normalize(text):
    text = unicodedata.normalize("NFKD", (text or "").lower())
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _dedupe_key(item):
    return f"{SOURCE_TAG}:{hashlib.sha1(_normalize(item['titel']).encode()).hexdigest()[:16]}"


def _slugify_tag(text, prefix=""):
    return f"{prefix}{re.sub(r'[^a-z0-9]+', '-', _normalize(text)).strip('-')}"


def _build_description(item):
    """Baut die Markdown-Beschreibung. Der Link steht ganz oben, damit man aus der
    Karte heraus direkt zur Ausschreibung kommt, ohne zu scrollen."""
    lines = []
    url = item.get("quelle_url")
    if url:
        label = item.get("quelle") or "Ausschreibung öffnen"
        lines.append(f"### 🔗 [{label}]({url})")
    elif item.get("quelle"):
        lines.append(f"### 🔗 {item['quelle']} _(kein direkter Link in der Radar-Mail)_")

    rows = [
        ("Status (Radar)", item.get("radar_status")),
        ("Veröffentlichungsdatum", item.get("veroeffentlichungsdatum")),
        ("Deadline/Frist", item.get("deadline_text") or item.get("deadline")),
        ("Zweck und Geo-Relevanz", item.get("zweck")),
        ("Primärquelle", item.get("quelle")),
        ("Vergabe-ID", item.get("vergabe_id")),
        ("Empfohlener nächster Schritt", item.get("naechster_schritt")),
        ("Offene Unsicherheiten", item.get("unsicherheiten")),
    ]
    lines += [f"**{label}:** {value}" for label, value in rows if value]
    lines.append("_Automatisch importiert aus dem Funding Call Radar ILS GuM._")
    return "\n\n".join(lines)


def _build_tags(item):
    tags = [SOURCE_TAG]
    if item.get("radar_status"):
        tags.append(_slugify_tag(item["radar_status"], prefix="radar-"))
    if item.get("quelle"):
        tags.append(_slugify_tag(item["quelle"]))
    return tags


def _is_due_soon(item, soon_days):
    """True, wenn die Frist innerhalb der nächsten soon_days liegt (oder schon vorbei)."""
    if not item.get("deadline"):
        return False
    try:
        deadline = date.fromisoformat(item["deadline"])
    except ValueError:
        return False
    return deadline <= date.today() + timedelta(days=soon_days)


def _build_payload(item, project_id, status_id, swimlane_id):
    payload = {
        "project": project_id,
        "subject": item["titel"][:500],
        "description": _build_description(item),
        "tags": _build_tags(item),
        "external_reference": [SOURCE_TAG, _dedupe_key(item)],
    }
    if status_id:
        payload["status"] = status_id
    if swimlane_id:
        payload["swimlane"] = swimlane_id
    if item.get("deadline"):
        payload["due_date"] = item["deadline"]  # Format: YYYY-MM-DD
        payload["due_date_reason"] = item.get("deadline_text") or "Abgabefrist"
    return payload


def _resolve_by_name(collection, wanted, kind):
    if not wanted:
        return None
    for entry in collection:
        if _normalize(entry["name"]) == _normalize(wanted):
            return entry["id"]
    names = ", ".join(repr(e["name"]) for e in collection)
    raise TaigaError(f"{kind} {wanted!r} nicht gefunden. Vorhanden: {names}")


# ------------------------------------------------------------------------- Tool


class Tools:
    class Valves(BaseModel):
        taiga_url: str = Field(
            default=DEFAULT_URL,
            description="Basis-URL der Taiga-API, z.B. https://taiga.example.com/api/v1",
        )
        taiga_token: str = Field(
            default="",
            description=(
                "Application-Token des Taiga-Bot-Accounts (Taiga: Settings -> API -> "
                "Generate new token). Läuft nicht ab, im Unterschied zu Login-Sessions. "
                "Muss ein lokaler Taiga-Account sein - Keycloak-/OpenID-Nutzer können sich "
                "nicht per Application-Token authentifizieren."
            ),
        )

    def __init__(self):
        self.valves = self.Valves()
        self.citation = False

    def _client(self):
        if not self.valves.taiga_token:
            raise TaigaError(
                "Kein Taiga-Token konfiguriert. Bitte in Workspace -> Tools -> "
                "Taiga Funding Call Radar Importer -> Valves das Feld taiga_token setzen."
            )
        return _Taiga(self.valves.taiga_url, self.valves.taiga_token)

    async def inspect_taiga_project(self, project_slug: str, __event_emitter__=None) -> str:
        """
        Liest die Struktur eines Taiga-Projekts aus: Projekt-ID, Kanban-Spalten (Status),
        Swimlanes und Custom Attributes für User Stories, plus Anzahl vorhandener Stories.
        IMMER vor einem Import aufrufen, auch wenn das Board schon bekannt scheint - Teams
        ändern Spalten und Swimlanes. Die zurückgegebenen Namen exakt (nicht abgekürzt oder
        geraten) an import_taiga_stories übergeben.

        :param project_slug: Der Projekt-Slug, letzter Teil der Taiga-Projekt-URL (z.B. "23xxx-proposals-collection-testpilot").
        :return: Formatierte Übersicht über Status-Spalten, Swimlanes, Custom Attributes und Story-Anzahl.
        """
        if __event_emitter__:
            await __event_emitter__(
                {"type": "status", "data": {"description": f"Lese Taiga-Projekt {project_slug}...", "done": False}}
            )
        try:
            api = self._client()
            project = api.project_by_slug(project_slug)
            lines = [f"Projekt: {project['name']} (id={project['id']}, slug={project['slug']})", ""]

            lines.append("User-Story-Status (Kanban-Spalten):")
            for status in project.get("us_statuses", []):
                default = "  <- default" if status["id"] == project.get("default_us_status") else ""
                lines.append(f"  [{status['id']}] {status['name']}{default}")

            swimlanes = api.get("swimlanes", project=project["id"]) or []
            lines.append("")
            lines.append("Swimlanes:" if swimlanes else "Swimlanes: (keine)")
            for lane in swimlanes:
                lines.append(f"  [{lane['id']}] {lane['name']}")

            attrs = api.get("userstory-custom-attributes", project=project["id"]) or []
            lines.append("")
            lines.append("Custom Attributes (User Stories):" if attrs else "Custom Attributes: (keine)")
            for attr in attrs:
                lines.append(f"  [{attr['id']}] {attr['name']} [{attr['type']}]")

            stories = api.userstories(project["id"])
            lines.append("")
            lines.append(f"Vorhandene User Stories: {len(stories)}")

            if __event_emitter__:
                await __event_emitter__(
                    {"type": "status", "data": {"description": "Board-Struktur gelesen.", "done": True}}
                )
            return "\n".join(lines)
        except TaigaError as exc:
            if __event_emitter__:
                await __event_emitter__(
                    {"type": "status", "data": {"description": "Fehler beim Lesen des Boards.", "done": True}}
                )
            return f"Fehler: {exc}"

    async def import_taiga_stories(
        self,
        project_slug: str,
        items_json: str,
        status: str,
        status_soon: str = "Deadline soon (<3w)",
        soon_days: int = 21,
        swimlane: str = "",
        use_custom_attributes: bool = False,
        dry_run: bool = True,
        __event_emitter__=None,
    ) -> str:
        """
        Importiert eine Liste von Proposal-Einträgen als User Stories in ein Taiga-Board.
        Idempotent: Einträge mit bereits vorhandenem external_reference-Schlüssel oder
        normalisiertem Titel werden übersprungen, bestehende Stories werden nie verändert.
        IMMER zuerst mit dry_run=True aufrufen, das Ergebnis dem Nutzer zeigen, und erst nach
        Bestätigung mit dry_run=False wiederholen. status/status_soon/swimlane müssen exakt
        den Namen aus inspect_taiga_project entsprechen (nicht raten).

        :param project_slug: Projekt-Slug (siehe inspect_taiga_project).
        :param items_json: JSON-Array von Objekten mit Pflichtfeld "titel". Weitere Felder: radar_status,
            veroeffentlichungsdatum, deadline (YYYY-MM-DD), deadline_text, zweck, quelle, quelle_url,
            vergabe_id, naechster_schritt, unsicherheiten, custom (Objekt Attributname -> Wert).
        :param status: Name der Ziel-Kanban-Spalte für neue Einträge (aus inspect_taiga_project).
        :param status_soon: Name der Spalte für Einträge mit Frist innerhalb von soon_days Tagen.
        :param soon_days: Ab wie vielen Tagen Restfrist ein Eintrag als dringend gilt und in status_soon statt status landet.
        :param swimlane: Name der Ziel-Swimlane, leer lassen wenn das Projekt keine Swimlanes nutzt oder keine gewünscht ist.
        :param use_custom_attributes: Wenn true, wird das "custom"-Feld jedes Eintrags auf die Custom Attributes des Projekts gemappt (nach Namen, unbekannte Namen werden ignoriert).
        :param dry_run: Wenn true, wird nichts geschrieben, nur eine Vorschau der geplanten Änderungen zurückgegeben.
        :return: Bericht mit Anzahl angelegter/übersprungener Einträge und den einzelnen Zeilen (mit "!" markiert bei dringender Frist).
        """
        if __event_emitter__:
            await __event_emitter__(
                {
                    "type": "status",
                    "data": {
                        "description": "Prüfe Import (Dry-Run)..." if dry_run else "Importiere nach Taiga...",
                        "done": False,
                    },
                }
            )
        try:
            items = json.loads(items_json)
            if not isinstance(items, list):
                raise TaigaError("items_json muss ein JSON-Array von Objekten sein.")

            api = self._client()
            project = api.project_by_slug(project_slug)
            statuses = project.get("us_statuses", [])
            status_id = _resolve_by_name(statuses, status, "Status")
            soon_status_id = _resolve_by_name(statuses, status_soon, "Status") if status_soon else None
            swimlanes = api.get("swimlanes", project=project["id"]) or []
            swimlane_id = _resolve_by_name(swimlanes, swimlane, "Swimlane") if swimlane else None

            attr_ids = {}
            if use_custom_attributes:
                attrs = api.get("userstory-custom-attributes", project=project["id"]) or []
                attr_ids = {_normalize(a["name"]): a["id"] for a in attrs}

            # Bestandsabgleich: erst über external_reference, ersatzweise über den Titel.
            existing_refs, existing_subjects = set(), set()
            for story in api.userstories(project["id"]):
                for ref in story.get("external_reference") or []:
                    existing_refs.add(ref)
                existing_subjects.add(_normalize(story["subject"]))

            report = []
            created = skipped = soon = 0
            for item in items:
                key = _dedupe_key(item)
                if key in existing_refs or _normalize(item["titel"]) in existing_subjects:
                    report.append(f"  [skip]   {item['titel'][:70]}")
                    skipped += 1
                    continue

                # Dringende Fristen landen direkt in der Eskalationsspalte statt im Eingang.
                urgent = bool(soon_status_id) and _is_due_soon(item, soon_days)
                target_id = soon_status_id if urgent else status_id
                mark = "!" if urgent else " "
                soon += 1 if urgent else 0

                payload = _build_payload(item, project["id"], target_id, swimlane_id)
                if dry_run:
                    report.append(
                        f"  [dry]  {mark} {item.get('deadline') or '----------'}  {item['titel'][:60]}"
                    )
                    created += 1
                    continue

                story = api.create_userstory(payload)
                report.append(
                    f"  [create]{mark} #{story['ref']:<4} {item.get('deadline') or '----------'}  {item['titel'][:60]}"
                )
                created += 1

                values = {
                    attr_ids[_normalize(name)]: value
                    for name, value in (item.get("custom") or {}).items()
                    if _normalize(name) in attr_ids and value
                }
                if values:
                    api.set_custom_attributes(story["id"], values)

            verb = "würden angelegt" if dry_run else "angelegt"
            summary = (
                f"{created} {verb} ({soon} davon dringend, Frist <= {soon_days} Tage, "
                f"in {status_soon!r}), {skipped} übersprungen (bereits vorhanden)."
            )
            if __event_emitter__:
                await __event_emitter__(
                    {
                        "type": "status",
                        "data": {
                            "description": "Dry-Run abgeschlossen." if dry_run else "Import abgeschlossen.",
                            "done": True,
                        },
                    }
                )
            return "\n".join(report + ["", summary])
        except (TaigaError, KeyError, json.JSONDecodeError) as exc:
            if __event_emitter__:
                await __event_emitter__(
                    {"type": "status", "data": {"description": "Fehler beim Import.", "done": True}}
                )
            return f"Fehler: {exc}"
