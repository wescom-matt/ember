"""The wider library: Kiwix word search, the PDF index, and one ranking for all of it. No real server is used."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from ember import kiwix, library, packs
from ember.kiwix import Book, Kiwix

CATALOG = "".join(
    f"<entry><name>{n}</name><title>{t}</title><language>{lang}</language>"
    f'<link href="/content/{n}_2026-01" type="text/html"/></entry>'
    for n, t, lang in (("wikibooks_en_all", "Wikibooks", "eng"), ("zimgit-water_en", "Water Library", "eng"),
                       ("ted_mul", "Talks", "eng,fra")))
ARTICLE = "<html><head><title>x</title></head><script>var a=1;</script>" \
          "<p>Potato &amp; soil</p><p>Plant in spring.</p></html>"


def _items(*titles: str) -> str:
    rows = "".join(f"<item><title>{t}</title><link>/content/wikibooks_en_all_2026-01/{t}</link>"
                   f"<description>about &lt;b&gt;{t}&lt;/b&gt;</description></item>" for t in titles)
    return f"<opensearch:totalResults>{len(titles) * 1000:,}</opensearch:totalResults>{rows}"


@pytest.fixture()
def server(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    asked: list[str] = []

    def fake(url: str, timeout: int, limit: int = 0) -> str:
        asked.append(url)
        if "/catalog/" in url:
            return CATALOG
        if "/search?" in url:
            return _items("Potato") if "potatoes" in url and "zebra" not in url else _items()
        if url.endswith("database.js"):
            return "var DATABASE = [ {'_id': '0', 'ti': 'Safe Water', 'fp': ['Water (1).pdf']}, " \
                "{'ti': 'Scan', 'fp': ['b.pdf']} ];"
        return ARTICLE

    monkeypatch.setattr(kiwix, "call_text", fake)
    monkeypatch.setattr(packs, "call_text", fake)
    return asked


def test_only_words_worth_searching_for() -> None:
    assert kiwix.words("How do I grow the potatoes, please? potatoes!") == ["grow", "potatoes"]
    assert kiwix.words("2013 Nissan Murano's V6") == ["2013", "nissan", "muranos"]


def test_page_text_and_passages() -> None:
    assert kiwix.plain(ARTICLE) == "Potato & soil\nPlant in spring."
    parts = kiwix.passages("a" * 2000 + "\nshort", 900)
    assert [len(p) for p in parts] == [900, 900, 206] and "".join(parts).count("a") == 2000


def test_search_drops_words_until_something_matches(server: list[str]) -> None:
    found = Kiwix("http://127.0.0.1:8090").search("growing potatoes zebra farm", set())
    assert found and found[0]["title"] == "Potato" and "Potato & soil" in found[0]["text"]
    assert not any("ted_mul" in url for url in server)


def test_books_already_in_the_index_are_skipped(server: list[str]) -> None:
    kiwix_ = Kiwix("http://127.0.0.1:8090")
    assert kiwix_.search("growing potatoes", {"wikibooks_en_all_2026-01", "zimgit-water_en_2026-01"}) == []


def test_pdf_index_is_built_and_searched(server: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pages = {"Water%20%281%29.pdf": ["Boil the water. " * 40, "Add eight drops of bleach. " * 30], "b.pdf": ["", ""]}
    monkeypatch.setattr(packs, "call_bytes", lambda url, *_a: url.rsplit("/", 1)[-1].encode())
    monkeypatch.setattr(packs, "_pages", lambda pdf: pages[pdf.decode()])
    lines = list(packs.build("http://127.0.0.1:8090", tmp_path))
    assert any(line.startswith("skipped") and "Scan" in line for line in lines) and lines[-1].startswith("1 books")
    hit = packs.search(tmp_path, ["bleach", "drops"])[0]
    assert hit["title"] == "Safe Water, page 2" and hit["path"].endswith(".pdf#page=2")
    assert packs.search(tmp_path, ['"; DROP', "NEAR("]) == [] and packs.search(tmp_path / "none", ["water"]) == []


def test_a_failed_build_keeps_the_old_index(server: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    old = packs.index_path(tmp_path)
    old.parent.mkdir(parents=True)
    old.write_bytes(b"old")
    monkeypatch.setattr(packs, "call_bytes", lambda *_a: (_ for _ in ()).throw(RuntimeError("down")))
    with pytest.raises(RuntimeError, match="old index was kept"):
        list(packs.build("http://127.0.0.1:8090", tmp_path))
    assert old.read_bytes() == b"old"


def _library(tmp_path: Path) -> library.Library:
    return library.Library("http://127.0.0.1:11434", "http://127.0.0.1:6333", "http://127.0.0.1:8090", tmp_path, "c")


def test_results_are_scored_and_junk_is_dropped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lib = _library(tmp_path)
    titles = ("good", "poor", "Minecraft farm")
    rows = [{"source": "A", "title": t, "path": "", "text": f"potatoes {t}"} for t in titles]
    monkeypatch.setattr(lib._kiwix, "search", lambda q, skip: rows)

    def call(url: str, payload: dict[str, Any], timeout: int) -> dict[str, Any]:
        if url.endswith("/facet"):
            counts = {"/zim/big.zim": 900, "/zim/thin.zim": 3}
            return {"result": {"hits": [{"value": v, "count": n} for v, n in counts.items()]}}
        assert len(payload["input"]) == 2
        return {"embeddings": [[1.0, 0.0] if "good" in t else [0.0, 1.0] for t in payload["input"]]}

    monkeypatch.setattr(library, "call_json", call)
    assert lib.covered() == {"big"}
    assert [h["title"] for h in lib.search("potatoes", [1.0, 0.0])] == ["good"]


def test_a_broken_library_never_costs_the_answer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def down(*_a: Any) -> Any:
        raise RuntimeError("down")

    monkeypatch.setattr(library, "call_json", down)
    monkeypatch.setattr(kiwix, "call_text", down)
    assert _library(tmp_path).search("potatoes", [1.0]) == []


def test_merge_keeps_the_best_and_limits_one_article() -> None:
    hits = [{"title": "A", "source": "s", "score": s, "text": str(s)} for s in (0.9, 0.8, 0.7)]
    out = library.merge("", hits, [{"title": "B", "source": "s", "score": 0.85, "text": "b"}])
    assert [h["score"] for h in out] == [0.9, 0.85, 0.8]


def test_an_unreadable_index_is_not_fatal(tmp_path: Path) -> None:
    path = packs.index_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"not a database at all, just some text that is long enough")
    assert packs.search(tmp_path, ["water"]) == []
    assert Book("a", "b", "c").ident == "c" and sqlite3.sqlite_version


def test_the_right_job_beats_the_right_car() -> None:
    fob = {"title": "Nissan Murano Key Fob", "source": "i", "score": 0.72, "text": "Open the fob."}
    pump = {"title": "Nissan Xterra Water Pump Replacement", "source": "i", "score": 0.70, "text": "Drain the coolant."}
    out = library.merge("How do I replace the water pump on a Nissan Murano?", [fob, pump], [])
    assert out[0]["title"].endswith("Pump Replacement") and out[0]["score"] == 0.70


def test_page_furniture_is_cut() -> None:
    text = "Harvest garlic? Asked Aug 08 '11 at 18:03 Active Oct 01 '20 at 10:00 Viewed 12k times " \
           "When leaves yellow. – Joe Smith Aug 09 '11 at 10:10 Dig it."
    out = library.tidy(text)
    assert "Asked" not in out and "Viewed" not in out and "Joe" not in out and "When leaves yellow." in out


def test_the_index_is_only_built_when_missing_or_old(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    built = []
    monkeypatch.setattr(packs, "build", lambda url, data: built.append(url) or iter(["1 books indexed"]))
    packs.refresh("http://127.0.0.1:8090", tmp_path)
    path = packs.index_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"x")
    packs.refresh("http://127.0.0.1:8090", tmp_path)
    assert len(built) == 1
