# Entwicklungsbericht – Nachtrunde, Version 0.3.0

Stand 23.12.2026. Testumgebung: Linux-Cloudcontainer, 4 CPU-Kerne, **keine GPU**, 16 GB RAM, Python 3.13, Ollama 0.40.25, `num_ctx = 8192`.

## Kurzfassung

- Alle vier Agenten arbeiten mit echten lokalen Modellen zusammen, auch nach einem harten Abbruch mitten im Schritt.
- `qwen3.5:9b` lieferte in allen drei Bewertungsfällen richtige Ergebnisse. Jeder Fall lief nur ein- bis zweimal; daraus folgt keine Erkennungsquote.
- **Auf deinem MacBook wurde nichts getestet.** Es war keine Verbindung vorhanden.

## 1. Drei Arten von Tests

| Art | Umfang | Ergebnis |
|---|---|---|
| **Simuliert** (Softwaretests, Antworten vorgegeben) | 219 Tests, darunter 40 zufällige Störungsläufe | **218 bestanden, 0 fehlgeschlagen, 1 übersprungen** (startet nur auf Wunsch ein echtes Modell) |
| **Echte Modelle** (Linux, nur CPU) | siehe Abschnitt 2 | siehe Abschnitt 2 |
| **Dein MacBook** | **0 Tests** | **nicht getestet** |

Cloud-Anbieter (OpenAI, Anthropic): kein echter Aufruf, keine Kosten. Nur Anfragen an einen lokalen Nachbau.

## 2. Echte Modelltests

„Punkte“ sind automatische Prüfungen des Endergebnisses auf eingebaute Fehler. Die Läufe fanden während der Entwicklung statt, also mit
unterschiedlichen Zwischenständen. Die Zeiten sind untereinander nur grob vergleichbar, weil der Container unterschiedlich schnell war.

| Modell | Fall | Status | Punkte | Dauer | Bemerkung |
|---|---|---|---|---|---|
| qwen3.5:9b | vertauschte Uhrzeiten und Dosis | fertig | 6/6 | 23 min | |
| qwen3.5:9b | widersprüchliche Quellen | 1. Lauf: Prüfung nötig; 2. Lauf: fertig | 5/5 | 25 min (1. Lauf) | Ergebnis in beiden Läufen richtig, THANOS lehnte zunächst grundlos ab. Im 2. Lauf wurde nach der Korrektur nur die Abschlussprüfung wiederholt |
| qwen3.5:9b | langes PDF (12 700 Zeichen) | fertig | 7/7 | 23 min | |
| qwen3:4b-instruct | vertauscht | fertig | 6/6 | 15 min | |
| qwen3:4b-instruct | Widerspruch | fertig, **zu Unrecht** | 5/5 | 17 min | wählte eigenmächtig eine Dosis; Bewertung war zu nachsichtig |
| qwen3:4b-instruct | Widerspruch, neue Regeln | Prüfung nötig | 8/8 | 35 min | Regel griff, Ergebnis richtig, THANOS unnötig vorsichtig |
| qwen3:4b-instruct | langes PDF | Prüfung nötig | 6/7 | 30 min | ließ einen Messwert weg; nicht freigegeben |
| qwen3:8b | vertauscht | fertig | 6/6 | 50 min | langsamster Lauf; Widerspruch und PDF mit diesem Modell **nicht** getestet |

**Systemtest mit `qwen3.5:9b`** über die Kommandozeile:

| Prüfung | Ergebnis |
|---|---|
| Prozess mitten im EDITOR-Schritt hart beendet (`SIGKILL`) | Datenbank unbeschädigt |
| Fortsetzen | drei fertige Schritte unverändert übernommen, Rest in 188 s, Ergebnis richtig |
| Rückfragen zu Temperatur und Antibiotikum | beide richtig (71 s und 160 s), „nicht belegt“ gekennzeichnet |
| Überarbeiten „höchstens drei Sätze“ | zuerst **fehlgeschlagen** (ignoriert und freigegeben). Nach der Korrektur mit einem anderen Dokument: 3 Sätze, inhaltlich richtig, „Prüfung nötig“, weil beim Kürzen eine Arzneimittel-Anordnung entfiel |
| Projekt löschen | gesuchte Inhalte in keiner Datei des Datenordners mehr |

Nach dem Systemtest änderte sich nur noch die Prüfung von Änderungswünschen. Sie wurde danach mit echtem Modell geprüft, der übrige Systemtest nicht wiederholt.

## 3. Behobene Fehler

Vollständige Liste im [Änderungsprotokoll](../CHANGELOG.md). Die wichtigsten:

1. Vertauschte Uhrzeiten und Dosierungen fallen jetzt auf.
2. Eigenmächtig entschiedene Quellenwidersprüche und einseitige Medikationslisten werden zurückgewiesen.
3. THANOS muss Mängel belegen und lehnt richtige Ergebnisse seltener grundlos ab.
4. Rückfragen: falsche Tageszeit und unbelegtes „Nein“ werden erkannt.
5. Änderungswünsche werden nachgezählt statt nur behauptet.
6. Zwei gleichzeitig geladene Modelle führten zum Speicherabbruch; das erste wird nun vorher entladen.
7. Abbruch nach 25 Minuten wegen zu großer Zwischenergebnisse.
8. PDF-Text wird bereinigt, damit Zitate gefunden werden.

## 4. Leistung und Speicher (nur Linux, nicht auf den M4 Pro übertragbar)

| Messung | Wert |
|---|---|
| Modellserver mit qwen3.5:9b, Speichergrenze gesetzt | Spitze 9,0 GB, System 9,5 GB, kein Swap |
| ohne Grenze (frühere Messung) | wuchs auf fast 14 GB, einmal vom System beendet |
| AETHER selbst mit Oberfläche | rund 90 MB |
| gleiches Dokument erneut lesen | 20 s statt 44 s |

Die Speichergrenze steht als empfohlener Befehl in der [Installationsanleitung](INSTALLATION_MACOS.md). Ob Ollama sie auf dem Mac beachtet, ist ungeprüft.

## 5. Programmstart

`start.command` wurde aus einem frischen Klon unter Linux gestartet: Die Ersteinrichtung lief durch, die Oberfläche blieb ohne Fehler offen (ohne Bildschirm).
Doppelklick im Finder, macOS-Sicherheitsabfrage, Schlüsselbund und Darstellung auf dem Mac sind ungetestet.

## 6. Verbleibende Probleme

- Verwechselte Personen erkennt AETHER nicht. Je Projekt nur Unterlagen einer Person verwenden.
- Der Regelabgleich braucht Datum, Uhrzeit oder Arzneimittelnamen im Satz. Fehlen sie, gilt ein Wert als belegt, sobald er irgendwo in den Quellen steht.
- Lange Entwürfe (über rund 14 000 Zeichen) werden abgewiesen, gescannte PDFs ebenso (keine Texterkennung).
- THANOS ist manchmal unnötig streng; dann steht „Prüfung nötig“ trotz richtigem Ergebnis.
- `qwen3:4b-instruct` ist für Dokumente mit Widersprüchen und lange Texte nicht zu empfehlen.
- Alle Testdokumente sind erfunden. Mit echten Pflegeberichten ist die Qualität unbekannt. Ergebnisse immer selbst prüfen.
- Alter Prototyp und Statusseite liegen nicht vor; das Format von `dashboard.json` ist deshalb nicht abgeglichen.

## 7. Nächste drei Schritte

1. **Auf dem Mac installieren und das Beispiel mit `qwen3.5:9b` ausführen.** Größte offene Unsicherheit: Start, Geschwindigkeit, Speicher.
2. **Bewertungsfälle ausbauen und mehrfach laufen lassen**, auf dem Mac deutlich schneller zu erwarten, um eine belastbare Erkennungsquote zu bekommen.
3. **Word-Export, danach Texterkennung für Scans**, damit AETHER in den Arbeitsablauf passt.
