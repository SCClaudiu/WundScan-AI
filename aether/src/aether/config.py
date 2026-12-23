"""Konfiguration und Datenpfade. API-Schlüssel werden hier nie gespeichert."""
from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

AGENTS = ("THANOS", "ANALYST", "VERIFIER", "EDITOR")
MODES = ("LOCAL", "HYBRID", "CLOUD", "TEST")


def data_dir() -> Path:
    """Datenordner; über AETHER_HOME umlenkbar (z. B. für Tests)."""
    if env := os.environ.get("AETHER_HOME"):
        path = Path(env)
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / "AETHER"
    else:
        path = Path.home() / ".local" / "share" / "aether"
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path


# Preise laut Anthropic-Modelltabelle, Stand 2026-12-10. Haiku 5.5 ist bis 100K Tokens
# günstiger; hinterlegt ist bewusst der höhere Satz. OpenAI laut offizieller Modellseiten
# (über Websuche, Dezember 2026, Standardtarif bis 272K Eingabe-Tokens). Vor Nutzung prüfen.
DEFAULT_PRICES: dict[str, tuple[float, float]] = {
    "anthropic:claude-opus-5-6": (4.0, 20.0),
    "anthropic:claude-sonnet-5-6": (2.0, 10.0),
    "anthropic:claude-haiku-5-5": (0.5, 2.5),
    "openai:gpt-6-sol": (2.0, 10.0),
    "openai:gpt-6-luna": (0.1, 0.5),
}


@dataclass
class Config:
    home: Path
    mode: str = "LOCAL"
    max_parallel: int = 2
    dashboard_path: Path | None = None
    ollama_url: str = "http://127.0.0.1:11434"
    num_ctx: int = 16384
    max_model_gb: float = 12.0
    timeout_s: float = 900
    local_models: dict[str, str] = field(default_factory=lambda: dict.fromkeys(AGENTS, "auto"))
    cloud_models: dict[str, str] = field(default_factory=dict)
    max_cost_usd: float = 1.0
    max_output_tokens: int = 16000
    prices: dict[str, tuple[float, float]] = field(default_factory=lambda: dict(DEFAULT_PRICES))

    def __post_init__(self) -> None:
        self.mode = self.mode.upper()
        if self.mode not in MODES:
            raise ValueError(f"Unbekannter Modus {self.mode!r}. Erlaubt: {', '.join(MODES)}")
        self.max_parallel = max(1, min(int(self.max_parallel), 4))
        if self.dashboard_path is None:
            self.dashboard_path = self.home / "dashboard.json"
        for table in (self.local_models, self.cloud_models):
            if unknown := set(table) - set(AGENTS):
                raise ValueError(f"Unbekannter Agent in der Modellzuweisung: {sorted(unknown)}")

    @property
    def db_path(self) -> Path:
        return self.home / "aether.db"

    @classmethod
    def load(cls, home: Path | None = None, **overrides) -> "Config":
        home = Path(home) if home else data_dir()
        home.mkdir(parents=True, exist_ok=True)
        raw: dict = {}
        path = home / "aether.toml"
        if path.exists():
            raw = tomllib.loads(path.read_text(encoding="utf-8"))
        ollama, cloud = raw.get("ollama", {}), raw.get("cloud", {})
        kwargs: dict = {
            "mode": raw.get("modus", "LOCAL"),
            "max_parallel": raw.get("max_parallel", 2),
            "ollama_url": ollama.get("url", cls.ollama_url),
            "num_ctx": int(ollama.get("num_ctx", cls.num_ctx)),
            "max_model_gb": float(ollama.get("max_modell_gb", cls.max_model_gb)),
            "timeout_s": float(ollama.get("timeout_s", cls.timeout_s)),
            "local_models": dict.fromkeys(AGENTS, "auto") | raw.get("lokale_modelle", {}),
            "cloud_models": dict(raw.get("cloud_modelle", {})),
            "max_cost_usd": float(cloud.get("max_kosten_usd_pro_lauf", cls.max_cost_usd)),
            "max_output_tokens": int(cloud.get("max_output_tokens", cls.max_output_tokens)),
            "prices": DEFAULT_PRICES | {k: (float(v[0]), float(v[1])) for k, v in raw.get("preise", {}).items()},
        }
        if raw.get("dashboard_pfad"):
            kwargs["dashboard_path"] = Path(raw["dashboard_pfad"]).expanduser()
        kwargs.update({k: v for k, v in overrides.items() if v is not None})
        return cls(home=home, **kwargs)
