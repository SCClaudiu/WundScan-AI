# Änderungs- und Fehlerprotokoll

## 0.2.0 – 22.12.2026 – zweite Entwicklungsrunde

Neu: lange Quellen abschnittsweise, Rückfragen an THANOS, vollständiges Löschen von Projekten, Speicherschutz für Ollama,
Befehle `frage`, `projekte`, `loeschen`. Datenbanken aus 0.1.0 bleiben verwendbar.

| Gefunden durch | Problem | Behebung |
|---|---|---|
| echter Lauf, lange Akte | ANALYST schloss aus einem Abschnitt auf das ganze Dokument („kein Sturz dokumentiert“) | es werden keine Aussagen aus Abschnitten weitergereicht, nur geprüfte Fundstellen |
| echter Lauf, lange Akte | ANALYST „bestätigte“ den Entwurf, ohne die Quelle zu sehen | Entwürfe gehen bei langen Quellen nur an VERIFIER und EDITOR |
| echter Lauf, lange Akte | erste Antwort zu lang und abgeschnitten | höchstens 12 Erkenntnisse je Abschnitt |
| echter Lauf, lange Akte | VERIFIER beanstandete eine richtige Stelle und schlug denselben Text vor | Befunde ohne Änderung werden verworfen |
| echter Lauf, lange Akte | Korrekturrunden mit unverändertem Text | Abbruch mit „Prüfung nötig“, sobald sich nichts mehr ändert |
| echter Lauf, lange Akte | THANOS verlangte Vollständigkeit, EDITOR ergänzte lückenhafte Datumslisten, **THANOS gab das frei** | Einwände allein aus Auszügen gehen an den Benutzer; Umfang des Entwurfs gilt als gewollt |
| echter Lauf, lange Akte | THANOS übersah den Sturz zwischen vielen Routineeinträgen | Endprüfungen erhalten gezielt Stellen zum Ergebnis |
| echter Lauf, 16 GB RAM | Ollamas Modellserver wuchs auf 13,9 GB und wurde vom System beendet; die Wiederholung fing es ab | Modell wird unter 4 GB freiem Speicher zwischen zwei Aufrufen entladen |
| echte Rückfrage | Beleg aus dem Entwurf sah aus wie ein Quellenbeleg | Rolle steht am Beleg |
| echte Rückfrage | Zitate mit „…“ galten als nicht auffindbar | Teile werden innerhalb desselben Eintrags geprüft |

## 0.1.0 – 22.12.2026 – erste Entwicklungsrunde

Neu erstellt (der frühere Prototyp lag nicht vor, siehe PROJECT_STATE.md): Orchestrator, vier Agenten, Ollama-, OpenAI- und
Anthropic-Anbindung, Simulator, Regelabgleich, SQLite-Checkpoints, `dashboard.json`, Desktop-Oberfläche, Kommandozeile, Tests.

### Im Test gefundene und behobene Fehler

| Gefunden durch | Problem | Behebung |
|---|---|---|
| echter Modelllauf 1 | EDITOR behauptete in `next_action`, der Bericht sei „an die Abteilung weitergeleitet“ worden (erfunden) | `next_action` setzt der Orchestrator; Prompt verbietet solche Behauptungen |
| echter Modelllauf 1 | VERIFIER meldete bei der Endprüfung Fehler, die nur im Entwurf standen | Endprüfungen erhalten nur noch die Quellen |
| echter Modelllauf 1 | THANOS nannte bereits behobene Fehler als aktuelle Mängel | Prompt präzisiert; bei Freigabe werden Mängel geleert |
| echter Modelllauf 1 | zwei kurze Texte wurden in drei überlappende Teilaufgaben zerlegt | Planungsanweisung: möglichst wenige Teilaufgaben |
| echter Modelllauf 3 (qwen3.5:9b) | EDITOR ließ Falschangaben in einer Änderungstabelle im Ergebnis stehen; das Modell gab frei, der Regelabgleich verhinderte es | Anweisung präzisiert; Bericht weist auf den Widerspruch hin |
| echter Modelllauf 3 | EDITOR gab in den Korrekturrunden dasselbe fehlerhafte Ergebnis erneut aus | eigene Korrekturanweisung, ohne Entwurf und Analysen |
| echter Modelllauf 5 | auch mit eigener Korrekturanweisung hängte EDITOR den Abschnitt „Änderungen“ mit alten Werten an | Abschnitt wird regelbasiert abgetrennt und im Prüfbericht offengelegt |
| echter Modelllauf 3 | richtiger Modellbefund mit falscher Art galt als unbelegt | Belegprüfung angepasst |
| Durchsicht | Regelabgleich übersah „4 x täglich“ statt „3 x täglich“ und Schemata wie 1-0-1 | Häufigkeit und Einnahmeschema ergänzt |
| automatischer Test | Testaufzeichnung verbuchte DNS-Aufrufe falsch (kein Programmfehler) | Testhilfe korrigiert |
