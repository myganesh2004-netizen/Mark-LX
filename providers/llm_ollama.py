"""
Local LLM provider module supporting Ollama and llama.cpp HTTP endpoints.
Compliant with providers/base.py for completion and streaming methods.
"""
from __future__ import annotations

import json
from typing import Any, AsyncIterator, Iterator, Optional

import httpx

from .base import DEFAULT_CAPS, Field, ToolCall, caps_of


class OllamaLLM:
    """Local runtime provider supporting Ollama and llama.cpp OpenAI-compatible endpoints."""

    def __init__(self, cfg: dict):
        self.endpoint = (cfg.get("endpoint") or "http://localhost:11434").strip().rstrip("/")
        self.model = (cfg.get("model") or "llama3").strip()
        self.api_key = (cfg.get("api_key") or "").strip()
        self.caps = dict(DEFAULT_CAPS)
        self.caps["tool_use"] = True
        self.caps["streaming"] = True

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    def _format_messages(self, messages: list[dict]) -> list[dict]:
        formatted = []
        for m in messages:
            msg = {"role": m.get("role", "user"), "content": m.get("content") or ""}
            if "tool_calls" in m:
                msg["tool_calls"] = m["tool_calls"]
            if "tool_call_id" in m:
                msg["tool_call_id"] = m["tool_call_id"]
            if "name" in m:
                msg["name"] = m["name"]
            formatted.append(msg)
        return formatted

    def _format_tools(self, tools: list[dict] | None) -> list[dict] | None:
        if not tools:
            return None
        formatted = []
        for t in tools:
            if "type" in t and t["type"] == "function":
                formatted.append(t)
            else:
                formatted.append({
                    "type": "function",
                    "function": {
                        "name": t.get("name"),
                        "description": t.get("description", ""),
                        "parameters": t.get("parameters", {"type": "OBJECT", "properties": {}})
                    }
                })
        return formatted

    def complete(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        timeout: float = 120.0
    ) -> tuple[str, list[ToolCall]]:
        """Synchronous completion supporting tools and text response."""
        url = f"{self.endpoint}/v1/chat/completions"
        payload = {
            "model": self.model,
            "messages": self._format_messages(messages),
            "stream": False,
        }
        fmt_tools = self._format_tools(tools)
        if fmt_tools:
            payload["tools"] = fmt_tools

        try:
            with httpx.Client(timeout=timeout) as client:
                r = client.post(url, headers=self._headers(), json=payload)
                if r.status_code >= 400:
                    raise RuntimeError(f"Ollama/llama.cpp error {r.status_code}: {r.text}")
                data = r.json()
                choice = (data.get("choices") or [{}])[0]
                message = choice.get("message") or {}
                content = message.get("content") or ""
                
                tool_calls = []
                for tc in message.get("tool_calls") or []:
                    func = tc.get("function") or {}
                    name = func.get("name")
                    args_str = func.get("arguments", "{}")
                    try:
                        args = json.loads(args_str) if isinstance(args_str, str) else args_str
                    except Exception:
                        args = {}
                    tool_calls.append(ToolCall(
                        id=tc.get("id", f"call_{len(tool_calls)}"),
                        name=name,
                        args=args
                    ))
                return content, tool_calls
        except Exception as e:
            raise RuntimeError(f"Local LLM completion failed: {e}") from e

    def stream(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        timeout: float = 120.0
    ) -> Iterator[str]:
        """Streaming completion yielding text chunks."""
        url = f"{self.endpoint}/v1/chat/completions"
        payload = {
            "model": self.model,
            "messages": self._format_messages(messages),
            "stream": True,
        }
        fmt_tools = self._format_tools(tools)
        if fmt_tools:
            payload["tools"] = fmt_tools

        try:
            with httpx.Client(timeout=timeout) as client:
                with client.stream("POST", url, headers=self._headers(), json=payload) as r:
                    if r.status_code >= 400:
                        raise RuntimeError(f"Ollama/llama.cpp error {r.status_code}: {r.text}")
                    for line in r.iter_lines():
                        if not line:
                            continue
                        if line.startswith("data: "):
                            line = line[6:]
                        if line.strip() == "[DONE]":
                            break
                        try:
                            obj = json.loads(line)
                            delta = (obj.get("choices") or [{}])[0].get("delta") or {}
                            content = delta.get("content")
                            if content:
                                yield content
                        except Exception:
                            continue
        except Exception as e:
            raise RuntimeError(f"Local LLM stream failed: {e}") from e

    def probe(self) -> tuple[bool, str]:
        """Probe local Ollama / llama.cpp availability and model catalog."""
        url = f"{self.endpoint}/v1/models"
        try:
            with httpx.Client(timeout=5.0) as client:
                r = client.get(url, headers=self._headers())
                if r.status_code >= 400:
                    return False, f"Endpoint answered with status {r.status_code}"
                data = r.json()
                models = [m.get("id", "") for m in (data.get("data") or data.get("models") or [])]
                if models:
                    return True, f"Connected. Available models: {', '.join(models[:5])}"
                return True, "Connected successfully."
        except Exception as e:
            return False, f"Could not connect to {self.endpoint}: {e}"


def _make(cfg: dict) -> OllamaLLM:
    return OllamaLLM(cfg)


PROVIDER = {
    "id": "llm_ollama",
    "kind": "llm",
    "label": "Ollama / llama.cpp (Local)",
    "hint": "Run open source LLMs locally via Ollama or llama.cpp OpenAI-compatible API",
    "requires": ("httpx",),
    "catalog": (
        {"id": "ollama", "label": "Ollama / Local", "note": "Local runtime endpoint", "local": True, "values": {}},
    ),
    "needs": (
        Field("endpoint", "API Endpoint", default="http://localhost:11434", required=True,
              hint="Ollama or llama.cpp base URL (e.g. http://localhost:11434)"),
        Field("model", "Model Name", default="llama3", required=True,
              hint="Name of the loaded local model"),
        Field("api_key", "API Key", kind="secret", default="", required=False,
              hint="Optional bearer token if authentication is enabled"),
    ),
    "caps": {"tool_use": True, "streaming": True},
    "factory": _make,
}


def available() -> bool:
    return True
