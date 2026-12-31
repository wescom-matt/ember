"""Check that every quote in docs/card-sources.json is on the page it names, then write docs/card-review.md.

Run where the Nomad PDFs and Kiwix are: python scripts/check_card_sources.py /opt/project-nomad/storage/kb_uploads
"""

from __future__ import annotations

import json
import re
import subprocess  # nosec B404 - fixed pdftotext command, no shell
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ember import (  # noqa: E402
    carecards,
    childdoses,
    doses,
    fevercards,
    fieldcare,
    homecards,
    huntcards,
    nohelp,
    urgentcards,
    watercards,
)
from ember.httpjson import call_text  # noqa: E402
from ember.kiwix import plain  # noqa: E402

PDFTOTEXT = "/usr/bin/pdftotext"
TIMEOUT_SEC = 120
OLDER = {"snakebite"}  # cards in fieldcare.py whose quotes are recorded too
KIWIX = "http://127.0.0.1:8090"
# Checked by hand on 2026-12-26, not by this script.
_CHANGED = [
    "## Changed: the rehydration card's citation (amounts unchanged)", "",
    "- WHO, [Cholera outbreaks](https://www.who.int/news-room/questions-and-answers/item/cholera-outbreaks), "
    "29 September 2026: \"mixing 1 litre of safe water, 6 teaspoons of sugar and half a teaspoon of salt\".",
    "- Where There Is No Doctor (2011), PDF page 199, says half a level teaspoon of salt and **8** level teaspoons "
    "of sugar. The card keeps 6.",
    "- The card's amounts by age after each loose stool were not re-checked this time.", ""]


def _flat(text: str) -> str:
    return " ".join(text.replace("\ufffd", " ").split())


def _page(pdf: Path, number: int) -> str:
    """One page, read both ways: with the layout for table rows, without it for running text."""
    out = []
    for extra in (["-layout"], []):
        command = [PDFTOTEXT, *extra, "-f", str(number), "-l", str(number), str(pdf), "-"]
        run = subprocess.run(command, capture_output=True, check=True, timeout=TIMEOUT_SEC)  # nosec B603  # noqa: S603
        out.append(_flat(run.stdout.decode("utf-8", "replace")))
    return "\n".join(out)


def _books() -> list[str]:
    catalog = call_text(f"{KIWIX}/catalog/v2/entries?count=-1", TIMEOUT_SEC)
    return sorted(set(re.findall(r'href="/content/([^"/]+)"', catalog)))


def _web(books: list[str], part: str, page: str) -> tuple[str, str]:
    """A page of an offline web book, by the start of the book's name."""
    found = [b for b in books if b.startswith(part)]
    if len(found) != 1:
        raise SystemExit(f"expected one book called {part}, found {len(found)}")
    return found[0], _flat(plain(call_text(f"{KIWIX}/content/{found[0]}/{page}", TIMEOUT_SEC)))


def _find(folder: Path, part: str) -> Path:
    found = sorted(folder.glob(f"*{part}*"))
    if len(found) != 1:
        raise SystemExit(f"expected one PDF matching {part}, found {len(found)}")
    return found[0]


def _texts() -> list[tuple[str, str, list[dict[str, Any]]]]:
    """(heading, the text it checks, its quoted lines), for the cards and then for their steps when nobody can come."""
    out = []
    new = (*urgentcards.CARDS, *urgentcards.LAST, *homecards.CARDS, *carecards.HEALTH, *carecards.FOOD,
           *huntcards.CARDS, *watercards.CARDS, *fevercards.CARDS)
    whole = {card.title: fieldcare.show(card) for card in new}
    whole |= {card.title: fieldcare.show(card) for card in fieldcare.CARDS if card.title in OLDER}
    alone = {title: nohelp.shown(title) for title in nohelp.STEPS}
    amounts = {dose.name: doses._shown(dose) for dose in doses.DOSES}
    child = {one.name: childdoses.table(one) for one in childdoses.MEDICINES}
    for name, texts, tail in (("card-sources", whole, ""), ("nohelp-sources", alone, f": {nohelp.HEAD.lower()}"),
                              ("dose-sources", amounts, ": how much is too much"),
                              ("child-dose-sources", child, ": how much to give a child")):
        rows = json.loads((ROOT / "docs" / f"{name}.json").read_text(encoding="utf-8"))
        if set(texts) != set(rows):
            raise SystemExit(f"{name}: cards and quotes do not match: " + ", ".join(sorted(set(texts) ^ set(rows))))
        out += [(title + tail, texts[title], rows[title]) for title in rows]
    return out


def main(folder: Path) -> int:
    sources = _texts()
    lines = ["# Card review sheet", "", "Each new card, then the source lines behind it. "
             "Page numbers are PDF pages (the viewer's count), not the printed ones. A web address is a page in the "
             "offline library.", ""]
    missing = online = 0
    pages: dict[tuple[str, str], tuple[str, str]] = {}
    books = _books()
    for title, text_shown, rows in sources:
        lines += [f"## {title}", "", text_shown.strip(), "",
                  "| book | page | quoted line | found |", "|---|---|---|---|"]
        for row in rows:
            if "web" in row:  # not in the offline library: read online by hand, on the date given
                lines.append(f"| {row['web']} | {row['page']} | {row['quote']} | not in the library |")
                online += 1
                continue
            key = (row.get("zim") or row["pdf"], str(row["page"]))
            if key not in pages:
                if "zim" in row:
                    pages[key] = _web(books, *key)
                else:
                    pdf = _find(folder, key[0])
                    pages[key] = pdf.name.split(".pdf")[0], _page(pdf, int(key[1]))
            name, text = pages[key]
            found = _flat(row["quote"]) in text
            missing += not found
            if not found:
                print(f"NOT FOUND: {title}: {key[0]} {key[1]}: {row['quote']}")
            lines.append(f"| {name} | {key[1]} | {row['quote']} | {'yes' if found else '**NO**'} |")
        lines.append("")
    lines += _CHANGED
    (ROOT / "docs" / "card-review.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"{sum(len(rows) for _, _, rows in sources) - online} quotes checked, {missing} not found, "
          f"{online} from web pages that are not in the library")
    return 1 if missing else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    raise SystemExit(main(Path(sys.argv[1])))
