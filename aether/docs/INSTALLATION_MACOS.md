# Installation auf dem MacBook Pro M4 Pro (24 GB)

Die Schritte wurden auf Linux entwickelt und auf macOS noch **nicht** ausprobiert.

## 1. Python 3.11 oder neuer
`python3 --version`. Das mit den Apple-Werkzeugen gelieferte Python ist in der Regel zu alt. Installieren über
<https://www.python.org/downloads/> oder `brew install python@3.13`.

## 2. Ollama und Modell
Ollama von <https://ollama.com/download> installieren und einmal öffnen. Dann im Terminal:

```bash
ollama pull qwen3.5:9b     # Empfehlung, ca. 6,6 GB
```

| Modell | Datei ca. | Einschätzung für 24 GB |
|---|---|---|
| `qwen3.5:9b` | 6,6 GB | Empfohlener Standard, mit AETHER unter Linux getestet |
| `qwen3:8b` | 5,2 GB | etwas kleiner |
| `qwen3:14b` | 9,3 GB | größer, dafür langsamer |
| ab ca. 17 GB (27B und mehr) | 17+ GB | nicht empfohlen: zu wenig Reserve für macOS und Kontext |

Alle vier Agenten teilen sich **ein** geladenes Modell mit getrennten Kontexten. Vier verschiedene Modelle würden den
Speicher füllen und ständig nachgeladen werden.

**Empfohlen:** Speicher begrenzen, zwei Analysen gleichzeitig erlauben und Ollamas eigene Cloud-Funktionen abschalten:

```bash
launchctl setenv LLAMA_ARG_CACHE_RAM 1024
launchctl setenv LLAMA_ARG_CTX_CHECKPOINTS 8
launchctl setenv OLLAMA_NUM_PARALLEL 2
launchctl setenv OLLAMA_NO_CLOUD 1
```
Danach Ollama beenden und neu öffnen. Die Werte gelten bis zum nächsten Neustart des Macs.

Warum die ersten beiden Zeilen: Ollamas Modellserver hebt sonst bis zu 8 GB früherer Anfragen im Arbeitsspeicher auf. Im Test (Linux,
Ollama 0.40.25) wuchs er dadurch von 7 auf fast 14 GB und wurde einmal vom System beendet; mit der Begrenzung nicht. Ob die Mac-Version von
Ollama dieselben Einstellungen beachtet, ist noch nicht geprüft. AETHER entlädt das Modell zusätzlich selbst, sobald weniger als 4 GB frei sind.

## 3. AETHER starten
Im Finder `aether/start.command` doppelklicken. Meldet macOS einen nicht verifizierten Entwickler:
Systemeinstellungen → Datenschutz & Sicherheit → „Dennoch öffnen“. Oder im Terminal: `./start.command`.
Beim ersten Start werden Pakete aus dem Internet geladen, danach nicht mehr.

## 4. Einstellungen (optional)
`config/aether.example.toml` kopieren nach `~/Library/Application Support/AETHER/aether.toml`. Dort lässt sich auch
`dashboard_pfad` auf den Ordner deiner Statusseite setzen.

## 5. Cloud (nur HYBRID/CLOUD)
```bash
.venv/bin/pip install -e '.[gui,cloud]'
security add-generic-password -a "$USER" -s aether-anthropic -w     # Schlüssel wird abgefragt
security add-generic-password -a "$USER" -s aether-openai -w
```
Dokumente sind zunächst für die Cloud gesperrt. Freigabe per Doppelklick in der Spalte „Cloud“; zusätzlich zeigt AETHER
vor **jeder** Übertragung den vollständigen Text. Kläre vor echten Gesundheitsdaten Rechtsgrundlage, Auftragsverarbeitung
und Aufbewahrung mit eurer Datenschutzstelle.

## Datenablage
`~/Library/Application Support/AETHER/` enthält `aether.db` **mit den vollständigen Dokumenttexten, unverschlüsselt**
(Zugriff nur für dein Benutzerkonto). FileVault sollte eingeschaltet sein.
