# 📋 Taiga Funding Call Radar Importer

Trägt Projektproposals aus "Funding Call Radar"-Mails automatisch als User Stories in ein
Taiga-Board ein. Der Nutzer fügt den Mailtext in den Chat ein, das Modell extrahiert die
Einträge, prüft die Board-Struktur, zeigt einen Dry-Run und importiert nach Bestätigung.

Ported from a [Claude Code Skill](https://docs.claude.com/en/docs/claude-code/skills) — the
original ran `taiga_import.py` via Bash with a CLI (`inspect` / `import` subcommands). Open
WebUI chat models have no shell access, so the same Taiga API logic now lives directly in a
`Tools` class the model calls as functions instead.

## Features

- Liest Kanban-Spalten, Swimlanes und Custom Attributes eines Taiga-Projekts aus
- Wandelt Freitext-Listen (Mail-Stichpunkte) in User Stories um — ein Eintrag = eine Story
- Idempotent: erkennt bereits importierte Einträge über `external_reference`/Titel und
  überspringt sie, bestehende Stories werden nie überschrieben
- Dringende Fristen (konfigurierbares Zeitfenster) landen automatisch in einer
  Eskalations-Spalte statt im Eingang
- Dry-Run-Modus zeigt die geplanten Änderungen, bevor irgendetwas geschrieben wird

## Components

| File | Type | Install location |
|------|------|-----------------|
| `tool.py` | Tool | Workspace → Tools |
| `SKILL.md` | Skill | Workspace → Skills |

Das **Tool** enthält den Taiga-API-Client (`inspect_taiga_project`, `import_taiga_stories`)
und hält den Application-Token in seinen Valves. Der **Skill** erklärt dem Modell das
Feld-Mapping (Mail → Taiga), die Deadline-Logik und wann welche Funktion aufgerufen wird.

## Setup

### 1. Tool installieren

1. Inhalt von `tool.py` kopieren
2. In Open WebUI: **Workspace → Tools → + Create New**, einfügen, **Save**
3. Im Tool die **Valves** öffnen und `taiga_token` setzen: ein Application-Token eines
   lokalen Taiga-Bot-Accounts (Taiga: **Settings → API → Generate new token**). Muss ein
   lokaler Account sein — Keycloak-/OpenID-Nutzer können sich nicht per Application-Token
   authentifizieren. `taiga_url` nur ändern, falls die Taiga-Instanz nicht unter
   `https://taiga.ils-geomonitoring.de/api/v1` läuft.

### 2. Skill installieren

1. Inhalt von `SKILL.md` kopieren (oder die Datei direkt in **Workspace → Skills**
   hineinziehen — Open WebUI liest `name:`/`description:` aus dem Frontmatter)
2. In Open WebUI: **Workspace → Skills → Create Skill**, einfügen, **Save**

### 3. Am Modell anhängen

1. **Admin Panel → Settings → Models** → Modell bearbeiten
2. Unter **Tools** den **Taiga Funding Call Radar Importer** aktivieren
3. Unter **Skills** den Skill **taiga-import** anhängen
4. **Function Calling** darf nicht auf `Legacy` stehen (Advanced Params) — `Default` und
   `Native` funktionieren beide
5. Save

## Usage

Mailtext der Funding-Call-Radar-Mail in den Chat einfügen und um Import bitten (z.B.
"Trag die Ausschreibungen aus dieser Mail in Taiga ein, Projekt
`23xxx-proposals-collection-testpilot`"). Das Modell liest zuerst die Board-Struktur aus,
zeigt einen Dry-Run zur Kontrolle und importiert erst nach Bestätigung wirklich.

## Unterschiede zum Original-Skill

- Kein `--env-file`, keine `TAIGA_USERNAME`/`TAIGA_PASSWORD`-Fallback-Anmeldung — nur
  Application-Token, als Tool-Valve statt Umgebungsvariable.
- Kein `.msg`-Parsing (`read_msg.py` fehlt hier und Tools haben keinen Dateizugriff auf
  Mail-Anhänge) — der Nutzer fügt den Mailtext direkt im Chat ein, das Modell parst ihn
  selbst anhand der Regeln im Skill.
- CLI-Subcommands `inspect`/`import` wurden zu den Tool-Funktionen
  `inspect_taiga_project`/`import_taiga_stories`, die das Modell direkt aufruft.
