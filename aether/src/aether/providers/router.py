"""Einziger Weg zu einem Sprachmodell. Setzt Betriebsart, Freigaben und Budget durch."""
from __future__ import annotations

import threading
from typing import Callable

from ..config import Config
from .base import CloudBlocked, Completion, Request, estimate_tokens
from .ollama import OUTPUT_RESERVE, OllamaProvider
from .simulated import SimulatedProvider

# approve(agent, modell, vollständiger zu sendender Text, Kostenobergrenze) -> bool
Approve = Callable[[str, str, str, float], bool]


class Router:
    def __init__(self, config: Config, approve: Approve | None = None, simulated=None, cloud: dict | None = None):
        self.config, self.approve = config, approve
        self.simulated = simulated or SimulatedProvider()
        self._cloud = cloud or {}
        self._cloud_lock = threading.Lock()   # Cloud-Aufrufe nacheinander: Budget bleibt exakt
        self.ollama = None if config.mode == "TEST" else OllamaProvider(
            config.ollama_url, config.num_ctx, config.max_model_gb, config.timeout_s)

    def target(self, agent: str) -> tuple[str, str]:
        """(Anbieter, Modell) für einen Agenten – ohne Ausweichlösung zwischen lokal und Cloud."""
        cfg = self.config
        if cfg.mode == "TEST":
            return "simuliert", "simulator"
        if cfg.mode == "LOCAL":
            return "ollama", cfg.local_models.get(agent, "auto")
        ref = cfg.cloud_models.get(agent)
        if ref is None:
            if cfg.mode == "CLOUD":
                raise CloudBlocked(f"Modus CLOUD: Für {agent} ist kein Cloud-Modell zugewiesen.")
            return "ollama", cfg.local_models.get(agent, "auto")
        vendor, _, model = ref.partition(":")
        if vendor not in ("openai", "anthropic") or not model:
            raise CloudBlocked("Cloud-Modell muss „openai:<Modell>“ oder „anthropic:<Modell>“ heißen.")
        return vendor, model

    def label(self, agent: str) -> str:
        vendor, model = self.target(agent)
        if vendor == "ollama":
            model = self.ollama.resolve(model)["name"]
        return f"{vendor}:{model}"

    def input_budget(self, agent: str) -> int | None:
        """Höchste Eingabelänge in Tokens; None = keine eigene Grenze (Cloud). TEST verhält sich wie lokal."""
        return self.config.num_ctx - OUTPUT_RESERVE if self.target(agent)[0] in ("ollama", "simuliert") else None

    def complete(self, request: Request, documents: list[dict], spent: Callable[[], float],
                 record: Callable[[Completion], None], decide: Callable[[str], None]) -> Completion:
        vendor, model = self.target(request.agent)
        if vendor == "simuliert":
            result = self.simulated.complete(model, request)
            record(result)
            return result
        if vendor == "ollama":
            result = self.ollama.complete(model, request)
            record(result)
            return result
        with self._cloud_lock:
            return self._cloud_call(vendor, model, request, documents, spent, record, decide)

    def _cloud_call(self, vendor, model, request, documents, spent, record, decide) -> Completion:
        assert self.config.mode in ("HYBRID", "CLOUD")
        ref = f"{vendor}:{model}"
        # Auch Zwischenergebnisse enthalten Dokumentinhalte, daher zählt jedes Dokument des Laufs.
        if locked := [d["label"] for d in documents if not d["cloud_ok"]]:
            raise CloudBlocked(f"Dokument(e) {', '.join(locked)} sind nicht für die Cloud freigegeben.")
        if ref not in self.config.prices:
            raise CloudBlocked(f"Für {ref} ist kein Preis hinterlegt; Kostenüberwachung nicht möglich.")
        price_in, price_out = self.config.prices[ref]
        worst = (estimate_tokens(request.system + request.user) * 1.5 * price_in
                 + self.config.max_output_tokens * price_out) / 1e6
        if spent() + worst > self.config.max_cost_usd:
            raise CloudBlocked(f"Kostenlimit: möglicher Aufruf bis {worst:.3f} USD, bereits {spent():.3f} USD, "
                               f"Limit {self.config.max_cost_usd:.2f} USD.")
        if self.approve is None or not self.approve(request.agent, ref, f"{request.system}\n\n{request.user}", worst):
            decide(f"Cloud-Übertragung an {ref} abgelehnt")
            raise CloudBlocked(f"Übertragung an {ref} wurde nicht freigegeben.")
        decide(f"Cloud-Übertragung an {ref} freigegeben")

        def finalize(c: Completion) -> Completion:
            c.model = ref
            c.cost_usd = (c.tokens_in * price_in + c.tokens_out * price_out) / 1e6
            record(c)
            return c
        try:
            return finalize(self._provider(vendor).complete(model, request))
        except Exception as exc:
            if partial := getattr(exc, "completion", None):
                finalize(partial)
            raise

    def _provider(self, vendor: str):
        if vendor not in self._cloud:
            from .cloud import AnthropicProvider, OpenAIProvider
            cls = {"openai": OpenAIProvider, "anthropic": AnthropicProvider}[vendor]
            self._cloud[vendor] = cls(self.config.max_output_tokens)
        return self._cloud[vendor]
