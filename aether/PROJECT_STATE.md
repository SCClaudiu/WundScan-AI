# AETHER – Projektstand

Stand: 22.12.2026 · Version 0.1.0 · Branch `claude/bold-dirac-zfy7uv` · Ordner `aether/`

## Ausgangslage

Im Repository `SCClaudiu/WundScan-AI` lag nur eine leere README. Der frühere Python-Prototyp (vier Rollen, GPT/Claude, JSON),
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
| 🟡 | PDF | leere/gescannte Seiten werden abgewiesen; echte PDF-Dokumente noch nicht erprobt |
| 🔴 | Übernahme des alten Prototyps | Dateien fehlen |
| 🔴 | Abgleich mit der bestehenden Statusseite | deren erwartetes JSON-Format ist unbekannt |
| ⚪ | Rückfragen im Chat mit Bezug auf frühere Ergebnisse | jeder Auftrag steht derzeit für sich |
| ⚪ | Lange Dokumente in Abschnitte teilen | derzeit klare Fehlermeldung bei Überlänge |
| ⚪ | OCR, Word-Export der Ergebnisse, Datenbankverschlüsselung, Löschfunktion/-fristen | |
| ⚪ | Internetrecherche durch ANALYST, getrennte Browserprofile | |

## Nächste Runde – Vorschlag

1. Auf dem Mac installieren, `aether check` und das Beispiel mit `qwen3.5:9b` ausführen, Zeiten und Speicher notieren.
2. Alten Prototyp und Statusseite bereitstellen; Format von `export.py` anpassen.
3. Löschfunktion für Projekte samt Dokumenttexten (wichtig vor echten Daten).
4. Abschnittsweise Analyse langer Dokumente.
5. Chat-Rückfragen zu bestehenden Ergebnissen.

## Regeln für die Weiterentwicklung

- Modellzugriff nur über `providers/router.py`; dort sitzen alle Datenschutzregeln.
- Felder in `export.py` nur ergänzen, wenn sie keinen Inhalt tragen können; `test_export_is_a_whitelist` anpassen.
- Neue Prompts immer mit echtem Modell prüfen: Der Simulator zeigt keine Modellfehler.
- Das Repository ist **öffentlich**: keine echten Dokumente, Datenbanken oder Schlüssel einchecken.
