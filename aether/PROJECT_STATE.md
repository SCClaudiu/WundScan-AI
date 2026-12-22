# AETHER – Projektstand

Stand: 22.12.2026 · Version 0.2.0 · Branch `claude/bold-dirac-zfy7uv` · Ordner `aether/`

## Ausgangslage

Der Hauptzweig `main` enthält nur eine leere README. Die Zweige `master` (WundScan-AI-Weboberfläche, Streamlit-App, Kairos) und
`claude/local-ai-agent-setup-6Vdgn` (lokale Wundbild-Beurteilung mit Ollama) enthalten **WundScan-AI, nicht AETHER**. Sie wurden in
Runde 1 übersehen, in Runde 2 durchgesehen und nicht verändert. Der frühere Python-Prototyp (vier Rollen, GPT/Claude, JSON),
seine Beispieldateien und die AETHER-Statusseite waren weder hier noch über die Google-Drive-Suche auffindbar. Deshalb wurde
**nichts übernommen**, sondern neu gebaut. Die Beispieldateien in `beispiele/` sind nach der Beschreibung im Auftrag
nachgebildet (39,3 °C / 38,3 °C, Paracetamol, Antibiotikum).

## Status

✅ implementiert und erfolgreich getestet · 🟡 implementiert, nicht vollständig getestet · 🔴 Fehler/Blocker · ⚪ ausstehend

| | Baustein | Anmerkung |
|---|---|---|
| ✅ | Orchestrator, vier Rollen, Übergabeformat, Parallelität, max. 3 Korrekturrunden | simuliert und mit echtem Modell |
| ✅ | Ollama lokal, automatische Modellauswahl | Linux/CPU, Ollama 0.40.25, siehe TESTERGEBNISSE |
| ✅ | Checkpoints und Wiederaufnahme nach hartem Abbruch | auch mit echtem Modell |
| ✅ | Regelabgleich Zahlen/Arzneimittel | Grenzen siehe ARCHITEKTUR |
| ✅ | `dashboard.json` ohne Inhalte | Anpassung an die Statusseite steht aus |
| ✅ | Kommandozeile, Startdatei | auf Linux getestet |
| 🟡 | macOS: `start.command`, Oberfläche, Schlüsselbund, Leistung auf M4 Pro | hier kein Mac verfügbar |
| 🟡 | Desktop-Oberfläche | automatisch ohne Bildschirm getestet, noch nicht von Hand auf einem Mac |
| 🟡 | OpenAI/Anthropic, HYBRID, CLOUD | SDK-Anfragen gegen lokalen Nachbau geprüft, **kein** echter Cloud-Aufruf |
| 🟡 | PDF | gescannte Seiten werden abgewiesen; **ein** echtes PDF (Merkblatt aus `master`) wurde richtig gelesen |
| 🔴 | Übernahme des alten Prototyps | Dateien fehlen |
| 🔴 | Abgleich mit der bestehenden Statusseite | deren erwartetes JSON-Format ist unbekannt |
| 🟡 | Lange Quellen | Ablauf getestet; Qualität nur an **einem** fiktiven Pflegebericht (12 700 Zeichen) erprobt |
| 🟡 | Rückfragen zum Ergebnis | Technik getestet; Antworten des Modells können falsch sein (siehe TESTERGEBNISSE) |
| ✅ | Projekte vollständig löschen | auch Rohbytes in Datenbank und WAL geprüft |
| ✅ | Speicherschutz für Ollama | Entladen mit echtem Ollama geprüft; Schwelle 4 GB auf dem Mac noch nicht erprobt |
| ⚪ | Lange **Entwürfe** (über rund 14 000 Zeichen) | klare Fehlermeldung nach der Planung |
| ⚪ | „Ergebnis überarbeiten“ aus dem Chat heraus | dafür ist derzeit ein neuer Auftrag nötig |
| ⚪ | OCR, Word-Export der Ergebnisse, Datenbankverschlüsselung, Löschfristen | |
| ⚪ | Internetrecherche durch ANALYST, getrennte Browserprofile | |

## Nächste Runde – Vorschlag

1. Auf dem Mac installieren, `aether check` und das Beispiel mit `qwen3.5:9b` ausführen, Zeiten und Speicher notieren.
2. Alten Prototyp und Statusseite bereitstellen; Format von `export.py` anpassen.
3. Mehr Testfälle mit bekannten Fehlern (verschiedene Berichte, Modelle), um die Erkennungsquote zu messen statt zu schätzen.
4. Regelabgleich nach Datum/Eintrag statt über die ganze Quelle, damit vertauschte Werte auffallen.
5. Word-Export und „Ergebnis überarbeiten“.
6. Entscheiden, ob AETHER und WundScan-AI verbunden werden oder getrennte Repositories bekommen.

## Regeln für die Weiterentwicklung

- Modellzugriff nur über `providers/router.py`; dort sitzen alle Datenschutzregeln.
- Felder in `export.py` nur ergänzen, wenn sie keinen Inhalt tragen können; `test_export_is_a_whitelist` anpassen.
- Neue Prompts immer mit echtem Modell prüfen: Der Simulator zeigt keine Modellfehler.
- Das Repository ist **öffentlich**: keine echten Dokumente, Datenbanken oder Schlüssel einchecken.
