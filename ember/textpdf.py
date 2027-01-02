"""Turn a web page or a text file into a plain PDF with words in it, so the library can search it."""

from __future__ import annotations

import html.parser
import re
import textwrap
import zlib

WIDTH = 92  # letters on a line of 9 point Courier
LINES = 62
MAX_PAGES = 3_000
_SKIP = frozenset({"script", "style", "nav", "footer", "form", "noscript", "iframe", "svg", "template", "head"})
_BREAK = frozenset({"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "section", "article",
                    "dt", "dd", "pre", "ul", "ol", "blockquote", "hr"})


class _Words(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.title = ""
        self.links: list[str] = []
        self._skip: list[str] = []
        self._pre = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._in_title = tag == "title"
        if tag in _SKIP:
            self._skip.append(tag)
        if tag == "a":
            self.links += [v for k, v in attrs if k == "href" and v]
        self._pre += tag == "pre"
        if tag in _BREAK:
            self.out.append("\n")
        elif tag in ("td", "th"):
            self.out.append("  ")

    def handle_endtag(self, tag: str) -> None:
        self._in_title = False
        if tag in self._skip:
            del self._skip[self._skip.index(tag):]  # a page that forgot to close one does not lose the rest
        self._pre = max(0, self._pre - (tag == "pre"))
        if tag in _BREAK:
            self.out.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif not self._skip:
            self.out.append(data if self._pre else re.sub(r"\s+", " ", data))


def from_html(page: str) -> tuple[str, str, list[str]]:
    """(title, the words of the page, the links on it)."""
    words = _Words()
    words.feed(page)
    words.close()
    text = re.sub(r"[ \t]+\n", "\n", "".join(words.out))
    return " ".join(words.title.split()), re.sub(r"\n\s*\n\s*(?:\n\s*)+", "\n\n", text).strip(), words.links


def _lines(text: str) -> list[str]:
    out: list[str] = []
    for line in text.expandtabs(4).splitlines():
        out += textwrap.wrap(line, WIDTH, drop_whitespace=False, replace_whitespace=False) or [""]
        if len(out) > LINES * MAX_PAGES:
            raise ValueError("the text is too long for one document")
    return out


def _page(lines: list[str]) -> bytes:
    shown = [b"BT /F1 9 Tf 40 790 Td 12 TL"]
    for line in lines:
        raw = "".join(c if c.isprintable() else " " for c in line).encode("cp1252", "replace")
        shown.append(b"(" + re.sub(rb"([\\()])", rb"\\\1", raw) + b") Tj T*")
    return zlib.compress(b"\n".join([*shown, b"ET"]))


def make(title: str, source: str, text: str) -> bytes:
    """The PDF. The title and the source stand at the top, so a search that finds a page shows where it came from."""
    lines = _lines(f"{title}\nSource: {source}\n\n{text}")
    pages = [lines[i:i + LINES] for i in range(0, len(lines), LINES)]
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(pages)))
    parts = [b"<</Type/Catalog/Pages 2 0 R>>", f"<</Type/Pages/Count {len(pages)}/Kids[{kids}]>>".encode(),
             b"<</Type/Font/Subtype/Type1/BaseFont/Courier/Encoding/WinAnsiEncoding>>"]
    for i, page in enumerate(pages):
        body = _page(page)
        parts.append(f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Resources<</Font<</F1 3 0 R>>>>"
                     f"/Contents {5 + 2 * i} 0 R>>".encode())
        parts.append(b"<</Length %d/Filter/FlateDecode>>stream\n%s\nendstream" % (len(body), body))
    out, at = bytearray(b"%PDF-1.4\n"), []
    for number, part in enumerate(parts, 1):
        at.append(len(out))
        out += b"%d 0 obj%s endobj\n" % (number, part)
    table = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(parts) + 1)
    out += b"".join(b"%010d 00000 n \n" % spot for spot in at)
    return bytes(out + b"trailer<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % (len(parts) + 1, table))
