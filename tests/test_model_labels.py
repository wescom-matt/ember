"""Model picker: size from Ollama, short labels from the map, embeddings hidden."""

from __future__ import annotations

from typing import Any

import pytest

from ember import ollama
from ember.model_labels import chat_models, hidden_from_chat, label_for

TAGS: dict[str, Any] = {
    "models": [
        {"name": "gemma4:26b", "size": 10, "details": {"parameter_size": "26.0B"}},
        {"name": "qwen3.5:9b", "size": 9, "details": {"parameter_size": "9.0B"}},
        {"name": "qwen3.5-9b-4k:latest", "size": 9, "details": {"parameter_size": "9.0B"}},
        {"name": "qwen3.5-9b-8k", "size": 9, "details": {"parameter_size": "9.0B"}},
        {"name": "llama3.1:8b", "size": 8, "details": {"parameter_size": "8.0B"}},
        {"name": "qwen2.5-coder:7b", "size": 7, "details": {"parameter_size": "7.6B"}},
        {"name": "llama3.2:latest", "size": 3, "details": {"parameter_size": "3.2B"}},
        {"name": "llama3.2-4k", "size": 3, "details": {"parameter_size": "3.2B"}},
        {"name": "llama3.2:1b", "size": 1, "details": {"parameter_size": "1.2B"}},
        {"name": "llama3.2-1b-4k", "size": 1, "details": {"parameter_size": "1.2B"}},
        {"name": "nomic-embed-text:latest", "size": 1, "details": {"parameter_size": "137M"}},
        {"name": "mystery-model:latest", "size": 4, "details": {"parameter_size": "4.2B"}},
        {"name": "dolphin-llama3:latest", "size": 5, "details": {"parameter_size": "8.0B"}},
        {"name": "dolphin-mistral:7b", "size": 5, "details": {"parameter_size": "7.2B"}},
        {"name": "llama3.1-abliterated:8b", "size": 5, "details": {"parameter_size": "8.0B"}},
        {"name": "wizard-vicuna-uncensored:7b", "size": 5, "details": {"parameter_size": "7.0B"}},
    ]
}


def _by_name(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(row["name"]): row for row in rows}


def test_labels_and_sizes_and_hidden_embed() -> None:
    rows = _by_name(chat_models(TAGS))
    assert "nomic-embed-text:latest" not in rows
    assert hidden_from_chat("nomic-embed-text")
    assert hidden_from_chat("nomic-embed-text:v1.5")
    assert rows["gemma4:26b"]["parameter_size"] == "26.0B"
    assert rows["gemma4:26b"]["label"] == "deepest thinking, slow"
    assert rows["qwen3.5:9b"]["label"] == "thinking, good all-round"
    assert rows["qwen3.5-9b-4k:latest"]["label"] == "thinking, good all-round"
    assert rows["qwen3.5-9b-8k"]["label"] == "thinking, good all-round"
    assert rows["llama3.1:8b"]["label"] == "general, solid"
    assert rows["qwen2.5-coder:7b"]["parameter_size"] == "7.6B"
    assert rows["qwen2.5-coder:7b"]["label"] == "coding"
    assert rows["llama3.2:latest"]["label"] == "fast, basic"
    assert rows["llama3.2-4k"]["label"] == "fast, basic"
    assert rows["llama3.2:1b"]["label"] == "fastest, kinda dumb"
    assert rows["llama3.2-1b-4k"]["label"] == "fastest, kinda dumb"
    assert rows["mystery-model:latest"]["label"] == ""
    assert rows["mystery-model:latest"]["parameter_size"] == "4.2B"
    assert rows["dolphin-llama3:latest"]["label"] == "uncensored · recovery"
    assert rows["dolphin-mistral:7b"]["label"] == "uncensored · recovery"
    assert rows["llama3.1-abliterated:8b"]["label"] == "uncensored · recovery"
    assert rows["wizard-vicuna-uncensored:7b"]["label"] == "uncensored · recovery"


def test_unknown_model_has_no_label() -> None:
    assert label_for("totally-unknown:7b") == ""
    assert label_for("llama3.2:1b") != label_for("llama3.2")
    assert label_for("dolphin-llama3:8b") == "uncensored · recovery"
    assert label_for("dolphin-mistral:latest") == "uncensored · recovery"
    assert label_for("llama3.1:8b-instruct-abliterated") == "uncensored · recovery"
    assert label_for("llama3.1:8b") == "general, solid"


def test_list_models_reads_parameter_size(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_call(url: str, payload: dict[str, Any] | None, timeout: int) -> dict[str, Any]:
        assert url.endswith("/api/tags")
        assert payload is None
        return TAGS

    monkeypatch.setattr(ollama, "call_json", fake_call)
    names = {row["name"] for row in ollama.list_models("http://127.0.0.1:11434")}
    assert "nomic-embed-text:latest" not in names
    assert "gemma4:26b" in names
