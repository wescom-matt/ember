"""Ollama client: list models and stream chat replies."""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from typing import Any

from ember import config
from ember.gate import check_cancel, ollama_slot
from ember.httpjson import call_json, stream_ndjson
from ember.model_labels import chat_models

LOG = logging.getLogger("ember.ollama")


def list_models(base_url: str) -> list[dict[str, Any]]:
    """Chat-capable models only. Embedding models, including nomic-embed-text, are hidden."""
    data = call_json(f"{base_url}/api/tags", None, config.OLLAMA_CONNECT_TIMEOUT_SEC)
    return chat_models(data)


def model_names(base_url: str) -> set[str]:
    return {m["name"] for m in list_models(base_url)}


def normalize_model(name: str, installed: set[str]) -> str | None:
    """Match 'qwen3.5-9b-4k' to 'qwen3.5-9b-4k:latest' and back."""
    if name in installed:
        return name
    if f"{name}:latest" in installed:
        return f"{name}:latest"
    return None


def model_capabilities(base_url: str, model: str) -> set[str]:
    data = call_json(f"{base_url}/api/show", {"model": model}, config.OLLAMA_CONNECT_TIMEOUT_SEC)
    caps = data.get("capabilities")
    if not isinstance(caps, list):
        return set()
    return {str(c) for c in caps[:20]}


def declared_context(base_url: str, model: str) -> int | None:
    """num_ctx set on the model itself, or None if it sets none or can't be asked."""
    try:
        data = call_json(f"{base_url}/api/show", {"model": model}, config.OLLAMA_CONNECT_TIMEOUT_SEC)
    except (RuntimeError, ValueError) as exc:
        LOG.warning("can't read the context size of %s: %s", model, exc)
        return None
    params = data.get("parameters")
    found = re.search(r"^num_ctx\s+(\d{1,7})\s*$", params, re.MULTILINE) if isinstance(params, str) else None
    return int(found.group(1)) if found else None


def supports_thinking(base_url: str, model: str) -> bool:
    return "thinking" in model_capabilities(base_url, model)


def stream_chat(
    base_url: str, model: str, messages: list[dict[str, Any]], think: bool, tools: list[dict[str, Any]] | None = None
) -> Iterator[tuple[str, Any]]:
    """Yield ('content'|'thinking', text) or ('tool_calls', list) until Ollama says done."""
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": True,
        "think": think,
        "keep_alive": "10m",
    }
    if tools:
        payload["tools"] = tools
    if tools or any(m.get("role") == "tool" for m in messages):
        payload["options"] = dict(config.PRECISE_OPTIONS)
    with ollama_slot():
        stream = stream_ndjson(
            f"{base_url}/api/chat",
            payload,
            config.OLLAMA_STREAM_IDLE_TIMEOUT_SEC,
            config.OLLAMA_MAX_STREAM_LINES,
            config.OLLAMA_STREAM_WALL_TIMEOUT_SEC,
        )
        try:
            yield from _read_chat(stream)
        finally:
            closer = getattr(stream, "close", None)
            if closer is not None:
                closer()


def _read_chat(stream: Iterator[dict[str, Any]]) -> Iterator[tuple[str, Any]]:
    for item in stream:
        check_cancel()
        if item.get("error"):
            raise RuntimeError(f"Ollama: {str(item['error'])[:200]}")
        msg = item.get("message")
        if isinstance(msg, dict):
            thinking = msg.get("thinking")
            if isinstance(thinking, str) and thinking:
                yield ("thinking", thinking)
            content = msg.get("content")
            if isinstance(content, str) and content:
                yield ("content", content)
            calls = msg.get("tool_calls")
            if isinstance(calls, list) and calls:
                yield ("tool_calls", calls[:4])
        if item.get("done"):
            return


def complete(
    base_url: str, model: str, messages: list[dict[str, Any]], max_tokens: int,
    schema: dict[str, Any] | None = None,
) -> str:
    """One non-streaming reply (summaries, plans, code steps). No thinking, no tools.

    schema is sent as Ollama's format grammar so the reply is JSON. Callers still
    validate it; a schema is not trusted by itself.
    """
    options: dict[str, Any] = {"num_predict": max_tokens, **config.PRECISE_OPTIONS}
    payload: dict[str, Any] = {
        "model": model, "messages": messages, "stream": False, "think": False,
        "keep_alive": "10m", "options": options,
    }
    if schema is not None:
        options["temperature"] = 0
        payload["format"] = schema
    with ollama_slot():
        check_cancel()
        data = call_json(f"{base_url}/api/chat", payload, config.OLLAMA_STREAM_IDLE_TIMEOUT_SEC)
    msg = data.get("message")
    text = msg.get("content") if isinstance(msg, dict) else None
    if not isinstance(text, str):
        raise RuntimeError("Ollama returned no reply")
    return text.strip()
