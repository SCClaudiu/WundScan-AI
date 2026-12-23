from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Protocol


class ProviderError(RuntimeError):
    """Fehler ohne Dokumentinhalt: `code` und `detail` dürfen protokolliert werden."""

    def __init__(self, code: str, detail: str, retryable: bool = False):
        super().__init__(detail)
        self.code, self.detail, self.retryable = code, mask_secrets(detail), retryable


class CloudBlocked(ProviderError):
    def __init__(self, detail: str):
        super().__init__("cloud_blockiert", detail)


class Cancelled(Exception):
    """Durch den Benutzer gestoppt; der Schritt bleibt ausstehend."""


@dataclass
class Completion:
    text: str
    model: str
    kind: str            # "simuliert" | "lokal" | "cloud"
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0


@dataclass
class Request:
    agent: str
    kind: str            # Schema-Name aus protocol.SCHEMAS
    system: str
    user: str
    schema: dict
    cancelled: Callable[[], bool]
    on_progress: Callable[[int], None] = lambda n: None
    attempt: int = 0     # Wiederholungen nutzen einen anderen Zufallsstartwert


class Provider(Protocol):
    def complete(self, model: str, request: Request) -> Completion: ...


_SECRET = re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_\-]{8,}|(?i:bearer)\s+[A-Za-z0-9._\-]{8,}")


def mask_secrets(text: str) -> str:
    return _SECRET.sub("[GEHEIM]", text)


def estimate_tokens(text: str) -> int:
    """Vorsichtige Schätzung (eher zu hoch): deutsche Texte brauchen ca. 3 Zeichen je Token."""
    return len(text) // 3 + 1
