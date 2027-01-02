"""The cards as they are drawn on screen, not only as text. Needs node; skipped without it."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from ember import fieldcare

MARKDOWN = Path(__file__).resolve().parent.parent / "ember" / "static" / "markdown.js"
NODE = shutil.which("node")
DRAW = ("global.window={};require(process.argv[1]);"
        "const all=JSON.parse(require('fs').readFileSync(0,'utf8'));"
        "process.stdout.write(JSON.stringify(all.map(t=>window.EmberMD.render(t,{}))));")


def _draw(texts: list[str]) -> list[str]:
    if NODE is None:
        pytest.skip("node is not installed")
    done = subprocess.run(  # noqa: S603 - fixed program, test data
        [NODE, "-e", DRAW, str(MARKDOWN)], input=json.dumps(texts), capture_output=True,
        text=True, timeout=30, check=True)
    return [str(page) for page in json.loads(done.stdout)]


def test_every_card_numbers_its_steps_in_one_list() -> None:
    cards = fieldcare._every_card()
    for card, page in zip(cards, _draw([fieldcare.show(c) for c in cards]), strict=True):
        if card.gentle:  # a talk, not a list of steps
            assert "<ol>" not in page and page.count("<p>") >= len(card.steps), card.title
            continue
        assert page.count("<ol>") == 1, card.title
        outside = page.partition("<ol>")[2].rpartition("</ol>")[0]
        assert outside.count("<li>") - outside.count("<ul>") >= len(card.steps), card.title
        assert "<em>From " in page and "_From" not in page, card.title


def test_altitude_lines_stay_inside_their_step() -> None:
    card = fieldcare.find("how do I can green beans")
    assert card is not None
    page = _draw([fieldcare.show(card)])[0]
    assert "pressure:<ul><li>Dial gauge:" in page and "15 lb above</li></ul></li><li>Start timing" in page


def test_underscores_inside_words_are_left_alone() -> None:
    assert _draw(["set MAX_BUFFER_SIZE and _init_ here"])[0] == "<p>set MAX_BUFFER_SIZE and _init_ here</p>"


def test_a_command_to_run_has_a_copy_button() -> None:
    """Ember wrote "type this command exactly" with the command in single backticks, and no way to copy it."""
    step = "2.  Type this command exactly:\n    `sudo apt update && sudo apt install -y zeek`\n3.  Press Enter."
    on_its_own, in_a_step, names = _draw([step, "1. **Check:** `sudo apt install zeek` (or look first).",
                                        "This uses the `-S` flag on `eth0`, and logs to `~/zeek.log`."])
    assert on_its_own.count("data-copy-code") == 1
    assert "<code>sudo apt update &amp;&amp; sudo apt install -y zeek</code><button" in on_its_own
    assert in_a_step.count("data-copy-code") == 1
    assert "data-copy-code" not in names
