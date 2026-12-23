# Architektur

```
Benutzer ──► GUI / Kommandozeile
                  │ ein Auftrag
                  ▼
            Orchestrator ───────────► SQLite (Checkpoints, Übergaben, Fehler, Entscheidungen, Kosten)
                  │                └► dashboard.json (nur Zustände und Zähler)
   THANOS plan ─► ANALYST 1..n (parallel) ─► VERIFIER ─► EDITOR ─► VERIFIER ─► THANOS Abschluss
                                                 ▲ Regelabgleich     ▲ Regelabgleich     │
                                                                  EDITOR ◄── max. 3 Korrekturen
                  │
                  ▼
               Router ──► Ollama (nur 127.0.0.1) | OpenAI | Anthropic | Simulator
```

| Datei | Zuständigkeit |
|---|---|
| `orchestrator.py` | Ablauf, Parallelität, Pause/Stopp, Wiederaufnahme, Berichte |
| `agents.py` | Identität, Systemprompt, erlaubte Daten je Agent |
| `protocol.py` | Übergabeformat (9 Felder), JSON-Schemas, strenge Prüfung |
| `context.py` | lange Dokumente: Abschnitte für ANALYST, wörtliche Auszüge für die übrigen Schritte |
| `factcheck.py` | Regelabgleich von Werten, Dosierungen, Zeiten, Arzneimitteln |
| `assignment.py` | Zuordnung Wert ↔ Zeitpunkt und Dosis ↔ Arzneimittel, Widersprüche zwischen Quellen |
| `request.py` | zählbare Vorgaben im Auftrag („höchstens drei Sätze“) |
| `store.py` | SQLite; Ergebnis, Übergabe und Nachricht in einer Transaktion |
| `providers/router.py` | einziger Weg zum Modell; setzt Modus, Freigabe, Budget durch |
| `export.py` | Status-Export nach Positivliste |
| `gui/app.py` | Desktop-Oberfläche (PySide6) |

## Entscheidungen

- **Regeln vor Modell.** Ein Sprachmodell kann einen Zahlendreher übersehen. Der Regelabgleich läuft daher zusätzlich, und ein
  offener Regelbefund „hoch“ verhindert die Freigabe, egal was das Modell sagt. Berichte nennen je Befund die Herkunft.
- **Zitate werden nachgeschlagen.** Modellbefunde mit einem Zitat, das nicht im Text steht, werden markiert und lösen keine
  Korrektur aus.
- **Änderungsabschnitte werden abgetrennt**, wenn sie unbelegte Angaben enthalten. `qwen3.5:9b` hängte sie trotz Verbot an. Der
  abgetrennte Text steht vollständig im Prüfbericht.
- **`checkpoint`** ist eine Kennung wie `editor.umsetzung.1`. Die vollständigen Agentendaten liegen dazu in `steps.payload`;
  das Übergabeformat bleibt bei genau neun Feldern.
- **Keine Ausweichlösung.** Fällt Ollama aus, endet der Schritt als Fehler. Es gibt keinen Wechsel in die Cloud.
- **Ollama-Cloud-Modelle** (`…cloud`, `remote_host`) werden ausgeblendet, weil sie über den lokalen Server ins Internet gehen.
- **Lange Quellen** werden nie still gekürzt. ANALYST liest alle Abschnitte. Andere Schritte sehen gekennzeichnete, wörtliche Auszüge,
  ausgewählt nach seltenen gemeinsamen Begriffen (ohne Modell). Der Regelabgleich nutzt immer den vollständigen Text.
- **„Nicht angegeben“ aus einem Auszug beweist nichts.** Solche Modellbefunde stehen im Bericht, lösen aber keine Änderung aus.
- **Aus Abschnitten werden keine Schlüsse weitergereicht.** `qwen3.5:9b` meldete „kein Sturz dokumentiert“, weil der Sturz im nächsten
  Abschnitt stand. Die geprüften Zitate steuern deshalb nur die Auswahl der Originalstellen.
- **Abschnittsgrenzen** liegen im Plan-Checkpoint und bleiben bei der Wiederaufnahme gleich, auch wenn `num_ctx` geändert wurde.
- **Rückfragen** sind Schritte `thanos.rueckfrage.N` im abgeschlossenen Lauf. Sie ändern weder Ergebnis noch Laufstatus. Eine
  fehlgeschlagene Frage wird entfernt, ihre Fehlerursache bleibt protokolliert.
- **Löschen** entfernt zuerst die Dateien, dann alle Datenbankzeilen in einer Transaktion, mit `secure_delete` und geleertem WAL.
- **Agenten haben keine Werkzeuge.** Sie können nichts ausführen, löschen oder versenden. Anweisungen in Dokumenten können
  höchstens Text verfälschen. EDITOR-Code wird nur gespeichert, nie gestartet.
- **Speicherschutz.** Vor jedem lokalen Aufruf wird der freie Arbeitsspeicher geprüft. Unter 4 GB wird das Modell entladen und neu geladen,
  weil Ollamas Zwischenspeicher sonst mit jeder Anfrage wächst.
  Vor dem Laden eines anderen Modells wird das bisherige entladen, wenn beide zusammen nicht passen.
- **Nachbesserung.** Eine Antwort mit nachweisbarem Fehler geht einmal mit dem konkreten Grund an denselben Agenten zurück. Das spart eine
  ganze Prüfrunde. Beim EDITOR zählt es als Korrektur; mehr als drei gibt es nie.
- **Mängel müssen belegt sein.** Einwände von THANOS ohne auffindbare Stelle werden dem Benutzer als Hinweis gezeigt und lösen keine Korrektur aus.
- **Quellenwidersprüche entscheidet der Mensch.** Das Ergebnis muss beide Angaben nennen; der Bericht führt sie unter „Bitte fachlich klären“.
- **Dokumentmarke.** Dokumenttexte stehen zwischen Marken, die ein Dokument nicht erraten kann (HMAC mit Zufallsschlüssel je Programmstart).
  Gleiche Dokumente ergeben gleiche Marken, damit Ollama den bereits gelesenen Prompt-Anfang wiederverwenden kann.
- **Überarbeiten** ist ein neuer Lauf mit dem Ergebnis als Entwurf. Für die Cloud ist es nur frei, wenn alle zugrunde liegenden Dokumente es waren.
- **Stillstand.** Ändert EDITOR nichts mehr, endet die Schleife mit „Prüfung nötig“ statt weitere Runden zu rechnen.
- **Ein Auftrag gleichzeitig** je Datenordner (Dateisperre).

## Grenzen des Regelabgleichs

- Die Zuordnung prüft er nur, wenn Text **und** Quelle Datum oder Uhrzeit bzw. genau ein Arzneimittel je Satz nennen. Ohne diese Angaben
  gilt ein Wert als belegt, sobald er irgendwo in den Quellen steht.
- Verwechselte Personen erkennt er nicht. Je Projekt deshalb nur Unterlagen einer Person verwenden.
- Eigenmächtige Entscheidungen bei Quellenwidersprüchen erkennt er an typischen Formulierungen („wird als aktuell akzeptiert“). Anders
  formulierte können durchrutschen; der Widerspruch steht aber immer im Prüfbericht.
- Arzneimittel erkennt er über eine Liste und typische Wortendungen.

## Browserprofile (später)

Geplant: pro Dienst ein eigenes Profilverzeichnis, Anmeldung ausschließlich manuell durch dich, keine gespeicherten Passwörter.
Noch nicht begonnen. Vorher sind die Nutzungsbedingungen der jeweiligen Webdienste zu prüfen.
