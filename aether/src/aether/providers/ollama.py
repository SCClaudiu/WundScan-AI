"""Ollama-Anbindung ausschließlich über Loopback, ohne Proxy und ohne Ollama-Cloud-Modelle."""
from __future__ import annotations

import http.client
import ipaddress
import json
import threading
import time
from urllib.parse import urlsplit

import psutil

from .base import Cancelled, Completion, ProviderError, Request, estimate_tokens

# Reihenfolge = Präferenz bei "auto". Offizielle Tags der Ollama-Bibliothek.
PREFERRED = ("qwen3.5:9b", "qwen3:14b", "qwen3:8b", "gemma3:12b", "qwen3:4b")
EMBEDDING_HINT = "embed"
OUTPUT_RESERVE = 4096
MIN_FREE_GB = 4.0


def loopback(url: str) -> tuple[str, int]:
    parts = urlsplit(url)
    host = parts.hostname or ""
    try:
        ok = ipaddress.ip_address(host).is_loopback
    except ValueError:
        ok = host == "localhost"
    if parts.scheme != "http" or not ok:
        raise ProviderError("ollama_adresse", "Die Ollama-Adresse muss auf diesen Rechner zeigen (127.0.0.1).")
    # "localhost" nicht über DNS auflösen lassen
    return ("127.0.0.1" if host == "localhost" else host), parts.port or 11434


def is_cloud_model(entry: dict) -> bool:
    """Ollama kann lokal gelistete Modelle in der Cloud ausführen (Tag …-cloud / remote_host)."""
    name = entry.get("name", "")
    return bool(entry.get("remote_host") or entry.get("remote_model")) or name.split(":")[-1].endswith("cloud")


class OllamaProvider:
    def __init__(self, url: str, num_ctx: int, max_model_gb: float, timeout_s: float):
        self.host, self.port = loopback(url)
        self.num_ctx, self.max_model_gb, self.timeout_s = num_ctx, max_model_gb, timeout_s
        self._models: list[dict] | None = None
        self._lock = threading.Lock()
        self._active = 0

    def _request(self, method: str, path: str, body: dict | None = None, timeout: float | None = None):
        # http.client ignoriert Proxy-Umgebungsvariablen; Weiterleitungen werden nicht verfolgt.
        conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout or self.timeout_s)
        try:
            conn.request(method, path, json.dumps(body).encode() if body is not None else None,
                         {"Content-Type": "application/json"})
            resp = conn.getresponse()
        except OSError as exc:
            conn.close()
            raise ProviderError("ollama_offline", "Ollama ist nicht erreichbar. Bitte Ollama starten.", True) from exc
        if resp.status != 200:
            conn.close()
            raise ProviderError("ollama_http", f"Ollama meldet HTTP {resp.status}.", resp.status >= 500)
        return conn, resp

    def _get(self, path: str) -> dict:
        conn, resp = self._request("GET", path, timeout=5)
        try:
            return json.loads(resp.read())
        finally:
            conn.close()

    def models(self, refresh: bool = False) -> list[dict]:
        """Installierte, wirklich lokale Textmodelle."""
        with self._lock:
            if self._models is None or refresh:
                self._models = [m for m in self._get("/api/tags").get("models", [])
                                if not is_cloud_model(m) and EMBEDDING_HINT not in m["name"]]
            return self._models

    def loaded(self) -> list[dict]:
        return self._get("/api/ps").get("models", [])

    def _unload(self, names: list[str]) -> None:
        for name in names:
            conn, resp = self._request("POST", "/api/generate", {"model": name, "keep_alive": 0}, timeout=30)
            resp.read()
            conn.close()
        end = time.monotonic() + 20
        while names and any(m["name"] in names for m in self.loaded()) and time.monotonic() < end:
            time.sleep(0.2)

    def _relieve(self, entry: dict) -> None:
        """Schafft Platz, solange nichts rechnet. Ein entladenes Modell lädt der nächste Aufruf von selbst neu.

        Zwei Ursachen führten im Test zum Abbruch durch das System: Ollama hält nach einem Modellwechsel beide Modelle geladen, und der
        Modellserver hebt frühere Anfragen auf (Wachstum von 7 auf 14 GB)."""
        def short(needed: float) -> bool:
            return psutil.virtual_memory().available - needed < MIN_FREE_GB * 1e9
        names = [m["name"] for m in self.loaded()]
        others = [n for n in names if n != entry["name"]]
        # Dateigröße plus geschätzter Bedarf für Kontext und Arbeitspuffer
        if others and short(0 if entry["name"] in names else entry["size"] * 1.2 + 2e9):
            self._unload(others)
        if entry["name"] in names and short(0):
            self._unload([entry["name"]])

    def resolve(self, wanted: str) -> dict:
        models = self.models()
        if wanted != "auto":
            for m in models:
                if m["name"] == wanted or m["name"] == f"{wanted}:latest":
                    return m
            raise ProviderError("modell_fehlt", f"Lokales Modell „{wanted}“ ist nicht installiert. "
                                                f"Installieren mit: ollama pull {wanted}")
        fitting = [m for m in models if m["size"] <= self.max_model_gb * 1e9]
        for name in PREFERRED:
            for m in fitting:
                if m["name"].startswith(name):
                    return m
        if fitting:
            return max(fitting, key=lambda m: m["size"])
        raise ProviderError("modell_fehlt", "Kein passendes lokales Modell installiert. "
                                            f"Empfehlung: ollama pull {PREFERRED[0]}")

    def complete(self, model: str, request: Request) -> Completion:
        entry = self.resolve(model)
        with self._lock:
            if self._active == 0:
                self._relieve(entry)
            self._active += 1
        try:
            return self._complete(entry, request)
        finally:
            with self._lock:
                self._active -= 1

    def _complete(self, entry: dict, request: Request) -> Completion:
        need = estimate_tokens(request.system + request.user) + OUTPUT_RESERVE
        if need > self.num_ctx:
            # Ollama würde zu lange Eingaben sonst stillschweigend kürzen.
            raise ProviderError("kontext_zu_gross", f"Eingabe zu lang: geschätzt {need} Tokens, erlaubt {self.num_ctx}. "
                                                    "num_ctx erhöhen oder weniger/kürzere Dokumente verwenden.")
        body = {
            "model": entry["name"], "stream": True, "keep_alive": "15m", "format": request.schema,
            "messages": [{"role": "system", "content": request.system}, {"role": "user", "content": request.user}],
            "options": {"temperature": 0, "seed": 7 + request.attempt, "num_ctx": self.num_ctx,
                        "num_predict": self.num_ctx - need + OUTPUT_RESERVE},
        }
        if "thinking" in entry.get("capabilities", []):
            body["think"] = False
        parts: list[str] = []
        conn, resp = self._request("POST", "/api/chat", body)
        try:
            while line := resp.readline():
                if request.cancelled():
                    raise Cancelled
                chunk = json.loads(line)
                if "error" in chunk:
                    raise ProviderError("ollama_fehler", "Ollama hat die Verarbeitung abgebrochen.", True)
                parts.append(chunk.get("message", {}).get("content", ""))
                if len(parts) % 20 == 0:
                    request.on_progress(len(parts))
                if chunk.get("done"):
                    if chunk.get("done_reason") == "length":
                        raise ProviderError("antwort_abgeschnitten", "Die Modellantwort wurde wegen Überlänge abgeschnitten.", True)
                    return Completion("".join(parts), f"ollama:{entry['name']}", "lokal",
                                      chunk.get("prompt_eval_count", 0), chunk.get("eval_count", 0))
        except (OSError, http.client.HTTPException, json.JSONDecodeError) as exc:
            raise ProviderError("ollama_verbindung", f"Verbindung zu Ollama unterbrochen ({type(exc).__name__}).", True) from None
        finally:
            conn.close()
        raise ProviderError("ollama_verbindung", "Ollama hat die Antwort nicht abgeschlossen.", True)
