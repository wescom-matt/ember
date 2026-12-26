"""Check that every quote in docs/card-sources.json is on the page it names, then write docs/card-review.md.

Run where the Nomad PDFs are: python scripts/check_card_sources.py /opt/project-nomad/storage/kb_uploads
"""

from __future__ import annotations

import json
import subprocess  # nosec B404 - fixed pdftotext command, no shell
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ember import fieldcare, homecards  # noqa: E402

PDFTOTEXT = "/usr/bin/pdftotext"
TIMEOUT_SEC = 120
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


def _find(folder: Path, part: str) -> Path:
    found = sorted(folder.glob(f"*{part}*"))
    if len(found) != 1:
        raise SystemExit(f"expected one PDF matching {part}, found {len(found)}")
    return found[0]


def main(folder: Path) -> int:
    sources = json.loads((ROOT / "docs" / "card-sources.json").read_text(encoding="utf-8"))
    cards = {card.title: card for card in homecards.CARDS}
    if set(cards) != set(sources):
        raise SystemExit("cards and quotes do not match: " + ", ".join(sorted(set(cards) ^ set(sources))))
    lines = ["# Card review sheet", "", "Each new card, then the source lines behind it. "
             "Page numbers are PDF pages (the viewer's count), not the printed ones.", ""]
    missing = 0
    pages: dict[tuple[str, int], str] = {}
    for title, rows in sources.items():
        lines += [f"## {title}", "", fieldcare.show(cards[title]).strip(), "",
                  "| PDF file | page | quoted line | found |", "|---|---|---|---|"]
        for row in rows:
            pdf = _find(folder, row["pdf"])
            key = (pdf.name, int(row["page"]))
            if key not in pages:
                pages[key] = _page(pdf, key[1])
            found = _flat(row["quote"]) in pages[key]
            missing += not found
            if not found:
                print(f"NOT FOUND: {title}: {row['pdf']} p{row['page']}: {row['quote']}")
            name = pdf.name.split(".pdf")[0]
            lines.append(f"| {name} | {key[1]} | {row['quote']} | {'yes' if found else '**NO**'} |")
        lines.append("")
    lines += _CHANGED
    (ROOT / "docs" / "card-review.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"{sum(len(r) for r in sources.values())} quotes checked, {missing} not found")
    return 1 if missing else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    raise SystemExit(main(Path(sys.argv[1])))
