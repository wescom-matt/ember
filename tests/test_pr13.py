"""PR #13: prose-first prompt, distinct KB hits, word-boundary scratchpad trim."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from ember import budget, kb, taskstate
from ember.db import connect, init_db
from ember.kb import NomadKB
from ember.prompts import SCOPE_LINE, SURVIVAL_PROMPT, SYSTEM_PROMPT, system_prompt

READY_TEXT = (
    "Ready.gov: make a family emergency plan, store water, and keep a battery radio for alerts."
)


def _hit(title: str, text: str, path: str, score: float = 0.7624) -> dict[str, Any]:
    return {
        "score": score,
        "payload": {
            "full_title": title,
            "archive_title": "Ready.gov",
            "article_path": path,
            "text": text,
        },
    }


def _assert_word_clip(original: str, clipped: str, limit: int) -> None:
    assert len(clipped) <= limit
    if len(original) <= limit:
        assert clipped == original
        return
    assert clipped.endswith("…")
    stem = clipped[:-1].rstrip()
    assert original.startswith(stem)
    rest = original[len(stem) :]
    assert rest == "" or rest[0].isspace()


def test_system_prompt_stays_prose_unless_code_is_needed() -> None:
    text = SYSTEM_PROMPT.casefold()
    assert "design, code, and build anything the user directs" not in text
    assert "write the design: schematic or pinout, wiring, and working code" not in text
    assert "plain prose" in text
    assert "trade-offs" in text
    assert "only if asked or needed" in text
    assert "unsolicited code" in text
    assert "even after earlier code turns" in text
    assert "when writing code:" in text
    assert "\ncode: fenced blocks" not in text
    for kept in (
        "CHIRP",
        "ESP32",
        "LoRa",
        "PLCs",
        "3D printing",
        "Nomad",
        "galvanic isolation",
        "dry contacts",
        "RadioLib",
        "MCCI LMIC",
        "US915",
        "Never invent frequencies, part numbers, pinouts, or sources",
        "[1], [2]",
        "host/IP",
        "SSH key or login",
        SCOPE_LINE,
    ):
        assert kept in SYSTEM_PROMPT
    assert SURVIVAL_PROMPT in system_prompt(True)
    assert budget.estimate(SYSTEM_PROMPT) <= 380
    assert budget.estimate(system_prompt(True)) <= 500


def test_dedupe_identical_passages_and_renumber() -> None:
    same = kb._snippet(_hit("Ready.gov plan", READY_TEXT, "ready/a"))
    copy = kb._snippet(_hit("Ready.gov plan", READY_TEXT, "ready/b"))
    spaced = kb._snippet(_hit("Ready.gov plan", "  " + READY_TEXT.replace(" ", "  ") + "  ", "ready/c"))
    other = kb._snippet(_hit("Water storage", "Store one gallon of water per person per day.", "ready/water"))
    radio = kb._snippet(_hit("Battery radio", "Keep a battery or hand-crank radio for alerts.", "ready/radio"))
    out = kb._dedupe([same, copy, spaced, other, radio], 4)
    assert [h["title"] for h in out] == ["Ready.gov plan", "Water storage", "Battery radio"]
    assert [h["rank"] for h in out] == [1, 2, 3]
    assert len({h["text"] for h in out}) == 3


def test_nomad_search_overfetches_and_returns_distinct_hits(monkeypatch: pytest.MonkeyPatch) -> None:
    nomad = NomadKB("http://127.0.0.1:11434", "http://127.0.0.1:6333")
    seen: dict[str, Any] = {}

    def fake_embed(query: str) -> list[float]:
        return [0.0] * kb.NOMAD_VECTOR_SIZE

    def fake_call(url: str, payload: dict[str, Any] | None, timeout_sec: int) -> dict[str, Any]:
        seen["limit"] = None if payload is None else payload.get("limit")
        copies = [_hit("Ready.gov plan", READY_TEXT, f"ready/{i}") for i in range(4)]
        extras = [
            _hit("Water storage", "Store one gallon of water per person per day.", "ready/water", 0.74),
            _hit("Go-bag", "Pack copies of IDs, a flashlight, and spare batteries.", "ready/gobag", 0.73),
            _hit("Evacuation", "Know two ways out of the neighborhood before you leave.", "ready/evac", 0.72),
        ]
        return {"result": copies + extras}

    monkeypatch.setattr(nomad, "_embed", fake_embed)
    monkeypatch.setattr(kb, "call_json", fake_call)
    hits = nomad.search("family emergency plan water radio", 4)
    assert seen["limit"] == kb._fetch_limit(4)
    assert int(seen["limit"] or 0) > 4
    assert [h["rank"] for h in hits] == [1, 2, 3, 4]
    assert [h["title"] for h in hits] == ["Ready.gov plan", "Water storage", "Go-bag", "Evacuation"]
    assert len({h["text"] for h in hits}) == 4


def test_clip_trims_on_word_boundary() -> None:
    raw = "Draft a valley plan about security and water"
    clipped = taskstate.clip(raw, 24)
    _assert_word_clip(raw, clipped, 24)
    assert clipped == "Draft a valley plan…"
    assert taskstate.clip("short goal", 24) == "short goal"
    hard = taskstate.clip("abcdefghij", 6)
    assert hard.endswith("…")
    assert len(hard) <= 6


def test_taskstate_fields_use_word_boundary_clip(tmp_path: Path) -> None:
    db = tmp_path / "ember.db"
    init_db(db)
    long_goal = (
        "Coordinate neighborhood watch about security lighting and radio checks tonight "
        "and keep the clinic generator fueled through the next drill with spare filters "
        "and a written roster for the overnight radio net"
    )
    long_constraint = (
        "Keep fuel use under the weekly ration for the clinic generator and do not run "
        "nonessential loads after dusk without a radio check from the night watch lead "
        "and a second person at the transfer switch panel"
    )
    long_question = (
        "Should we brief the night shift about security coverage before dusk and confirm "
        "the generator transfer switch labeling with the clinic electrician on call "
        "before the overnight radio net opens for the clinic?"
    )
    long_item = (
        "Confirm the generator transfer switch labeling before the next drill starts "
        "and log the fuel remaining in the clinic tank after the radio net closes "
        "and the night watch lead signs the sheet in ink"
    )
    assert len(long_goal) > taskstate.MAX_GOAL
    assert len(long_constraint) > taskstate.MAX_CONSTRAINTS
    assert len(long_question) > taskstate.MAX_QUESTION
    assert len(long_item) > taskstate.MAX_ITEM
    with connect(db) as conn:
        conn.execute(
            "INSERT INTO users(username, pw_hash, is_admin, created_at) VALUES ('m', 'x', 1, 1)"
        )
        conn.execute(
            "INSERT INTO conversations(id, user_id, title, model, kb, created_at, updated_at) "
            "VALUES (1, 1, 't', 'm', 'none', 0, 0)"
        )
        conn.execute(
            "INSERT INTO task_state(conversation_id, goal, constraints, plan, open_question, "
            "decisions, done_items, updated_at) VALUES (1, ?, ?, ?, ?, ?, ?, 0)",
            (long_goal, long_constraint, "[]", long_question, "[]", "[]"),
        )
        loaded = taskstate.load(conn, 1)
        _assert_word_clip(long_goal, loaded["goal"], taskstate.MAX_GOAL)
        _assert_word_clip(long_constraint, loaded["constraints"], taskstate.MAX_CONSTRAINTS)
        _assert_word_clip(long_question, loaded["open_question"], taskstate.MAX_QUESTION)
        conn.execute(
            "INSERT INTO conversations(id, user_id, title, model, kb, created_at, updated_at) "
            "VALUES (2, 1, 't2', 'm', 'none', 0, 0)"
        )
        taskstate.update_after_turn(conn, 2, long_goal, "Plan saved. Continue with the radio net?")
        state = taskstate.load(conn, 2)
        _assert_word_clip(long_goal, state["goal"], taskstate.MAX_GOAL)
        taskstate.record_done(conn, 2, long_item)
        done = taskstate.load(conn, 2)["done_items"][-1]
        _assert_word_clip(long_item, done, taskstate.MAX_ITEM)
        rendered = taskstate.render(state)
        assert len(rendered) <= taskstate.MAX_RENDER
        assert state["goal"] in rendered
