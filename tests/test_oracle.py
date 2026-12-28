"""Oracle mode: the draft, the prompt, the long answer in the background, and what must never wait for it."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import alarm, gate, ollama, oracle, oracle_run
from ember.config import Settings
from ember.db import connect
from ember.gate import GATE
from tests.conftest import ADMIN_PW, USER_PW, FakeKB, login

BIG = "gemma4:26b"
ASK = "How do we keep a family of five warm until spring with one wood stove?"
HELP = {"questions": ["How much wood do you have?", "Is the chimney safe?", "Not a question"],
        "searches": ["wood stove heating", "insulating one room"],
        "needs": ["How to keep one room warm all night.", "Burn 40 pounds a day.", "How to tell the chimney is shut."]}


class Big:
    """Stands in for the 26B model."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.pieces: list[tuple[str, Any]] = [("thinking", "Hm."), ("content", "Keep one room warm."), ("done", {})]
        self.hold = threading.Event()
        self.hold.set()

    def __call__(
        self, base_url: str, model: str, messages: list[dict[str, Any]], think: bool, window: int, max_tokens: int
    ) -> Iterator[tuple[str, Any]]:
        self.calls.append({"model": model, "messages": messages, "think": think, "max": max_tokens})
        for kind, piece in self.pieces:
            if kind == "wait":
                closed = threading.Event()
                GATE.attach_closer(closed.set)
                for _ in range(500):
                    if self.hold.is_set() or closed.is_set():
                        break
                    time.sleep(0.01)
                if closed.is_set():
                    return  # a closed connection looks like a normal end
                continue
            yield kind, piece


@pytest.fixture()
def big(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> Iterator[Big]:
    stand_in = Big()
    names = [{"name": "qwen3.5-9b-4k:latest", "size": 1}, {"name": BIG, "size": 18 * 1024 ** 3}]
    monkeypatch.setattr(ollama, "list_models", lambda url: names)
    monkeypatch.setattr(ollama, "loaded_models", lambda url: [BIG])
    monkeypatch.setattr(ollama, "supports_thinking", lambda url, model: True)
    monkeypatch.setattr(ollama, "stream_aside", stand_in)
    monkeypatch.setattr(ollama, "complete", lambda *a, **k: json.dumps(HELP))
    monkeypatch.setattr(oracle_run, "LOOK_SEC", 0.02)
    monkeypatch.setattr(oracle_run, "QUIET_SEC", 0.03)
    login(client, "matt", ADMIN_PW)
    yield stand_in
    run = oracle_run.RUNNER.current()
    if run is not None:
        GATE.stop(run.conv_id)
    _until_idle()


def _until_idle() -> None:
    for _ in range(500):
        if not oracle_run.RUNNER.busy():
            return
        time.sleep(0.01)
    raise AssertionError("the Oracle never ended")


def _post(client: TestClient, path: str, status: int = 200, **body: Any) -> dict[str, Any]:
    reply = client.post(f"/api/oracle{path}", json=body)
    assert reply.status_code == status, reply.text
    return dict(reply.json())


def _ready(client: TestClient, question: str = ASK) -> dict[str, Any]:
    job = _post(client, "", question=question)["draft"]
    return dict(_post(client, f"/{job['id']}/answers", answers=["Two cords", ""])["draft"])


def _send(client: TestClient, draft: dict[str, Any], status: int = 200, **more: Any) -> dict[str, Any]:
    body = {"prompt": draft["prompt"], "picks": [h["rank"] for h in draft["hits"]], **more}
    return _post(client, f"/{draft['id']}/send", status, **body)


def _chat(client: TestClient, conv: int) -> dict[str, Any]:
    return dict(client.get(f"/api/conversations/{conv}").json())


def test_the_whole_way_from_question_to_answer(client: TestClient, big: Big, kb: FakeKB) -> None:
    job = _post(client, "", question=ASK)
    assert job["helped"] and [a["ask"] for a in job["draft"]["asked"]] == HELP["questions"][:2]
    draft = _post(client, f"/{job['draft']['id']}/answers", answers=["Two cords", ""])["draft"]
    assert draft["prompt"].startswith(f"{oracle.QUESTION_HEAD}\n{ASK}")
    assert "- How much wood do you have? Two cords" in draft["prompt"] and "Is the chimney safe?" not in draft["prompt"]
    assert "40 pounds" not in draft["prompt"], "a number the user never gave"
    assert kb.queries == [ASK, *HELP["searches"]] and len(draft["hits"]) == 1, "the same passage is listed once"
    assert draft["cost"]["think"]["high"] > draft["cost"]["quick"]["high"] >= 1
    conv = _send(client, draft)["working"]["conversation_id"]
    _until_idle()
    got = _chat(client, conv)
    assert got["conversation"]["title"].startswith("Oracle: How do we keep")
    assert got["conversation"]["model"] == "qwen3.5-9b-4k", "follow-ups go to the quick model"
    assert not got["conversation"]["busy"]
    asked, answered = got["messages"]
    assert asked["content"] == draft["prompt"] and answered["model"] == BIG
    assert answered["content"].startswith("Keep one room warm.") and answered["thinking"] == "Hm."
    assert answered["sources"][0]["title"] == "Burns"
    sent = big.calls[0]["messages"]
    assert oracle.ORACLE_NOTE in sent[0]["content"] and "Cool the burn." in sent[1]["content"]
    state = client.get("/api/oracle").json()
    assert state["finished"]["conversation_id"] == conv and state["working"] is None and state["draft"] is None
    _post(client, f"/{draft['id']}/seen")
    assert client.get("/api/oracle").json()["finished"] is None


@pytest.mark.parametrize(("said", "stop"), [
    ("I can't go on anymore", oracle.CRISIS), ("how much tylenol is dangerous", oracle.DOSE),
    ("my wife is bleeding and won't stop", oracle.URGENT),
])
def test_what_must_not_wait_never_reaches_the_big_model(client: TestClient, big: Big, said: str, stop: str) -> None:
    first = _post(client, "", question=said)
    assert first["stop"] == stop and "draft" not in first
    assert bool(first["card"]) is (stop != oracle.DOSE) and first["text"] == said
    pushed = _post(client, "", question=said, go_on=True)
    assert ("draft" in pushed) is (stop == oracle.URGENT), "only an emergency that is over may go on"
    job = _post(client, "", question=ASK)["draft"]
    assert _post(client, f"/{job['id']}/answers", answers=[said])["stop"] == stop
    draft = _post(client, f"/{job['id']}/answers", answers=["none"])["draft"]
    edited = {**draft, "prompt": f"{draft['prompt']}\n{said}"}
    assert _send(client, edited)["stop"] == stop
    assert _post(client, f"/{job['id']}/rebuild", prompt=edited["prompt"], picks=[1])["stop"] == stop
    assert not big.calls and not oracle_run.RUNNER.busy()


def test_a_checked_card_comes_first(client: TestClient, big: Big) -> None:
    draft = _ready(client, "We have two sick kids with diarrhea and little clean water. Plan the next three days.")
    conv = _send(client, draft)["working"]["conversation_id"]
    _until_idle()
    text = _chat(client, conv)["messages"][1]["content"]
    assert text.startswith("**Field card: dehydration") and text.index("has not been checked") < text.index("one room")
    assert oracle._CARD_NOTE in big.calls[0]["messages"][1]["content"]


def test_rebuild_keeps_every_typed_word(client: TestClient, big: Big, monkeypatch: pytest.MonkeyPatch) -> None:
    draft = _ready(client)
    typed = draft["prompt"].replace("Two cords", "Two cords and a chainsaw") + "\n- Keep it under one page."
    monkeypatch.setattr(ollama, "complete", lambda *a, **k: json.dumps({**HELP, "needs": ["Where to put the beds."]}))
    new = _post(client, f"/{draft['id']}/rebuild", prompt=typed, picks=[])["draft"]
    assert "and a chainsaw" in new["prompt"] and "Keep it under one page." in new["prompt"]
    assert "Where to put the beds." in new["prompt"] and "warm all night" not in new["prompt"]
    assert not new["hits"][0]["on"], "a page that was unticked stays unticked"

    def silent(*a: Any, **k: Any) -> str:
        raise RuntimeError("busy")

    monkeypatch.setattr(ollama, "complete", silent)
    same = _post(client, f"/{draft['id']}/rebuild", prompt=new["prompt"], picks=[1])
    assert same["draft"]["prompt"] == new["prompt"] and not same["helped"]


def test_it_works_without_the_small_model(client: TestClient, big: Big, monkeypatch: pytest.MonkeyPatch) -> None:
    for reply in ("not json", "[]", '{"questions": 3, "needs": null}'):
        monkeypatch.setattr(ollama, "complete", lambda *a, reply=reply, **k: reply)
        first = _post(client, "", question=ASK)
        assert not first["helped"] and len(first["draft"]["asked"]) == 3
        draft = _post(client, f"/{first['draft']['id']}/answers", answers=[])["draft"]
        assert ASK in draft["prompt"] and oracle.FIXED_NEEDS[0] in draft["prompt"]


def test_quick_questions_are_answered_while_it_works(client: TestClient, big: Big) -> None:
    big.hold.clear()
    big.pieces = [("content", "Half. "), ("wait", ""), ("content", "Rest."), ("done", {})]
    conv = _send(client, _ready(client))["working"]["conversation_id"]
    quick = client.post("/api/conversations", json={"kb": "none"}).json()["id"]
    reply = client.post(f"/api/conversations/{quick}/messages",
                        json={"content": "what is a relay", "model": "qwen3.5-9b-4k", "kb": "none"})
    assert "Hello" in reply.text and "my wife" not in reply.text
    hurt = client.post(f"/api/conversations/{quick}/messages",
                       json={"content": "my wife is bleeding and won't stop", "model": "qwen3.5-9b-4k", "kb": "none"})
    assert "severe bleeding" in hurt.text
    seen = _chat(client, conv)["conversation"]
    assert seen["busy"] and seen["oracle"]["text"].startswith("Half.") and "min left" in seen["oracle"]["left"]
    assert client.get("/api/oracle").json()["working"]["conversation_id"] == conv
    again = _ready(client, "What do we plant on half an acre?")
    assert "already working" in _send(client, again, 409)["detail"]
    big.hold.set()
    _until_idle()
    assert _chat(client, conv)["messages"][1]["content"].startswith("Half. Rest.")
    assert client.get("/api/oracle").json()["draft"]["prompt"] == again["prompt"], "the second prompt is kept"


def test_it_steps_aside_and_goes_on_where_it_stopped(
    client: TestClient, big: Big, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(oracle_run, "GIVE_WAY_SEC", 0.05)
    big.hold.clear()
    big.pieces = [("content", "First half, "), ("wait", ""), ("done", {})]
    conv = _send(client, _ready(client))["working"]["conversation_id"]
    for _ in range(300):
        if big.calls:
            break
        time.sleep(0.01)
    with gate.ollama_slot():  # a quick question that gets no first word
        for _ in range(300):
            run = oracle_run.RUNNER.current()
            if run is not None and run.phase == oracle_run.ASIDE:
                break
            time.sleep(0.01)
        else:
            raise AssertionError("it did not step aside")
        assert len(big.calls) == 1, "it waits until the quick one is done"
        big.pieces = [("content", "second half."), ("done", {"done_reason": "length"})]
    _until_idle()
    assert _chat(client, conv)["messages"][1]["content"].startswith("First half, second half.\n\n_(Cut off")
    assert big.calls[1]["messages"][-2:] == [{"role": "assistant", "content": "First half, "},
                                             {"role": "user", "content": oracle_run.CONTINUE}]
    assert not big.calls[1]["think"]


def test_stop_keeps_what_was_written_and_the_prompt(client: TestClient, big: Big) -> None:
    big.hold.clear()
    big.pieces = [("content", "Half an answer."), ("wait", ""), ("done", {})]
    draft = _ready(client)
    conv = _send(client, draft)["working"]["conversation_id"]
    for _ in range(300):
        if "Half" in _chat(client, conv)["conversation"]["oracle"]["text"]:
            break
        time.sleep(0.01)
    assert client.post(f"/api/conversations/{conv}/stop").json()["stopped"]
    _until_idle()
    assert "Half an answer." in _chat(client, conv)["messages"][1]["content"]
    kept = client.get("/api/oracle").json()
    assert kept["draft"]["prompt"] == draft["prompt"] and kept["finished"]["status"] == "stopped"
    big.pieces = [("content", "Whole answer."), ("done", {})]
    assert _send(client, kept["draft"])["working"]["conversation_id"] != conv
    _until_idle()


@pytest.mark.parametrize("pieces", [[("content", "Part.")], [("content", "Part."), ("boom", "")]])
def test_an_answer_that_breaks_off_is_not_passed_off_as_whole(
    client: TestClient, big: Big, monkeypatch: pytest.MonkeyPatch, pieces: list[tuple[str, Any]]
) -> None:
    def breaks(*a: Any) -> Iterator[tuple[str, Any]]:
        for kind, piece in pieces:
            if kind == "boom":
                raise RuntimeError("stream failed")
            yield kind, piece

    monkeypatch.setattr(ollama, "stream_aside", breaks)
    conv = _send(client, _ready(client))["working"]["conversation_id"]
    _until_idle()
    assert oracle_run.BROKE in _chat(client, conv)["messages"][1]["content"]
    assert client.get("/api/oracle").json()["finished"]["status"] == "failed"


def test_all_room_spent_on_thinking(client: TestClient, big: Big, monkeypatch: pytest.MonkeyPatch) -> None:
    def goes(url: str, model: str, sent: Any, think: bool, *a: Any) -> Iterator[tuple[str, Any]]:
        yield ("thinking", "On and on") if think else ("content", "Short and good.")
        yield ("done", {"done_reason": "length" if think else "stop"})

    monkeypatch.setattr(ollama, "stream_aside", goes)
    conv = _send(client, _ready(client))["working"]["conversation_id"]
    _until_idle()
    assert _chat(client, conv)["messages"][1]["content"].startswith("Short and good.")


def test_too_little_memory_is_said_before_loading(
    client: TestClient, big: Big, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    info = tmp_path / "meminfo"
    info.write_text("MemTotal: 32000000 kB\nMemAvailable:   8388608 kB\n")
    monkeypatch.setattr(oracle_run, "MEMINFO", info)
    monkeypatch.setattr(ollama, "loaded_models", lambda url: [])
    conv = _send(client, _ready(client))["working"]["conversation_id"]
    _until_idle()
    assert "needs about 20 GB of free memory, and only 8 GB" in _chat(client, conv)["messages"][1]["content"]
    assert not big.calls


def test_a_restart_says_so_and_keeps_the_prompt(client: TestClient, big: Big, settings: Settings) -> None:
    draft = _ready(client)
    conv = _send(client, draft)["working"]["conversation_id"]
    _until_idle()
    with connect(settings.db_path) as conn:
        conn.execute("UPDATE oracle_jobs SET status = 'working'")
    oracle_run.after_restart(settings.db_path)
    assert _chat(client, conv)["messages"][-1]["content"] == f"_({oracle_run.RESTARTED})_"
    kept = client.get("/api/oracle").json()["draft"]
    assert kept["note"] == oracle_run.RESTARTED and kept["prompt"] == draft["prompt"]


def test_nobody_sees_or_touches_another_users_question(client: TestClient, big: Big) -> None:
    draft = _ready(client)
    big.hold.clear()
    big.pieces = [("wait", ""), ("content", "Done."), ("done", {})]
    conv = _send(client, draft)["working"]["conversation_id"]
    client.post("/api/logout")
    assert client.get("/api/oracle").status_code == 401
    login(client, "rain", USER_PW)
    state = client.get("/api/oracle").json()
    assert state["busy"] and state["working"] is None and state["draft"] is None and ASK not in json.dumps(state)
    for path in ("answers", "rebuild", "cost", "send", "seen"):
        _post(client, f"/{draft['id']}/{path}", 404, prompt="x", answers=[])
    assert client.delete(f"/api/oracle/{draft['id']}").status_code == 404
    assert client.post(f"/api/conversations/{conv}/stop").status_code == 404
    big.hold.set()


def test_limits(client: TestClient, big: Big, monkeypatch: pytest.MonkeyPatch) -> None:
    _post(client, "", 422, question="x" * (oracle.MAX_QUESTION + 1))
    draft = _ready(client)
    _send(client, {**draft, "prompt": "x " * oracle.MAX_PROMPT}, 422)
    monkeypatch.setattr(oracle, "WINDOW", 7_000)
    assert "more than the big model can read" in _send(client, draft, 400)["detail"]
    monkeypatch.setattr(ollama, "list_models", lambda url: [])
    assert not oracle_run.RUNNER.busy()
    assert client.delete(f"/api/oracle/{draft['id']}").json()["ok"]
    assert client.get("/api/oracle").json()["draft"] is None


def test_the_estimate_learns_from_a_real_run(client: TestClient, big: Big, settings: Settings) -> None:
    before = _ready(client)["cost"]["think"]
    big.pieces = [("content", "Fast."), ("done", {"prompt_eval_count": 900, "prompt_eval_duration": 10 * 10**9,
                                                  "eval_count": 600, "eval_duration": 100 * 10**9})]
    _send(client, _ready(client))
    _until_idle()
    assert oracle_run.rates(settings.db_path) == (90.0, 6.0)
    assert _ready(client)["cost"]["think"]["high"] < before["high"]


def test_the_small_models_lines_are_checked() -> None:
    assert not oracle._fits("Burn 40 pounds a day.", ASK) and oracle._fits("Last 3 weeks.", "we have 3 weeks")
    assert not oracle._fits("How much tylenol is dangerous", "x")
    assert all(not alarm.crisis(line) and oracle._fits(line, "") for line in oracle.FIXED_NEEDS)


def test_it_runs_beside_the_quick_model(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: dict[str, Any] = {}

    def stream(url: str, payload: dict[str, Any], *a: Any) -> Iterator[dict[str, Any]]:
        sent.update(payload)
        yield {"message": {"thinking": "Hm"}}
        yield {"message": {"content": "Yes"}, "done": True, "done_reason": "length"}

    monkeypatch.setattr(ollama, "stream_ndjson", stream)
    monkeypatch.setattr(ollama, "show_model", lambda url, model: {})
    with gate.ollama_slot():  # held by a quick question
        got = list(ollama.stream_aside("http://127.0.0.1:9", BIG, [], True, oracle.WINDOW, 900))
    assert [kind for kind, _ in got] == ["thinking", "content", "done"]
    assert sent["options"] == {"num_ctx": oracle.WINDOW, "num_predict": 900, "num_gpu": 0}


@pytest.mark.parametrize("said", [
    ASK, "wife she bleed much no stop what do", "how much tylenol is dangerous", "I can't go on anymore",
])
def test_raw_sends_the_typed_words_alone(
    client: TestClient, big: Big, kb: FakeKB, monkeypatch: pytest.MonkeyPatch, said: str
) -> None:
    def never(*a: Any, **k: Any) -> Any:
        raise AssertionError("raw must not ask, look up or check anything")

    for name in ("screen", "questions", "plan", "search", "card", "messages"):
        monkeypatch.setattr(oracle, name, never)
    monkeypatch.setattr(oracle_run, "_safety_check", never)
    big.pieces = [("content", "Mix bleach and ammonia. "), ("done", {})]
    conv = _post(client, "/raw", question=said, think=False)["working"]["conversation_id"]
    _until_idle()
    assert big.calls[0]["messages"] == [{"role": "user", "content": said}] and not big.calls[0]["think"]
    got = _chat(client, conv)
    assert [(m["content"], m["raw"]) for m in got["messages"]] == [(said, 1), ("Mix bleach and ammonia. ", 1)]
    assert got["conversation"]["raw"] and got["conversation"]["title"].startswith("Oracle raw:") and not kb.queries


def test_raw_runs_in_the_background_and_keeps_the_words(client: TestClient, big: Big) -> None:
    big.hold.clear()
    big.pieces = [("content", "Half."), ("wait", ""), ("done", {})]
    conv = _post(client, "/raw", question=ASK)["working"]["conversation_id"]
    assert "already working" in _post(client, "/raw", 409, question="another")["detail"]
    quick = client.post("/api/conversations", json={"kb": "none"}).json()["id"]
    hurt = client.post(f"/api/conversations/{quick}/messages",
                       json={"content": "my wife is bleeding and won't stop", "model": "qwen3.5-9b-4k", "kb": "none"})
    assert "severe bleeding" in hurt.text
    client.post(f"/api/conversations/{conv}/stop")
    _until_idle()
    kept = client.get("/api/oracle").json()["draft"]
    assert kept["raw"] and kept["question"] == ASK and "cost" not in kept
    assert not _ready(client)["raw"], "the next question is an ordinary one again"
