# AETHER

Lokales Vier-Agenten-System mit Desktop-Oberfläche. Du gibst THANOS einen Auftrag; THANOS verteilt ihn an
ANALYST, VERIFIER und EDITOR, lässt gegenprüfen und legt dir Ergebnis und Prüfbericht vor.

| Agent | Aufgabe |
|---|---|
| THANOS | Planung, Koordination, Abschlussprüfung (Auditor) |
| ANALYST | Erkenntnisse mit wörtlichem Beleg, mehrere Teilaufgaben parallel |
| VERIFIER | prüft Entwurf und Endergebnis unabhängig, zusätzlich fester Regelabgleich |
| EDITOR | erstellt und korrigiert das Endprodukt |

## Schnellstart (macOS)

1. [Installation](docs/INSTALLATION_MACOS.md) einmalig durchführen.
2. `start.command` doppelklicken.
3. „+ Quelle“ und „+ Entwurf“ hinzufügen, Auftrag schreiben, „Start“.

Zum Kennenlernen ohne Modell: Modus **TEST** wählen (Antworten sind simuliert und so gekennzeichnet).

## Kommandozeile

```bash
.venv/bin/aether check                                  # Ollama, Modelle, Arbeitsspeicher
.venv/bin/aether run "Prüfe den Entwurf gegen die Quelle und korrigiere ihn." \
    --quelle beispiele/quelle.txt --entwurf beispiele/entwurf.txt
.venv/bin/aether status
.venv/bin/aether resume                                 # neuesten unterbrochenen Lauf fortsetzen
.venv/bin/aether --modus TEST run "Test"                # simuliert
.venv/bin/aether frage "Warum wurde die Temperatur geändert?"   # Rückfrage zum neuesten Ergebnis
.venv/bin/aether ueberarbeiten "Bitte auf drei Sätze kürzen."    # Ergebnis ändern, wird wieder voll geprüft
.venv/bin/aether projekte                               # gespeicherte Projekte
.venv/bin/aether loeschen <Projekt>                     # Projekt samt Texten und Ergebnissen löschen
```

Ergebnisse liegen im Datenordner unter `ergebnisse/<Lauf>/` (`ergebnis.md`, `pruefbericht.md`, `uebergaben.json`).

## Lange Dokumente, Rückfragen, Überarbeiten, Löschen

- **Lange Quellen** werden automatisch geteilt. ANALYST liest jeden Abschnitt, die übrigen Agenten erhalten passende wörtliche
  Auszüge. Der Prüfbericht weist darauf hin. Der **Entwurf** muss kurz genug sein, um am Stück bearbeitet zu werden
  (rund 14 000 Zeichen bei `num_ctx = 16384`), sonst bricht der Auftrag nach der Planung mit einer klaren Meldung ab.
- **Rückfragen** beantwortet THANOS anhand von Dokumenten, Ergebnis und Befunden. Das Ergebnis bleibt unverändert. Nicht belegte Werte
  und nicht auffindbare Zitate werden mit ⚠ markiert.
- **Überarbeiten** führt einen Änderungswunsch als neuen Auftrag aus, wieder mit voller Prüfung gegen die Quellen.
- **Widersprechen sich Quellen**, nennt AETHER beide Angaben und bittet dich um Klärung.
- **Löschen** entfernt Dokumenttexte, Zwischenschritte, Chat und Ergebnisse eines Projekts. Originaldateien bleiben. Sicherungen wie
  Time Machine und vom Laufwerk selbst zurückgehaltene Blöcke kann AETHER nicht löschen; dagegen hilft FileVault.

## Tests

```bash
.venv/bin/pip install -e '.[gui,cloud,dev]'
.venv/bin/pytest                                         # ohne Modell, unter einer Minute
AETHER_ECHT=1 .venv/bin/pytest -m ollama -s              # echte Modellaufrufe
.venv/bin/python tests/qualitaet/bewerten.py --modell qwen3.5:9b   # drei Fälle mit eingebauten Fehlern, mit Punktzahl und Zeiten
```

Weiteres: [Architektur](docs/ARCHITEKTUR.md) · [Entwicklungsbericht](docs/ENTWICKLUNGSBERICHT.md) · [Testergebnisse Runde 1](docs/TESTERGEBNISSE.md) · [Projektstand](PROJECT_STATE.md) · [Änderungen](CHANGELOG.md)

**Wichtig:** AETHER ersetzt keine fachliche Prüfung. Pflegerische und medizinische Ergebnisse immer selbst kontrollieren.
Echte Patientendaten niemals in dieses (öffentliche) Repository legen.
