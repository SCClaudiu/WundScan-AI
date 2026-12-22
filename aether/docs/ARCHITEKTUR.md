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
| `factcheck.py` | Regelabgleich von Werten, Dosierungen, Zeiten, Arzneimitteln |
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
- **Zu lange Eingaben** werden abgelehnt statt gekürzt.
- **Agenten haben keine Werkzeuge.** Sie können nichts ausführen, löschen oder versenden. Anweisungen in Dokumenten können
  höchstens Text verfälschen. EDITOR-Code wird nur gespeichert, nie gestartet.
- **Ein Auftrag gleichzeitig** je Datenordner (Dateisperre).

## Grenzen des Regelabgleichs

Ein Wert gilt als belegt, sobald er irgendwo in den Quellen steht. Vertauschte Zuordnungen (Morgen-/Abendtemperatur, falscher
Bewohner) erkennt er nicht. Arzneimittel erkennt er nur über eine Liste und typische Wortendungen.

## Browserprofile (später)

Geplant: pro Dienst ein eigenes Profilverzeichnis, Anmeldung ausschließlich manuell durch dich, keine gespeicherten Passwörter.
Noch nicht begonnen. Vorher sind die Nutzungsbedingungen der jeweiligen Webdienste zu prüfen.
