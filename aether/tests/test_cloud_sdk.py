"""Vertragstest: echte SDKs von OpenAI/Anthropic gegen einen LOKALEN Nachbau der HTTP-Schnittstelle.
Beweist die Form der Anfrage, NICHT eine Verbindung zu den echten Diensten."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from aether.protocol import SCHEMAS
from aether.providers import ProviderError
from aether.providers.base import Request
from aether.providers.cloud import AnthropicProvider, OpenAIProvider

pytest.importorskip("openai")
pytest.importorskip("anthropic")
REQ = Request("EDITOR", "plan", "SYS", "USR", SCHEMAS["plan"], lambda: False)


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-0000000000")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-0000000000")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    seen, state = [], {"stop": "end_turn", "code": 200}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a): ...

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.path, body))
            if state["code"] != 200:
                out, ctype = json.dumps({"error": {"message": f"echo {body}", "type": "x"}}).encode(), "application/json"
            elif "messages" in self.path:
                events = [
                    {"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "x", "content": [],
                     "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 11, "output_tokens": 1}}},
                    {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "{\"a\":1}"}},
                    {"type": "content_block_stop", "index": 0},
                    {"type": "message_delta", "delta": {"stop_reason": state["stop"], "stop_sequence": None}, "usage": {"output_tokens": 7}},
                    {"type": "message_stop"}]
                out, ctype = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode(), "text/event-stream"
            else:
                out, ctype = json.dumps({
                    "id": "r", "object": "response", "created_at": 0, "status": "completed", "model": "x", "parallel_tool_calls": True,
                    "tool_choice": "auto", "tools": [], "output": [{"type": "message", "id": "o", "role": "assistant", "status": "completed",
                                                                  "content": [{"type": "output_text", "text": "{\"a\":1}", "annotations": []}]}],
                    "usage": {"input_tokens": 11, "output_tokens": 7, "total_tokens": 18, "input_tokens_details": {"cached_tokens": 0},
                              "output_tokens_details": {"reasoning_tokens": 0}}}).encode(), "application/json"
            self.send_response(state["code"])
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", seen, state
    srv.shutdown()


def test_anthropic_request(server):
    url, seen, state = server
    done = AnthropicProvider(16000, url).complete("claude-opus-5-6", REQ)
    assert (done.text, done.tokens_in, done.tokens_out) == ('{"a":1}', 11, 7)
    path, body = seen[0]
    assert path == "/v1/messages" and body["output_config"]["format"]["schema"] == SCHEMAS["plan"]
    assert not {"temperature", "tools", "thinking"} & set(body)
    state["stop"] = "refusal"
    with pytest.raises(ProviderError) as err:
        AnthropicProvider(16000, url).complete("claude-opus-5-6", REQ)
    assert err.value.completion.tokens_out == 7


def test_openai_request(server):
    url, seen, _ = server
    done = OpenAIProvider(16000, url).complete("irgendein-modell", REQ)
    assert (done.text, done.tokens_in, done.tokens_out) == ('{"a":1}', 11, 7)
    body = seen[0][1]
    assert body["store"] is False and body["text"]["format"]["strict"] is True


@pytest.mark.parametrize("cls", [AnthropicProvider, OpenAIProvider])
def test_vendor_errors_do_not_echo_content(server, cls):
    url, _, state = server
    state["code"] = 400
    with pytest.raises(ProviderError) as err:
        cls(16000, url).complete("m", REQ)
    assert "USR" not in err.value.detail and "HTTP 400" in err.value.detail
