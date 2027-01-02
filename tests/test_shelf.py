"""The library skill: find a manual, check it, turn a page into a PDF, add it, and prove that a search finds it."""

from __future__ import annotations

import dataclasses
import json
import shutil
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import agent, endless, practice, shelf, skills, textpdf, webget
from ember.classifier import RISKY, SAFE, classify
from ember.config import Settings, load_settings
from tests.test_exec import Script, _events, _send, exec_client  # noqa: F401  # exec_client is a fixture

LONG = "The tuner matches antennas from 6 to 1600 ohms. Press TUNE for two seconds to start. " * 12
needs_pdf_tools = pytest.mark.skipif(not shutil.which("pdftotext"), reason="pdftotext is not on this computer")


class Nomad(BaseHTTPRequestHandler):
    """Takes uploads and calls them indexed, as the real one does after a while."""
    files: list[dict[str, Any]] = []
    sent: list[bytes] = []

    def do_GET(self) -> None:
        body: Any = {"files": self.files} if self.path.endswith("/files") else []
        self._say(json.dumps(body).encode())

    def do_POST(self) -> None:
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        self.sent.append(raw)
        name = raw.split(b'filename="', 1)[1].split(b'"', 1)[0].decode() + "-0123456789ab.pdf"
        self.files.append({"fileName": name, "state": "indexed", "chunksEmbedded": 7})
        self._say(json.dumps({"fileName": name}).encode())

    def _say(self, body: bytes) -> None:
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        return


@pytest.fixture()
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Settings]:
    Nomad.files, Nomad.sent = [], []
    server = HTTPServer(("127.0.0.1", 0), Nomad)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(shelf, "_found_by_search", lambda s, q, g: True)
    monkeypatch.setattr(shelf, "_sticks", lambda: [tmp_path / "stick"])
    yield dataclasses.replace(load_settings(), nomad_url=f"http://127.0.0.1:{server.server_port}",
                              shelf_dir=tmp_path / "shelf")
    server.shutdown()
    server.server_close()


@needs_pdf_tools
def test_a_text_file_from_a_stick_ends_up_in_the_library(library: Settings, tmp_path: Path) -> None:
    (tmp_path / "stick").mkdir()
    note = tmp_path / "stick" / "MFJ-993B notes.txt"
    note.write_text(f"MFJ-993B IntelliTuner\n{LONG}")
    monkey = shelf._archive
    shelf._archive = lambda wanted: []  # type: ignore[assignment]  # no internet in a test
    try:
        assert str(note) in " ".join(shelf.find(library, "MFJ 993B"))
    finally:
        shelf._archive = monkey
    said = " ".join(shelf.add(library, str(note), "MFJ-993B_Manual", "antenna", wait=10))
    assert "7 passages" in said and "finds it" in said and "never says" not in said
    assert (library.shelf_dir / "antenna" / "MFJ-993B_Manual.pdf").read_bytes().startswith(b"%PDF")
    assert "MFJ-993B_Manual: " in (library.shelf_dir / "SOURCES.md").read_text()
    assert b"offgrid-manuals" in Nomad.sent[0]
    assert "in the library already" in shelf.add(library, str(note), "MFJ-993B_Manual")[0]
    assert "same document" in shelf.add(library, str(library.shelf_dir / "antenna" / "MFJ-993B_Manual.pdf"), "Other")[0]
    assert len(Nomad.sent) == 1


@needs_pdf_tools
def test_the_wrong_model_is_noticed(library: Settings, tmp_path: Path) -> None:
    other = tmp_path / "other.txt"
    other.write_text(f"MFJ-949E tuner\n{LONG}")
    said = " ".join(shelf.add(library, str(other), "MFJ-993B_Manual", wait=10))
    assert "never says MFJ-993B" in said


def test_a_long_scan_is_not_called_readable(library: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nomad called a 71-page scan indexed and had kept one passage of it."""
    short = shelf.doubts(shelf.Paper("MFJ-802B_Manual", "x", b"", pages=1))
    scan = shelf.Paper("MFJ-784B_Manual", "x", b"%PDF", pages=71)
    assert "reads the words off" in short[0]
    assert "a search will miss most of it" in shelf.doubts(scan)[0]
    monkeypatch.setattr(shelf, "fetch", lambda source, name, whole: scan)
    assert "Only 7 passages came out of 71 pages" in " ".join(shelf.add(library, "x", wait=10))


@needs_pdf_tools
def test_a_stick_full_of_files_goes_in_at_once(library: Settings, tmp_path: Path) -> None:
    for name in ("radio/a", "radio/b", "power/c", "radio/IC-7300"):
        path = tmp_path / "stick" / f"{name}.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{name.replace('IC-7300', 'another radio')}\n{LONG}")
    (tmp_path / "stick" / "radio" / "broken.pdf").write_bytes(b"%PDF-1.4 cut off")
    with pytest.raises(shelf.ShelfError, match="several sticks"):  # it sees two folders: which one?
        shelf.add_folder(library)
    said = shelf.add_folder(library, str(tmp_path / "stick"))
    assert said[-1].startswith("4 added") and "Left out broken.pdf" in " ".join(said)
    assert any(line.startswith("IC-7300.txt: Its text never says IC-7300") for line in said)
    assert (library.shelf_dir / "power" / "c.pdf").exists()


@pytest.mark.parametrize("page", [b"<html><body>404 not found</body></html>", b"\x00\x01binary", b"too short"])
def test_what_is_not_a_document_is_refused(page: bytes) -> None:
    with pytest.raises(shelf.ShelfError):
        shelf._as_pdf("x", "https://example.com/x", page)


def test_a_web_page_keeps_its_words_and_loses_its_scripts() -> None:
    title, text, links = textpdf.from_html(
        "<html><head><title>CI-V  guide</title><style>p{}</style></head><body><nav>Home</nav><h1>Speed</h1>"
        "<p>19200   baud</p><pre>FE FE 94\n  E0</pre><script>x()</script><a href='two.html'>more</a></body></html>")
    assert title == "CI-V guide" and "19200 baud" in text and "FE FE 94\n  E0" in text
    assert "x()" not in text and "Home" not in text and links == ["two.html"]


@needs_pdf_tools
def test_the_pdf_can_be_read_back() -> None:
    made = textpdf.make("Title (1) \\ two", "https://example.com", "\n".join(f"line {n} µV – ok" for n in range(200)))
    text = shelf._run(["/usr/bin/pdftotext", "-layout", "-", "-"], made).decode()
    assert "Title (1) \\ two" in text and "line 0 µV – ok" in text and "line 199" in text


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://example.com/x", "http://127.0.0.1:8080/api",
                                 "http://192.168.1.1/", "http://localhost/", "https://me:pw@example.com/"])
def test_nothing_in_the_house_is_fetched(url: str) -> None:
    with pytest.raises(webget.WebError):
        webget.get(url)


@pytest.mark.parametrize(("question", "wanted"), [
    ("find the manual for my MFJ-993B and add it to nomad", True),
    ("download the BCD996XT manual and put it in the library", True),
    ("add everything on the usb stick to the library", True),
    ("get the datasheet for a CH340", True),
    ("are the manuals indexed yet?", True),
    ("how do I find the manual release on a garage door?", False),
    ("how do I can green beans?", False),
    ("find my keys", False),
    ("add 40 rounds of 9mm to the inventory", False),
])
def test_the_skill_is_read_when_it_is_needed(question: str, wanted: bool, tmp_path: Path) -> None:
    assert bool(skills.wanted(question, tmp_path)) is wanted


def test_a_skill_of_your_own_needs_no_change_to_ember(tmp_path: Path) -> None:
    folder = tmp_path / "skills"
    folder.mkdir()
    (folder / "pump.md").write_text("title: Prime the pump\nwhen: \\bprime the pump\\b\n---\n1. Close the valve.\n")
    (folder / "bad.md").write_text("title: Broken\nwhen: (\n---\nx\n")
    found = skills.wanted("how do we prime the pump?", tmp_path)
    assert found is not None and "Close the valve" in skills.prompt(found)


def test_looking_is_free_and_adding_waits_for_a_click() -> None:
    assert classify("ember library find MFJ-993B", "linux", "/home/matt").level == SAFE
    assert classify("ember library status", "linux", "/home/matt").level == SAFE
    assert classify("ember library add /media/x.pdf", "linux", "/home/matt").level == RISKY
    assert classify("ember library add-folder /media/x", "linux", "/home/matt").level == RISKY
    assert classify("ember library find x; rm -rf ~/y", "linux", "/home/matt").level == RISKY
    assert classify("/home/matt/x/ember library find x", "linux", "/home/matt").level == RISKY
    assert not practice.look("ember library add /media/x.pdf", "linux").needed
    assert endless.limit_for("ember library add /media/x.pdf", 120) >= 900


def test_a_chat_reads_the_skill_and_runs_it(exec_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    script = Script([{"command": "ember library find MFJ-993B", "on": "P1"}, "It is there already."])
    monkeypatch.setattr(agent, "stream_chat", script)
    ran: list[str] = []
    monkeypatch.setattr("ember.exec_cmd.run_local", lambda cmd, t: ran.append(cmd) or agent.RunResult(0, "Already"))
    events = _send(exec_client, "find the manual for my MFJ-993B and add it to nomad", None)
    assert ran == ["ember library find MFJ-993B"] and events[-1]["type"] == "done"
    assert "Find manuals and add them" in json.dumps(script.seen[0])
