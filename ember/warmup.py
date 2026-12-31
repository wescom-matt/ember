"""Loads a model when it is picked, so the wait comes before the first question and not after it."""

from __future__ import annotations

import logging
import time
from typing import Any

from ember import card, config, ollama
from ember.gate import loading_model, ollama_slot, slot_busy
from ember.httpjson import call_json

LOG = logging.getLogger("ember.warmup")


def load(base_url: str, model: str, chosen_ctx: int) -> dict[str, Any]:
    """{"state": "ready" | "busy" | "failed"}. Never waits for, or pushes out, a model that is answering someone."""
    if slot_busy():
        return {"state": "busy"}
    window = ollama.window_for(base_url, model, chosen_ctx)  # another size would make Ollama load it a second time
    options = {"num_ctx": window, **ollama.card_options(base_url, model, window)}
    body = {"model": model, "stream": False, "keep_alive": config.OLLAMA_KEEP_ALIVE, "options": options}
    began = time.monotonic()
    try:
        with ollama_slot(), loading_model():
            done = _load(base_url, body)
    except (RuntimeError, ValueError) as exc:
        LOG.warning("could not load %s: %s", model, exc)
        return {"state": "failed"}
    state = "failed" if done.get("error") else "ready"
    LOG.info("model %s window %d: %s after %.1f s", model, window, state, time.monotonic() - began)
    return {"state": state, "ctx": window}


def _load(base_url: str, body: dict[str, Any]) -> dict[str, Any]:
    try:
        return call_json(f"{base_url}/api/generate", body, config.MODEL_LOAD_SEC)
    except RuntimeError as exc:
        if not card.step_back(body, exc):
            raise
    return call_json(f"{base_url}/api/generate", body, config.MODEL_LOAD_SEC)
