#!/bin/bash
# AETHER starten: im Finder doppelklicken. Richtet beim ersten Mal die Python-Umgebung ein.
cd "$(dirname "$0")" || exit 1

fail() { echo; echo "FEHLER: $1"; echo; read -r -p "Eingabetaste zum Schließen …" _; exit 1; }

if [ ! -x .venv/bin/python ]; then
  PY=""
  for c in python3.13 python3.12 python3.11 /opt/homebrew/bin/python3 /usr/local/bin/python3 python3; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then PY="$c"; break; fi
  done
  [ -n "$PY" ] || fail "Python 3.11 oder neuer fehlt. Installieren: https://www.python.org/downloads/ oder 'brew install python@3.13'"
  echo "Ersteinrichtung mit $("$PY" --version) …"
  "$PY" -m venv .venv || fail "Virtuelle Umgebung konnte nicht erstellt werden."
fi
if [ ! -f .venv/.eingerichtet ] || [ pyproject.toml -nt .venv/.eingerichtet ]; then
  .venv/bin/python -m pip install --quiet -e '.[gui]' || fail "Pakete konnten nicht installiert werden (Internetverbindung?)."
  touch .venv/.eingerichtet
fi

if ! curl -s -m 2 -o /dev/null http://127.0.0.1:11434/api/tags; then
  if [ -d /Applications/Ollama.app ]; then
    echo "Starte Ollama …"; open -a Ollama
    for _ in $(seq 1 20); do curl -s -m 1 -o /dev/null http://127.0.0.1:11434/api/tags && break; sleep 1; done
  else
    echo "Hinweis: Ollama läuft nicht. Der TEST-Modus funktioniert trotzdem. Download: https://ollama.com/download"
  fi
fi
.venv/bin/python -m aether "$@" || fail "AETHER wurde mit einem Fehler beendet."
