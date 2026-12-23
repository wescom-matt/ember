"""Sums are done in code; nothing that is cut or left out goes unsaid."""

from __future__ import annotations

from typing import Any

import pytest

from ember import auth, calc, context, memory, ollama, records
from ember.db import connect, init_db, now

BANK = {"name": "Gel cell batteries", "aliases": "battery bank", "qty": "2", "details": "200 Ah, 12 V"}
INVERTER = {"name": "Inverter", "aliases": "", "qty": "", "details": "700 W, 12 V to 120 V"}
PANELS = [{"name": "Solar panels", "aliases": "", "qty": "2", "details": "180 W each"},
          {"name": "Portable solar panel", "aliases": "", "qty": "1", "details": "100 W"}]
HOUSE = [BANK, INVERTER, *PANELS]


def test_battery_runtime_from_records() -> None:
    [line] = calc.work("How long would my batteries run a 100 watt load?", "", HOUSE)
    assert "4,800 Wh" in line and "about 20.4 hours" in line and "50%" in line
    [line] = calc.work("what about 300 watts?", "How long would my batteries run a 100 watt load?", HOUSE)
    assert "about 6.8 hours" in line
    over = calc.work("Can my batteries run a 1.5 kW heater, and how long?", "", HOUSE)
    assert "WARNING" in over[-1] and "700 W" in over[-1]


def test_equipment_ratings_are_not_the_load() -> None:
    [line] = calc.work("With my 700 W inverter, how long will the batteries run a 100 W load?", "", HOUSE)
    assert "At a 100 W load" in line


def test_runtime_from_the_message_alone() -> None:
    [line] = calc.work("How long will two 100 Ah 12 volt lithium batteries run a 60 W DC fridge?", "", [])
    assert "2,400 Wh" in line and "about 32 hours" in line


def test_recharge_and_current() -> None:
    [line] = calc.work("How long to recharge my batteries with the solar panels?", "", HOUSE)
    assert "460 W" in line and "1,380 Wh" in line and "1.7 such days" in line
    [line] = calc.work("How many amps does 700 W draw at 12 volts?", "", [])
    assert "58.3 A" in line and "68.6 A" in line


@pytest.mark.parametrize("question, answer", [
    ("what is 17 * 23.5?", "399.5"), ("(2*200*12)/100", "48"), ("15% of 4,800", "720"), ("calculate 2^10", "1,024"),
])
def test_arithmetic(question: str, answer: str) -> None:
    assert calc.arithmetic(question).endswith(f"= {answer}")


@pytest.mark.parametrize("question", [
    "24/7", "555-1234", "what is 12/23/2026 plus a week", "why is the sky blue?", "I have 3 generators",
    "what is 9**9**9", "__import__('os')", "1/0", "My generator is 4 kW. How do I fix it?",
    "How long should I run my 4 kW generator each week?", "How long to run a 4kW generator to charge my batteries?",
])
def test_left_alone(question: str) -> None:
    assert calc.work(question, "", HOUSE) == []


def _chat(tmp_path: Any, question: str) -> tuple[Any, int, int]:
    db = tmp_path / "e.db"
    init_db(db)
    with connect(db) as conn:
        uid = auth.create_user(conn, "tester", "throwaway-pass-123", False)
        conv = int(conn.execute(
            "INSERT INTO conversations(user_id, title, model, created_at, updated_at) VALUES (?, 't', 'm', ?, ?)",
            (uid, now(), now()),
        ).lastrowid or 0)
        conn.execute("INSERT INTO messages(conversation_id, role, content, created_at) VALUES (?, 'user', ?, ?)",
                     (conv, question, now()))
    return db, uid, conv


def test_result_goes_to_the_model_and_the_screen(tmp_path: Any) -> None:
    question = "How long would my batteries run a 100 watt load?"
    db, uid, conv = _chat(tmp_path, question)
    with connect(db) as conn:
        records.add(conn, uid, {"kind": "equipment", **BANK})
    prep = context.prepare(db, tmp_path, "http://127.0.0.1:9", "m", conv, "", question, "SYSTEM", None)
    assert "about 20.4 hours" in prep.messages[-1]["content"]
    assert any(n.startswith("Calculated by Ember:") and "20.4 hours" in n for n in prep.notices)


def test_cut_message_and_dropped_notes_are_announced(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ollama, "resolve_num_ctx", lambda url, model: 4096)
    question = "start " + "w " * 6000 + "end"
    db, uid, conv = _chat(tmp_path, question)
    with connect(db) as conn:
        for i in range(5):
            memory.add_item(conn, uid, f"note {i}", "x" * 390)
    prep = context.prepare(db, tmp_path, "u", "m", conv, "", question, "SYSTEM", None)
    said = " ".join(prep.notices)
    assert "middle was left out" in said and "3 memory note(s) did not fit" in said
    with connect(db) as conn:
        assert memory.left_out(conn, conv, 4800) == 0


def test_a_sibling_model_does_not_lend_its_context(monkeypatch: pytest.MonkeyPatch) -> None:
    ps = {"models": [{"name": "qwen3.5:9b", "context_length": 8192}, {"name": "llama:latest", "context_length": 4096}]}
    monkeypatch.setattr(ollama, "_cached_get", lambda *a: ps)
    assert ollama.running_context("u", "qwen3.5:4b") is None
    assert ollama.running_context("u", "qwen3.5:9b") == 8192
    assert ollama.running_context("u", "llama") == 4096


def test_inverter_rating_is_checked() -> None:
    [no] = calc.work("can my inverter run a 1200 watt microwave?", "", HOUSE)
    [yes] = calc.work("Can the inverter handle a 300 W pump?", "", HOUSE)
    assert no.startswith("NO:") and "700 W" in no and "within" in yes and "surge" in yes
