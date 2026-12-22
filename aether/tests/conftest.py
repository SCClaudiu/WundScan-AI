import json
import os
import socket
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from aether.config import Config
from aether.orchestrator import Orchestrator
from aether.providers import Router
from aether.providers.simulated import SimulatedProvider

EXAMPLES = Path(__file__).parent.parent / "beispiele"
REQUEST = "Prüfe den Entwurf gegen die Quelle und erstelle eine korrigierte Fassung."


class Scripted(SimulatedProvider):
    """Simulator mit überschreibbaren Antworten; merkt sich alle Anfragen."""

    def __init__(self, override=None, delay_s=0.0):
        super().__init__(delay_s)
        self.override, self.requests = override, []

    def answer(self, request, docs):
        self.requests.append(request)
        base = super().answer(request, docs)
        return self.override(request, base) if self.override else base


@pytest.fixture
def make(tmp_path):
    stores = []

    def _make(mode="TEST", simulated=None, on_event=lambda e: None, approve=None, cloud=None, home=None, **cfg):
        config = Config.load(home or tmp_path / "home", mode=mode, **cfg)
        orch = Orchestrator(config, router=Router(config, approve, simulated, cloud), on_event=on_event)
        stores.append(orch.store)
        return orch
    yield _make
    for s in stores:
        s.close()


def example_run(orch, request=REQUEST, cloud_ok=False):
    pid = orch.store.create_project("Test")
    ids = [orch.add_file(pid, EXAMPLES / f"{n}.txt", n, cloud_ok) for n in ("quelle", "entwurf")]
    return orch.create(request, ids, pid)


def handovers(orch, run_id):
    return [json.loads(s["handover"]) for s in orch.store.steps(run_id) if s["handover"]]


@pytest.fixture
def connections(monkeypatch):
    """Protokolliert jede ausgehende Socket-Verbindung samt DNS-Anfragen."""
    seen = []
    real_connect, real_dns = socket.socket.connect, socket.getaddrinfo

    def connect(self, address):
        seen.append(address)
        return real_connect(self, address)

    def dns(host, *a, **k):
        seen.append((host, "dns"))
        return real_dns(host, *a, **k)
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", dns)
    return seen
