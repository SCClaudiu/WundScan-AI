# Testergebnisse der Runde 1 (Version 0.1.0)

Neuere Ergebnisse stehen in [ENTWICKLUNGSBERICHT.md](ENTWICKLUNGSBERICHT.md). Dieser Text bleibt als Beleg der ersten Runde unverändert.

Stand 22.12.2026. Umgebung: Linux-Cloudcontainer, 4 CPU-Kerne (Intel Xeon, **keine GPU**), 16 GB RAM, Python 3.13, Ollama 0.40.25.
**Nichts davon lief auf einem Mac.** Laufzeiten und Speicherwerte sind nicht auf den M4 Pro übertragbar.

## 1. Automatisierte Softwaretests (Agentenantworten simuliert)

`pytest`: **73 bestanden, 1 übersprungen** (der übersprungene ist der echte Modelltest, der nur auf Wunsch läuft).

| Test | Was geprüft wurde | Ergebnis |
|---|---|---|
| A Kommunikation | alle vier Agenten, gleiche `task_id`/`run_id`, genau 9 Felder, echte Gleichzeitigkeit, höchstens 3 Korrekturen | ✅ |
| B Fehlererkennung | Regelabgleich findet genau die zwei eingebauten Fehler; weitere Schreibweisen, Einheiten, Verneinung, Häufigkeit | ✅ |
| C Wiederaufnahme | Prozess per `SIGKILL` nach Agent 2 bzw. 3 beendet; fertige Schritte unverändert, nur Ausstehendes gerechnet | ✅ |
| D Datenschutz | `PRIVAT-TEST-4711` in Dokument, Dateiname, Auftrag und Projektname: nicht im Export, nicht in Fehlern; nur Verbindungen zu 127.0.0.1 | ✅ |
| Cloud-Sperren | ohne Dokumentfreigabe, Zustimmung, Budget oder Preis wird nichts gesendet | ✅ |
| Cloud-SDKs | Anfrageform mit echten SDKs gegen **lokalen Nachbau** | ✅ (kein echter Dienst) |
| Oberfläche | Start, Pause, Stopp, Fortsetzen, Anzeige; ohne Bildschirm | ✅ |

## 2. Echte Modellaufrufe (lokal über Ollama)

Fall jeweils: `beispiele/quelle.txt` gegen `beispiele/entwurf.txt`, `num_ctx = 8192`.

| Lauf | Modell | Verlauf | Ergebnis |
|---|---|---|---|
| 1 | Qwen3 4B Instruct (Q4_K_M) | 8 Aufrufe, ohne Korrekturrunde | ✅ beide Fehler durch Regel **und** Modell erkannt, Ergebnis korrekt; Prompt-Schwächen gefunden |
| 2 | Qwen3 4B Instruct | nach VERIFIER per `SIGKILL` beendet, neu gestartet | ✅ 5 fertige Schritte unverändert übernommen, EDITOR übernahm, Ergebnis korrekt |
| 3 | **qwen3.5:9b** | EDITOR ließ Falschangaben in einer Änderungstabelle stehen, auch in den Korrekturen 1 und 2; von Hand abgebrochen | 🔴 Modell hätte freigegeben, der Regelabgleich verhinderte es |
| 4 | qwen3.5:9b | Planung, Analyse und Prüfung aus Lauf 3, ab EDITOR mit verbesserter Anweisung | ✅ sofort freigegeben, Ergebnis korrekt |
| 5 | qwen3.5:9b | ab dem fehlerhaften EDITOR-Ergebnis aus Lauf 3, eigene Korrekturanweisung; von Hand abgebrochen | 🔴 Änderungsabschnitt mit alten Werten blieb auch nach zwei Korrekturen |
| 6 | qwen3.5:9b | gleicher Ausgangspunkt, dazu regelbasiertes Abtrennen des Abschnitts | ✅ nach einer Korrektur freigegeben, Ergebnis korrekt |
| 7 | qwen3.5:9b | endgültiger Code, vollständiger Durchlauf (`pytest -m ollama`) | ✅ 6 Aufrufe, knapp 10 Minuten auf 4 CPU-Kernen, ohne Korrekturrunde freigegeben |

**Test D mit echtem Modell (Lauf 2):** Netzwerkverbindungen von AETHER, Ollama und dem Modellprozess wurden 1575-mal abgefragt
(alle 0,5 s): keine externe Verbindung. `PRIVAT-TEST-4711` stand in keinem der gesehenen Status-Exporte. Eine sehr kurze
Verbindung zwischen zwei Abfragen wäre so nicht aufgefallen.

## 3. Test E – Ressourcen (echte Modelle, zwei Analysen parallel)

| Modell | Spitze Modellprozess(e) | System insgesamt belegt | Swap |
|---|---|---|---|
| Qwen3 4B (Lauf 2, inkl. AETHER) | 10,3 GB | 10,8 GB | 0 |
| qwen3.5:9b (Läufe 3–6, Modellserver durchgehend geladen) | 11,7 GB | 12,3 GB | 0 |

Kein Absturz, kein Speichermangel. Der Speicher des Modellprozesses wächst im Lauf durch zwischengespeicherte Kontexte.
Der Standard auf dem Mac ist `num_ctx = 16384`, braucht also mehr als hier gemessen. Bei Speicherdruck zuerst `num_ctx` auf 8192 setzen.

## Nicht getestet

- macOS, M4-Pro-Geschwindigkeit, Metal-Speicherverhalten, Schlüsselbund, Doppelklick-Start
- echte Aufrufe an OpenAI oder Anthropic
- echte Pflegedokumente, lange Dokumente, Programmieraufträge mit echtem Modell
- Erkennungsquote: Ein einzelner Beispielfall belegt keine allgemeine Zuverlässigkeit
