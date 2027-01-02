"""Filling the graphics card, and stepping back when a model does not fit."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from ember import card, code_index, config, kb, library, meaning, ollama, warmup

Q4 = {"family": "qwen35", "quantization_level": "Q4_K_M", "parameter_size": "4.2B"}
MODEL = "qwen3.5:4b"
VECTORS = meaning.vectors  # the real one; tests get a stand-in
FULL = "HTTP 500: cudaMalloc failed: out of memory"
ASK = [{"role": "user", "content": "how do I sharpen a saw"}]


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    card.reset()
    ollama.clear_meta_cache()
    monkeypatch.setattr(config, "FILL_CARD", True)
    monkeypatch.setattr(ollama, "show_model", lambda url, model: {"details": Q4})
    monkeypatch.setattr(ollama, "resolve_num_ctx", lambda url, model: 16384)
    monkeypatch.setattr(ollama, "window_for", lambda url, model, chosen: 16384)
    yield
    card.reset()
    ollama.clear_meta_cache()


def test_only_what_was_measured_fills_the_card(monkeypatch: pytest.MonkeyPatch) -> None:
    assert card.options(MODEL, Q4, 4.2, 16384) == {"num_gpu": 99}
    assert card.options(MODEL, Q4, 4.2, 32768) == {"num_gpu": 99}
    assert card.options(MODEL, Q4, 4.2, 65536) == {}  # does not load at this size
    assert card.options(MODEL, Q4, 4.2, 16384, pictures=True) == {}  # a picture ended the model
    assert card.options("qwen3.5-9b-8k", Q4, 9.0, 8192) == {"num_gpu": 20}
    assert card.options("qwen3.5-9b-4k", Q4, 9.0, 16384) == {"num_gpu": 18}  # what every chat with it gets now
    assert card.options("qwen3.5-9b-4k", Q4, 9.0, 32768) == {}
    assert card.options("gemma4:26b", {**Q4, "family": "gemma4"}, 25.2, 8192) == {}
    assert card.options("big", {**Q4, "quantization_level": "Q8_0"}, 4.2, 8192) == {}
    assert card.options("odd", None, 4.2, 8192) == {} and card.options("odd", Q4, None, 8192) == {}
    monkeypatch.setattr(config, "FILL_CARD", False)
    assert card.options(MODEL, Q4, 4.2, 16384) == {}


def test_step_back_is_only_for_a_model_that_broke() -> None:
    def asked() -> dict[str, Any]:
        return {"model": MODEL, "options": {"num_ctx": 16384, "num_gpu": 99}}

    assert not card.step_back({"model": MODEL, "options": {"num_ctx": 16384}}, RuntimeError(FULL))
    for other in ("HTTP 404: no such model", "request timed out", "stopped"):
        assert not card.step_back(asked(), RuntimeError(other))
    body = asked()
    assert card.step_back(body, RuntimeError(FULL)) and body["options"] == {"num_ctx": 16384}
    assert card.options(MODEL, Q4, 4.2, 16384) == {}  # and it stays that way for a while
    assert card.options(MODEL, Q4, 4.2, 8192) == {"num_gpu": 99}


def _stream(sent: list[dict[str, Any]], parts: int, error: str) -> Any:
    """Fails on the card after `parts` pieces of text; works without it."""
    def stream(url: str, payload: dict[str, Any], *_a: Any) -> Iterator[dict[str, Any]]:
        sent.append({**payload, "options": dict(payload["options"])})
        for _ in range(parts):
            yield {"message": {"content": "part "}}
        if "num_gpu" in payload["options"]:
            raise RuntimeError(error)
        yield {"message": {"content": "whole"}, "done": True}
    return stream


def test_a_chat_that_does_not_fit_is_asked_again(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(ollama, "stream_ndjson", _stream(sent, 0, FULL))
    assert list(ollama.stream_chat("u", MODEL, ASK, False)) == [("content", "whole")]
    assert [s["options"].get("num_gpu") for s in sent] == [99, None]
    assert list(ollama.stream_chat("u", MODEL, ASK, False)) == [("content", "whole")]
    assert len(sent) == 3  # it did not try the card a second time


def test_text_already_shown_is_never_written_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(ollama, "stream_ndjson", _stream(sent, 1, FULL))
    with pytest.raises(RuntimeError, match="out of memory"):
        list(ollama.stream_chat("u", MODEL, ASK, False))
    assert len(sent) == 1


def test_a_picture_leaves_room_on_the_card(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(ollama, "stream_ndjson", _stream(sent, 0, FULL))
    list(ollama.stream_chat("u", MODEL, [{**ASK[0], "images": ["eA=="]}], False))
    assert len(sent) == 1 and "num_gpu" not in sent[0]["options"]


def test_every_kind_of_call_asks_for_the_same_place(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict[str, Any]] = []

    def call(url: str, payload: dict[str, Any], *_a: Any) -> dict[str, Any]:
        sent.append({**payload, "options": dict(payload["options"])})
        if len(sent) in (1, 4):
            raise RuntimeError(FULL)
        return {"message": {"content": "ok"}, "done": True}

    monkeypatch.setattr(ollama, "call_json", call)
    monkeypatch.setattr(warmup, "call_json", call)
    assert ollama.complete("u", MODEL, ASK, 50) == "ok"
    card.reset()
    assert ollama.complete("u", MODEL, ASK, 50) == "ok"
    assert warmup.load("u", MODEL, 0) == {"state": "ready", "ctx": 16384}
    assert [s["options"].get("num_gpu") for s in sent] == [99, None, 99, 99, None]
    assert {s["options"]["num_ctx"] for s in sent} == {16384}


def test_the_search_model_stays_off_the_card(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict[str, Any]] = []

    def call(url: str, payload: dict[str, Any], *_a: Any) -> dict[str, Any]:
        sent.append(payload)
        many = len(payload.get("input") or [])
        return {"embedding": [1.0] * 768, "embeddings": [[1.0] * 768] * many}

    for module in (kb, library, meaning, code_index):
        monkeypatch.setattr(module, "call_json", call)
    kb.NomadKB("u", "q")._embed("saw")
    VECTORS("u", ["saw"])
    code_index.embed("u", ["saw"])
    library.Library._score(type("Shelf", (), {"_ollama": "u"})(), [{"title": "t", "text": "x"}], [1.0] * 768)
    assert len(sent) == 4 and all(s["options"] == {"num_gpu": 0} for s in sent)
