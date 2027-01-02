"""Larger contexts on smaller models, and texts long enough to need them."""

from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import budget, config, context, credmem, ollama, textcheck
from ember.config import Settings
from ember.db import connect
from tests.conftest import USER_PW, login

MODEL = "qwen3.5-9b-4k:latest"
NEEDLE = "The spare key is in the blue coffee tin."


@pytest.fixture()
def sent(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> Iterator[list[list[dict[str, Any]]]]:
    """Signed in, with every request to the model kept."""
    calls: list[list[dict[str, Any]]] = []

    def stream(
        url: str, model: str, messages: list[dict[str, Any]], think: bool, *_a: Any
    ) -> Iterator[tuple[str, str]]:
        calls.append(messages)
        yield ("content", "In the coffee tin.")

    monkeypatch.setattr("ember.chat.stream_chat", stream)
    monkeypatch.setattr("ember.agent.stream_chat", stream)
    monkeypatch.setattr(ollama, "max_context", lambda url, model: 262_144)
    login(client, "rain", USER_PW)
    yield calls


def _haystack(chars: int) -> str:
    line = "Day {}: Sam checked tank {} and it was fine. "
    text = "".join(line.format(i, i % 9) for i in range(chars // 40))[:chars]
    return f"{text[: chars // 2]} {NEEDLE} {text[chars // 2 :]}"[:chars].strip()


def _send(c: TestClient, conv: int, text: str, ctx: int, **more: Any) -> Any:
    return c.post(f"/api/conversations/{conv}/messages",
                  json={"content": text, "model": MODEL, "kb": "none", "ctx": ctx, **more})


def _new(c: TestClient) -> int:
    return int(c.post("/api/conversations", json={"kb": "none"}).json()["id"])


def test_sizes_follow_what_the_model_supports() -> None:
    assert budget.ctx_choices(262_144, 1.9, "qwen3.5:2b")[-2:] == [65_536, 131_072]
    assert budget.ctx_choices(131_072, 3.2, "llama3.2:latest")[-1] == 65_536  # over an hour at 128K
    assert budget.ctx_choices(131_072, 1.2)[-1] == 32_768  # takes more, but does not find things in it
    assert budget.ctx_choices(262_144, 9.0)[-1] == 65_536
    assert budget.ctx_choices(32_768, 7.6)[-1] == 32_768
    assert budget.ctx_choices(262_144, 25.2)[-1] == 32_768  # too slow beyond this
    assert budget.ctx_choices(262_144, None)[-1] == 32_768
    assert budget.ctx_choices(None, 3.2)[-1] == 32_768  # Ollama did not say: do not guess higher
    assert budget.ctx_choices(8_192, 3.2) == [4_096, 8_192]


@pytest.mark.parametrize("ctx", budget.CTX_CHOICES)
def test_the_longest_message_fits_its_context_whole(ctx: int) -> None:
    longest = budget.message_chars(ctx)
    assert config.MAX_MESSAGE_CHARS <= longest <= config.MAX_LONG_MESSAGE_CHARS
    if ctx >= budget.WIDE_CTX:
        refs, past = budget.split_refs(budget.plan("m", ctx), longest)
        assert past >= longest
        assert refs > 0
        assert (refs + past) / budget.CHARS_PER_TOKEN < 0.7 * ctx


def test_small_contexts_share_out_their_room_as_before() -> None:
    plan = budget.plan("m", 8_192)
    assert budget.split_refs(plan, 1_000_000) == (plan.chars("refs"), plan.chars("history"))


@pytest.mark.parametrize("ctx", [32_768, 65_536, 131_072])
def test_a_long_text_reaches_the_model_whole_and_stays_for_the_next_question(
    client: TestClient, sent: list[list[dict[str, Any]]], ctx: int
) -> None:
    conv = _new(client)
    text = _haystack(budget.message_chars(ctx) - 100)
    first = _send(client, conv, f"Where is the key?\n\n{text}", ctx)
    assert first.status_code == 200, first.text
    assert text in str(sent[-1][-1]["content"])
    assert "too long for this context" not in first.text
    assert _send(client, conv, "And what colour is it?", ctx).status_code == 200
    assert any(text in str(m["content"]) for m in sent[-1])


def test_a_long_text_in_a_small_context_is_refused_with_advice(
    client: TestClient, sent: list[list[dict[str, Any]]]
) -> None:
    conv = _new(client)
    got = _send(client, conv, _haystack(100_000), 8_192)
    assert got.status_code == 400
    assert "Pick a bigger Context" in got.json()["detail"]
    assert _send(client, conv, "x " * 200_000, 131_072).status_code == 422
    for toggle in ("investigate", "small_steps"):
        assert _send(client, conv, _haystack(60_000), 65_536, **{toggle: True}).status_code == 400
    assert sent == []
    assert client.get(f"/api/conversations/{conv}").json()["messages"] == []


def test_the_saved_context_counts_when_none_is_sent(client: TestClient, sent: list[list[dict[str, Any]]]) -> None:
    conv = _new(client)
    client.patch(f"/api/conversations/{conv}", json={"ctx": 65_536})
    assert _send(client, conv, _haystack(100_000), 65_536).status_code == 200
    body = {"content": _haystack(100_000), "model": MODEL, "kb": "none"}
    assert client.post(f"/api/conversations/{conv}/messages", json=body).status_code == 200


def test_a_chat_cannot_grow_without_end(
    client: TestClient, sent: list[list[dict[str, Any]]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(config, "MAX_CONVERSATION_CHARS", 150_000)
    conv = _new(client)
    assert _send(client, conv, _haystack(100_000), 65_536).status_code == 200
    full = _send(client, conv, _haystack(100_000), 65_536)
    assert full.status_code == 400
    assert "start a new one" in full.json()["detail"]
    assert _send(client, conv, "still works", 65_536).status_code == 200


def test_the_question_is_read_from_either_end() -> None:
    text = "Where is the key? " + "x y " * 50_000 + "Tell me now."
    short = textcheck.gist(text)
    assert len(short) <= config.MAX_MESSAGE_CHARS + 1
    assert short.startswith("Where is the key?") and short.endswith("Tell me now.")
    assert textcheck.gist("short") == "short"


@pytest.mark.parametrize("unit", [
    "my password is ssh key sudo ", "-----BEGIN RSA PRIVATE KEY-----", "-----BEGIN ", "password: '\" ", " \t", "ab",
    "-----END PRIVATE KEY-----", "sudo ",
])
def test_scanning_a_huge_text_for_passwords_is_quick(unit: str) -> None:
    text = (unit * config.MAX_LONG_MESSAGE_CHARS)[: config.MAX_LONG_MESSAGE_CHARS]
    started = time.monotonic()
    credmem.scan(text)
    textcheck.gist(text)
    assert time.monotonic() - started < 3


def test_every_password_and_key_in_a_long_text_is_removed() -> None:
    secrets = [f"hunter{i:05}x" for i in range(1_500)]
    keys = "".join(f"-----BEGIN RSA PRIVATE KEY-----\nkeybody{i}\n-----END RSA PRIVATE KEY-----\n" for i in range(9))
    found = credmem.scan(keys + "\n".join(f"password: {s}" for s in secrets) + "\nunrelated line")
    assert found.private_key and found.found
    assert "keybody" not in found.redacted
    assert not [s for s in secrets if s in found.redacted]
    assert found.redacted.endswith("unrelated line")


def test_short_and_long_secrets_are_scrubbed_together() -> None:
    assert credmem.scrub("pw abc and hunter22, abcd stays", ["abc", "hunter22", "hunter"]) == (
        "pw [redacted] and [redacted], abcd stays"
    )
    assert credmem.scrub("a.c abc", ["a.c"]) == "[redacted] abc"


def test_a_full_wide_chat_is_shortened_not_refused(
    client: TestClient, settings: Settings, sent: list[list[dict[str, Any]]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ollama, "complete", lambda *_a: "They looked for a key.")
    conv = _new(client)
    for _ in range(4):
        assert _send(client, conv, _haystack(60_000), 32_768).status_code == 200
    with connect(settings.db_path) as conn:
        assert conn.execute("SELECT summary FROM conversations").fetchone()[0] == "They looked for a key."
    assert sum(len(str(m["content"])) for m in sent[-1]) < 32_768 * budget.CHARS_PER_TOKEN
    assert context.KEEP_LAST == 4


def test_the_question_is_repeated_after_a_long_file(client: TestClient, sent: list[list[dict[str, Any]]]) -> None:
    conv = _new(client)
    text = _haystack(60_000)
    assert _send(client, conv, f"Where is the key?\n\n[File: log.txt]\n{text}", 32_768).status_code == 200
    asked = str(sent[-1][-1]["content"])
    assert text in asked and asked.endswith("\nWhere is the key?")
    assert client.get(f"/api/conversations/{conv}").json()["conversation"]["title"] == "Where is the key?"
    shown = client.get(f"/api/conversations/{conv}").json()["messages"][0]["content"]
    assert shown.endswith(text)  # the chat shows what was typed, not the repeat
    assert _send(client, conv, "What colour is it?", 32_768).status_code == 200
    assert str(sent[-1][-1]["content"]).endswith(context.BRIEF)
    short = [{"role": "user", "content": "Read this\n\n[File: a.txt]\nabc"}]
    context.ask_again(short)
    assert short[0]["content"].endswith("abc")


def test_a_reply_cut_at_the_limit_says_so() -> None:
    said = list(ollama._read_chat(iter([{"message": {"content": "a"}}, {"done": True, "done_reason": "length"}])))
    assert said == [("content", "a"), ("content", ollama.CUT_SHORT)]
    assert list(ollama._read_chat(iter([{"done": True, "done_reason": "stop"}]))) == []


@pytest.mark.parametrize(("wrote", "why"), [(900, ollama.MEMORY_FULL), (8_192, ollama.CUT_SHORT)])
def test_a_full_memory_is_not_called_a_long_reply(wrote: int, why: str) -> None:
    end = {"done": True, "done_reason": "length", "eval_count": wrote}
    said = list(ollama._read_chat(iter([end]), {"model": "m", "messages": [], "options": {"num_predict": 8_192}}))
    assert said == [("content", why)]


def test_long_texts_are_read_with_precise_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ollama, "resolve_num_ctx", lambda url, model: 65_536)
    assert ollama._chat_options("u", "m", True, True)["num_predict"] == config.MAX_LONG_TEXT_REPLY_TOKENS
    assert ollama._chat_options("u", "m", False)["num_predict"] == budget.MAX_REPLY_TOKENS
    assert ollama._exacting([{"role": "user", "content": "x " * 20_000}])
    assert not ollama._exacting([{"role": "user", "content": "tell me a story"}])
