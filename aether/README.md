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
```

Ergebnisse liegen im Datenordner unter `ergebnisse/<Lauf>/` (`ergebnis.md`, `pruefbericht.md`, `uebergaben.json`).

## Tests

```bash
.venv/bin/pip install -e '.[gui,cloud,dev]'
.venv/bin/pytest                                         # ohne Modell, unter einer Minute
AETHER_ECHT=1 .venv/bin/pytest -m ollama -s              # echte Modellaufrufe
```

Weiteres: [Architektur](docs/ARCHITEKTUR.md) · [Testergebnisse](docs/TESTERGEBNISSE.md) · [Projektstand](PROJECT_STATE.md) · [Änderungen](CHANGELOG.md)

**Wichtig:** AETHER ersetzt keine fachliche Prüfung. Pflegerische und medizinische Ergebnisse immer selbst kontrollieren.
Echte Patientendaten niemals in dieses (öffentliche) Repository legen.
