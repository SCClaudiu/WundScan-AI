# Änderungs- und Fehlerprotokoll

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
