"""OpenAI- und Anthropic-Anbindung über die offiziellen SDKs. Nur über den Router erreichbar."""
from __future__ import annotations

import os
import subprocess
import sys

from .base import Cancelled, Completion, ProviderError, Request

ENV = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}


def api_key(vendor: str) -> str:
    """Umgebungsvariable, sonst macOS-Schlüsselbund (Dienst aether-openai / aether-anthropic)."""
    if key := os.environ.get(ENV[vendor]):
        return key
    if sys.platform == "darwin":
        res = subprocess.run(["/usr/bin/security", "find-generic-password", "-s", f"aether-{vendor}", "-w"],
                             capture_output=True, text=True, timeout=30)
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    raise ProviderError("schluessel_fehlt", f"Kein API-Schlüssel gefunden ({ENV[vendor]} oder Schlüsselbund „aether-{vendor}“).")


def _translate(exc: Exception, vendor: str) -> ProviderError:
    # Bewusst ohne Antworttext: Fehlermeldungen der Anbieter können Eingaben zitieren.
    status = getattr(exc, "status_code", None)
    return ProviderError(f"{vendor}_fehler", f"{vendor}: {type(exc).__name__}" + (f" (HTTP {status})" if status else ""))


class AnthropicProvider:
    def __init__(self, max_output_tokens: int, base_url: str | None = None):
        self.max_output, self.base_url = max_output_tokens, base_url

    def complete(self, model: str, request: Request) -> Completion:
        try:
            import anthropic
        except ImportError:
            raise ProviderError("paket_fehlt", "Paket „anthropic“ fehlt: pip install 'aether[cloud]'") from None
        client = anthropic.Anthropic(api_key=api_key("anthropic"), base_url=self.base_url)
        try:
            with client.messages.stream(
                model=model, max_tokens=self.max_output, system=request.system,
                messages=[{"role": "user", "content": request.user}],
                output_config={"effort": "medium", "format": {"type": "json_schema", "schema": request.schema}},
            ) as stream:
                for i, _ in enumerate(stream):
                    if request.cancelled():
                        raise Cancelled
                    if i % 20 == 0:
                        request.on_progress(i)
                msg = stream.get_final_message()
        except anthropic.APIError as exc:
            raise _translate(exc, "anthropic") from None
        text = next((b.text for b in reversed(msg.content) if b.type == "text"), "")
        done = Completion(text, model, "cloud", msg.usage.input_tokens, msg.usage.output_tokens)
        if msg.stop_reason != "end_turn":
            err = ProviderError("anthropic_stopp", f"anthropic: Antwort nicht verwendbar ({msg.stop_reason}).")
            err.completion = done  # Kosten sind trotzdem angefallen
            raise err
        return done


class OpenAIProvider:
    def __init__(self, max_output_tokens: int, base_url: str | None = None):
        self.max_output, self.base_url = max_output_tokens, base_url

    def complete(self, model: str, request: Request) -> Completion:
        try:
            import openai
        except ImportError:
            raise ProviderError("paket_fehlt", "Paket „openai“ fehlt: pip install 'aether[cloud]'") from None
        client = openai.OpenAI(api_key=api_key("openai"), base_url=self.base_url)
        if request.cancelled():
            raise Cancelled
        try:
            resp = client.responses.create(
                model=model, instructions=request.system, input=request.user, store=False,
                max_output_tokens=self.max_output,
                text={"format": {"type": "json_schema", "name": request.kind, "strict": True, "schema": request.schema}})
        except openai.APIError as exc:
            raise _translate(exc, "openai") from None
        usage = resp.usage
        done = Completion(resp.output_text, model, "cloud", usage.input_tokens if usage else 0, usage.output_tokens if usage else 0)
        if resp.status != "completed" or not resp.output_text:
            err = ProviderError("openai_stopp", f"openai: Antwort nicht verwendbar ({resp.status}).")
            err.completion = done
            raise err
        return done
