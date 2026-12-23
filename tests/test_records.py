"""Shared records: found by code from the message, private ones stay private, changes can be undone."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import auth, context, records
from ember.db import connect, init_db, now
from tests.conftest import ADMIN_PW, USER_PW, login


def _add(conn: Any, uid: int, kind: str, name: str, **extra: Any) -> int:
    return records.add(conn, uid, {"kind": kind, "name": name, **extra})


@pytest.fixture()
def house(tmp_path: Any) -> Any:
    db = tmp_path / "e.db"
    init_db(db)
    with connect(db) as conn:
        one = auth.create_user(conn, "tester", "throwaway-pass-123", False)
        two = auth.create_user(conn, "other", "throwaway-pass-123", False)
        _add(conn, one, "place", "7 Example Way", aliases="the house")
        _add(conn, one, "equipment", "Generator", aliases="genny, gen set", location="7 Example Way",
             details="4 kW dual fuel")
        _add(conn, one, "item", "Spark plug", qty="3", links=["Generator"])
        _add(conn, one, "item", "Batteries", aliases="gel cell", qty="2", details="200 Ah 12 V")
        _add(conn, one, "note", "Generator worry", details="private to tester")
    return db, one, two


@pytest.mark.parametrize("question", ["How do I fix my generator?", "the GENNY won't start", "my gen set is rough"])
def test_names_and_other_words_find_the_record_and_its_links(house: Any, question: str) -> None:
    db, one, two = house
    with connect(db) as conn:
        text, names = records.lookup(conn, two, question, "", 2000)
    assert names == ["Generator", "Spark plug"]
    assert "4 kW dual fuel" in text and "quantity 3" in text and "private to tester" not in text


def test_places_kinds_follow_ups_and_nothing(house: Any) -> None:
    db, one, _two = house
    with connect(db) as conn:
        assert records.lookup(conn, one, "What is at Example Way?", "", 2000)[1] == ["7 Example Way", "Generator"]
        assert records.lookup(conn, one, "How many battery do we have", "", 2000)[1] == ["Batteries"]
        assert sorted(records.lookup(conn, one, "Show me the inventory", "", 2000)[1]) == ["Batteries", "Spark plug"]
        assert "Generator" in records.lookup(conn, one, "how do I clean it?", "about the generator", 2000)[1]
        assert records.lookup(conn, one, "Why is the sky blue today?", "about the generator", 2000) == ("", [])


def test_what_does_not_fit_is_named(house: Any) -> None:
    db, one, _two = house
    with connect(db) as conn:
        text, names = records.lookup(conn, one, "generator", "", len(records.HEADER) + 70)
    assert names and "did not fit" in text


def test_lookup_goes_with_the_newest_message(house: Any, tmp_path: Any) -> None:
    db, _one, two = house
    with connect(db) as conn:
        conv = int(conn.execute(
            "INSERT INTO conversations(user_id, title, model, created_at, updated_at) VALUES (?, 't', 'm', ?, ?)",
            (two, now(), now()),
        ).lastrowid or 0)
        conn.execute(
            "INSERT INTO messages(conversation_id, role, content, created_at) VALUES (?, 'user', 'genny?', ?)",
            (conv, now()),
        )
    prep = context.prepare(db, tmp_path, "http://127.0.0.1:9", "m", conv, "", "genny?", "SYSTEM", None)
    assert "4 kW dual fuel" in prep.messages[-1]["content"] and "4 kW" not in prep.messages[0]["content"]
    assert prep.notices == ["Checked records: Generator, Spark plug"]


def test_routes_share_protect_and_restore(client: TestClient) -> None:
    login(client, "matt", ADMIN_PW)
    body = {"kind": "equipment", "name": "Inverter", "details": "700 W"}
    shared = client.post("/api/records", json=body).json()
    mine = client.post("/api/records", json={"kind": "note", "name": "Diary", "details": "x"}).json()
    assert shared["shared"] == 1 and mine["shared"] == 0
    assert client.post("/api/records", json={**body, "links": ["nothing"]}).status_code == 400

    login(client, "rain", USER_PW)
    assert [r["name"] for r in client.get("/api/records").json()["items"]] == ["Inverter"]
    assert client.get(f"/api/records/{mine['id']}/history").status_code == 404
    assert client.delete(f"/api/records/{mine['id']}").status_code == 404
    url = f"/api/records/{shared['id']}"
    assert client.patch(url, json={**body, "shared": False}).status_code == 400  # not theirs to hide
    assert client.patch(url, json={**body, "details": "900 W"}).status_code == 200
    assert client.delete(url).status_code == 200
    assert client.get("/api/records").json()["items"] == []
    log = client.get(url + "/history").json()["items"]
    assert [(h["action"], h["by"]) for h in log] == [("deleted", "rain"), ("changed", "rain"), ("added", "matt")]
    assert client.post(f"{url}/restore/{log[1]['id']}").status_code == 200  # back to before the change
    item = client.get("/api/records").json()["items"][0]
    assert item["details"] == "700 W" and item["name"] == "Inverter"
