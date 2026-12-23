"""Test D – Datenschutz. Lokale HTTP-Gegenstellen zeichnen auf, was wirklich gesendet würde."""
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from conftest import Scripted, example_run

from aether.config import Config
from aether.protocol import SCHEMAS
from aether.providers import CloudBlocked, ProviderError, Router, mask_secrets
from aether.providers.base import Completion, Request
from aether.providers.ollama import OllamaProvider, is_cloud_model, loopback
from aether.providers.simulated import SimulatedProvider

SECRET = "PRIVAT-TEST-4711"


class FakeOllama:
    """Spricht das Ollama-Protokoll, antwortet aber mit dem Simulator."""

    def __init__(self, models=None):
        outer = self
        self.models = models or [{"name": "qwen3:8b", "size": 5_200_000_000, "capabilities": ["completion", "thinking"]}]
        self.chats, self.loaded, self.unloads = [], [], 0

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a): ...

            def _send(self, data):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._send(json.dumps({"models": outer.loaded if self.path == "/api/ps" else outer.models}).encode())

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/api/generate":
                    assert body["keep_alive"] == 0 and "prompt" not in body
                    outer.loaded = [m for m in outer.loaded if m["name"] != body["model"]]
                    outer.unloads += 1
                    return self._send(b"{}")
                outer.chats.append(body)
                outer.loaded = [m for m in outer.loaded if m["name"] != body["model"]] + [{"name": body["model"]}]
                kind = next(k for k, s in SCHEMAS.items() if s == body["format"])
                req = Request("", kind, "", body["messages"][1]["content"], {}, lambda: False)
                text = SimulatedProvider().complete("", req).text
                mid = len(text) // 2
                self._send(b"\n".join(json.dumps(c).encode() for c in (
                    {"message": {"content": text[:mid]}, "done": False},
                    {"message": {"content": text[mid:]}, "done": True, "done_reason": "stop", "eval_count": 5, "prompt_eval_count": 9})) + b"\n")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def ollama():
    fake = FakeOllama()
    yield fake
    fake.server.shutdown()


def secret_run(orch, tmp_path, **kw):
    pid = orch.store.create_project(f"Projekt {SECRET}")
    doc = tmp_path / f"{SECRET}.txt"
    doc.write_text(f"Kennung {SECRET}\nTemperatur 39,3 °C\n")
    return orch.create(f"Prüfe {SECRET}", [orch.add_file(pid, doc, "quelle", **kw)], pid)


def test_local_mode_never_leaves_loopback(make, tmp_path, ollama, connections, monkeypatch, caplog):
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:3128")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-0000000000")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-0000000000")
    caplog.set_level(logging.DEBUG)
    exports = []
    orch = make(mode="LOCAL", ollama_url=ollama.url, cloud_models={"EDITOR": "openai:beliebig"},
                on_event=lambda e: exports.append((tmp_path / "home" / "dashboard.json").read_text()))
    rid = secret_run(orch, tmp_path)
    assert orch.execute(rid) == "fertig"
    assert connections and {c[0] for c in connections} == {"127.0.0.1"}
    assert any(SECRET in c["messages"][1]["content"] for c in ollama.chats)    # Gegenprobe: der Wert wurde lokal verarbeitet
    assert len(exports) > 10 and not any(SECRET in e for e in exports)
    assert SECRET not in caplog.text
    assert SECRET not in json.dumps(orch.store.rows("SELECT * FROM errors"))


def test_export_is_a_whitelist(make, tmp_path):
    orch = make()
    rid = secret_run(orch, tmp_path)
    orch.execute(rid)
    data = json.loads(orch.config.dashboard_path.read_text())
    assert set(data) == {"schema_version", "app", "app_version", "generated_at", "run", "progress", "agents", "steps", "errors", "usage"}
    assert set(data["steps"][0]) == {"checkpoint", "agent_id", "status", "attempts", "started_at", "finished_at"}
    assert data["run"]["simulated"] is True and data["run"]["status"] == "fertig"


def test_errors_do_not_quote_content(make, tmp_path):
    orch = make(simulated=Scripted(lambda r, b: b | {SECRET: 1}))
    rid = secret_run(orch, tmp_path)
    assert orch.execute(rid) == "fehler"
    assert SECRET not in json.dumps(orch.store.rows("SELECT * FROM errors"))
    assert SECRET not in orch.config.dashboard_path.read_text()


@pytest.mark.parametrize("url", ["http://example.com:11434", "http://192.168.0.5:11434", "https://127.0.0.1", "http://127.0.0.1.evil.test"])
def test_only_loopback_ollama(url):
    with pytest.raises(ProviderError):
        loopback(url)


def test_ollama_cloud_models_are_hidden():
    assert is_cloud_model({"name": "gpt-oss:120b-cloud"}) and is_cloud_model({"name": "x:cloud"})
    assert is_cloud_model({"name": "harmlos:latest", "remote_host": "https://ollama.com"})
    fake = FakeOllama([{"name": "x:cloud", "size": 1}, {"name": "riesig:70b", "size": 40e9}])
    provider = OllamaProvider(fake.url, 8192, 12, 5)
    for wanted in ("x:cloud", "auto"):
        with pytest.raises(ProviderError, match="installiert"):
            provider.resolve(wanted)
    fake.server.shutdown()


def test_no_silent_truncation(ollama):
    provider = OllamaProvider(ollama.url, 8192, 12, 5)
    with pytest.raises(ProviderError, match="zu lang"):
        provider.complete("auto", Request("ANALYST", "analyse", "", "x" * 40000, {}, lambda: False))


def test_offline_ollama_does_not_fall_back(make, connections):
    orch = make(mode="LOCAL", ollama_url="http://127.0.0.1:9")
    rid = example_run(orch)
    assert orch.execute(rid) == "fehler"
    assert {c[0] for c in connections} == {"127.0.0.1"}
    assert "ollama_offline" in orch.config.dashboard_path.read_text()


# --- HYBRID / CLOUD: Freigaben ---
class FakeCloud:
    def __init__(self):
        self.sent = []

    def complete(self, model, request):
        self.sent.append(request.user)
        done = SimulatedProvider().complete(model, request)
        return Completion(done.text, model, "cloud", 1000, 1000)


REF = "anthropic:claude-opus-5-6"


@pytest.mark.parametrize("cloud_ok,approve,limit,priced,expected,calls", [
    (False, True, 9, True, "blockiert", 0),     # Dokument nicht freigegeben
    (True, False, 9, True, "blockiert", 0),     # Benutzer lehnt ab
    (True, True, 0.0001, True, "blockiert", 0), # Budget
    (True, True, 9, False, "blockiert", 0),     # kein Preis bekannt
    (True, True, 9, True, "fertig", 1)])
def test_hybrid_gate(make, tmp_path, ollama, cloud_ok, approve, limit, priced, expected, calls):
    cloud, asked = FakeCloud(), []

    def ask(agent, model, text, cost):
        asked.append(text)
        return approve
    orch = make(mode="HYBRID", ollama_url=ollama.url, cloud_models={"EDITOR": REF}, cloud={"anthropic": cloud}, approve=ask,
                max_cost_usd=limit, prices={REF: (4.0, 20.0)} if priced else {})
    rid = secret_run(orch, tmp_path, cloud_ok=cloud_ok)
    assert orch.execute(rid) == expected
    assert len(cloud.sent) == calls
    if calls:
        assert cloud.sent[0] in asked[0]        # gezeigt wird genau das, was gesendet wird
        assert orch.store.cost(rid) == pytest.approx(0.024)


def test_cloud_mode_needs_explicit_models(make):
    orch = make(mode="CLOUD")
    assert orch.execute(example_run(orch)) == "blockiert"


def test_secrets_are_masked():
    assert "abc" not in mask_secrets("Fehler sk-abcdefghijkl und Bearer abcdefghijkl")


def test_config_has_no_key_field(tmp_path):
    assert not [f for f in Config.load(tmp_path).__dataclass_fields__ if "key" in f or "schluessel" in f]


def test_model_is_unloaded_when_memory_is_short(make, ollama, monkeypatch):
    from types import SimpleNamespace

    from aether.providers import ollama as module
    free = [8e9]
    monkeypatch.setattr(module.psutil, "virtual_memory", lambda: SimpleNamespace(available=free[0]))
    orch = make(mode="LOCAL", ollama_url=ollama.url)
    assert orch.execute(example_run(orch)) == "fertig" and ollama.unloads == 0
    free[0] = 1e9
    assert orch.execute(example_run(orch)) == "fertig" and ollama.unloads > 0


def test_other_model_is_unloaded_before_loading_a_second_one(make, ollama, monkeypatch):
    from types import SimpleNamespace

    from aether.providers import ollama as module
    free = [9e9]        # genug für den Betrieb, zu wenig für ein zweites Modell (5,2 GB Datei)
    monkeypatch.setattr(module.psutil, "virtual_memory", lambda: SimpleNamespace(available=free[0]))
    ollama.loaded = [{"name": "anderes:9b"}]
    orch = make(mode="LOCAL", ollama_url=ollama.url)
    assert orch.execute(example_run(orch)) == "fertig"
    assert [m["name"] for m in ollama.loaded] == ["qwen3:8b"] and ollama.unloads == 1
    free[0], ollama.loaded = 20e9, [{"name": "anderes:9b"}]       # viel Platz: beide dürfen bleiben
    assert orch.execute(example_run(orch)) == "fertig"
    assert len(ollama.loaded) == 2 and ollama.unloads == 1
