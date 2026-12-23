"""Gemessene Ressourcenwerte (keine Schätzungen)."""
from __future__ import annotations

import os

import psutil

from .providers import ProviderError


def measure(router=None) -> dict:
    mem = psutil.virtual_memory()
    out = {"ram_gesamt_gb": mem.total / 1e9, "ram_belegt_prozent": mem.percent, "ram_verfuegbar_gb": mem.available / 1e9,
           "swap_gb": psutil.swap_memory().used / 1e9, "cpu_prozent": psutil.cpu_percent(),
           "aether_mb": psutil.Process(os.getpid()).memory_info().rss / 1e6, "modelle": []}
    if router is not None and router.ollama is not None:
        try:
            out["modelle"] = [{"name": m["name"], "gb": m["size"] / 1e9, "kontext": m.get("context_length")} for m in router.ollama.loaded()]
        except ProviderError:
            out["modelle"] = None      # Ollama nicht erreichbar
    return out
