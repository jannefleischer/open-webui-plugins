---
name: taiga-import
description: Trägt Projektproposals aus den "Funding Call Radar"-Mails als User Stories in ein Taiga-Board ein. Nutzen, wenn eine Radar-Mail (oder eine ähnliche Liste mit Titel/Status/Deadline/Quelle) nach Taiga übernommen, ein Board-Layout ausgelesen oder ein bestehender Import wiederholt werden soll.
---

# Proposals aus der Radar-Mail nach Taiga importieren

Wandelt die Stichpunktliste einer „Funding Call Radar ILS GuM"-Mail in User Stories im
Taiga-Board um — ein Eintrag = eine Story, standardmäßig in der Spalte für neu
Eingegangenes. Nutzt die beiden Tool-Funktionen `inspect_taiga_project` und
`import_taiga_stories` aus dem Tool **Taiga Funding Call Radar Importer** — beide direkt
aufrufen, kein Shell-Zugriff nötig oder verfügbar.

## Ablauf

1. **Zugang prüfen.** Das Tool braucht ein `taiga_token` in seinen Valves (Workspace →
   Tools → Taiga Funding Call Radar Importer → Valves), ein Application-Token des
   Bot-Accounts (z.B. `gumservices`), das nicht abläuft. Das ist Admin-Konfiguration, kein
   Chat-Schritt — schlägt `inspect_taiga_project` mit "Kein Taiga-Token konfiguriert" fehl,
   den Nutzer darauf hinweisen statt es selbst zu setzen. Keycloak-/OpenID-Nutzer können
   sich nicht per Application-Token authentifizieren, es muss ein lokaler Taiga-Account
   sein. Token nie im Chat wiederholen oder in eine Story-Beschreibung schreiben.

2. **Board-Struktur auslesen** — bevor irgendetwas geschrieben wird, `inspect_taiga_project`
   mit dem Projekt-Slug aufrufen. Das liefert Projekt-ID, alle Kanban-Spalten, Swimlanes und
   Custom Attributes. Die exakten Namen aus dieser Ausgabe für `status`, `status_soon` und
   `swimlane` verwenden — nicht raten oder abkürzen. Der Slug ist nur der letzte Pfadteil der
   Projekt-URL.

   Stand 11.08.2026 im Zielprojekt `23xxx-proposals-collection-testpilot`: Spalten
   `Ideas, no funding`, **`Newly arrived`** (Ziel für neue Einträge),
   `Deadline soon (<3w)`, `working on`, `out-of-scope-candidate`,
   `done-and-in-waiting-for-response`, `Done + not relevant anymore`, `trash / untouched`.
   Swimlanes u.a. `Email Droppings`, `GuM solo`, `With external partners`.
   **Keine Custom Attributes** — `use_custom_attributes` daher aktuell nicht setzen.
   Trotzdem bei jedem Lauf `inspect_taiga_project` aufrufen: das Team ändert das Board.

3. **Mail-Text in JSON umwandeln.** Der Nutzer fügt den Text der Radar-Mail (oder einen
   Ausschnitt daraus) direkt in den Chat ein — es gibt keinen Datei- oder Bash-Zugriff, das
   Modell parst selbst. Jeden Stichpunkt in ein JSON-Objekt überführen (Felder siehe unten),
   Ergebnis als kompaktes JSON-Array für `items_json` sammeln. Regeln:
   - Deutsche Datumsangaben (`11.08.2026`) nach `YYYY-MM-DD` umsetzen.
   - Uhrzeiten und Unschärfen (`vermutlich`, `Tagesende`, widersprüchliche Fristen)
     gehören in `deadline_text`, nicht in `deadline`. Bei zwei konkurrierenden Fristen
     die **frühere** als `deadline` setzen und den Konflikt in `deadline_text` festhalten.
   - Zeitspannen (`17.–20.07.2026`) als Text in `veroeffentlichungsdatum` lassen.
   - Fehlende Angaben (`nicht angegeben`) weglassen statt als Text zu übernehmen.
   - Ist die Mail als Anhang (z.B. `.msg`) hochgeladen statt als Text eingefügt, den Nutzer
     bitten, den Text der Mail direkt in den Chat zu kopieren — dieses Tool liest keine
     Anhänge.

4. **Trockenlauf**, Ausgabe prüfen, dann echt importieren:
   `import_taiga_stories(project_slug=…, items_json=…, status="<Spalte>", dry_run=True)`
   aufrufen, das Ergebnis dem Nutzer zeigen. Erst nach Bestätigung mit `dry_run=False`
   wiederholen — sonst wird nichts geschrieben. `swimlane` und `use_custom_attributes` nur
   setzen, wenn Schritt 2 sie tatsächlich gezeigt hat. Mit `!` markierte Zeilen im Ergebnis
   gehen in die Dringend-Spalte (siehe unten) — die Verteilung vor dem echten Lauf
   gegenprüfen.

5. **Ergebnis berichten**: Anzahl angelegt/übersprungen und die Stories, bei denen die
   Mail unklar war.

## Eingabeformat (`items_json`)

```json
[
  {
    "titel": "Mobilität in Deutschland 2028",
    "radar_status": "Go",
    "veroeffentlichungsdatum": "17.–20.07.2026",
    "deadline": "2026-08-19",
    "deadline_text": "19.08.2026, 12:00",
    "zweck": "Bundesweite Mobilitätserhebung, Regionalisierung, Tracking und Indikatorik",
    "quelle": "BASt",
    "quelle_url": "https://www.evergabe-online.de/...",
    "vergabe_id": "876558",
    "naechster_schritt": "Konsortialentscheidung und Referenzcheck",
    "unsicherheiten": "Budget, Lose und Datenschutzanforderungen",
    "custom": { "Fördergeber": "BASt" }
  }
]
```

Pflicht ist nur `titel`. `custom` wird ausschließlich mit `use_custom_attributes=True`
ausgewertet und nach Attributnamen gematcht; unbekannte Namen werden still ignoriert.

## Abbildung auf Taiga

| Radar-Feld | Taiga |
| --- | --- |
| `titel` | `subject` |
| `quelle_url` | **Als Überschrift ganz oben in der `description`** — direkt anklickbar, ohne Scrollen. Fehlt der Link, steht dort die Quelle mit dem Hinweis, dass die Mail keinen mitgeliefert hat. |
| alle übrigen Felder | `description` als Markdown-Liste darunter |
| `deadline` | `due_date` (Datum, ohne Uhrzeit) — **steuert zugleich die Zielspalte** |
| `deadline_text` | `due_date_reason` |
| `radar_status`, `quelle` | Tags (`radar-go`, `bast`, …) plus `funding-call-radar` |
| Titel-Hash | `external_reference` — dient dem Dedupe |

### Zielspalte nach Frist

Einträge mit einer Frist in den nächsten **21 Tagen** (einschließlich bereits
verstrichener) landen direkt in `status_soon` statt in `status`. Alles Spätere geht nach
`status`. Steuerbar über `status_soon` und `soon_days`; `soon_days=0` bzw. leeres
`status_soon` schaltet die Aufteilung praktisch ab.

Der Zweck ist, dass niemand den Eingang durchsehen muss, um zu merken, dass eine Frist
morgen abläuft. Der Dry-Run markiert die betroffenen Zeilen mit `!` und zählt sie am Ende.

Der **Radar-Status** (`Go` / `Beobachten bis Go`) ist dagegen bewusst ein Tag und keine
Kanban-Spalte: die Spalte bildet den internen Bearbeitungsstand ab, den das Team selbst
weiterzieht. Ein erneuter Import darf sie nicht zurücksetzen.

## Wiederholte Läufe

Der Import ist idempotent: Vor dem Schreiben werden alle vorhandenen Stories geladen und
Einträge übersprungen, deren `external_reference`-Schlüssel oder normalisierter Titel schon
existiert. Eine Radar-Mail kann also gefahrlos mehrfach eingelesen werden — es kommen nur
die neuen Punkte dazu.

Bestehende Stories werden **nicht** aktualisiert. Wenn sich eine Frist ändert, ist das eine
bewusste manuelle Entscheidung; melde solche Fälle, statt sie zu überschreiben.

## API-Details (Hintergrund, für Fehlersuche)

Taiga-API-Basis konfigurierbar über die Tool-Valve `taiga_url` (Default
`https://taiga.ils-geomonitoring.de/api/v1`). Offizielle Doku: https://docs.taiga.io/api.html

- **Auth**: Application-Token, Header `Authorization: Application <token>` (kein `Bearer`).
- **Listen sind paginiert** (Default 30) — das Tool setzt intern `x-disable-pagination: True`,
  relevant nur bei Fehlersuche gegen die rohe API.
- **Custom Attributes** hängen nicht am Story-Objekt: Werte werden zweistufig per
  `GET`/`PATCH userstories/custom-attributes-values/<id>` gesetzt, `version` ist dabei
  Pflicht (Optimistic Concurrency Control) und wird vom Tool automatisch mitgeführt.
- **Bulk-Import ungeeignet**: `POST /userstories/bulk_create` akzeptiert nur einen
  Titel-String pro Zeile ohne Beschreibung/Tags/Fristen — deshalb legt das Tool jede Story
  einzeln an.
- **Dedupe hat keinen Server-Filter**: `external_reference` ist ein freies String-Array;
  der Abgleich mit vorhandenen Stories passiert lokal im Tool vor jedem Import.
