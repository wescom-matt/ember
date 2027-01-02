"""The offline library's shelf: find a manual, check it, make it readable, add it, and prove a search finds it.

`ember library find|add|add-folder|status` does this work the same way every time, for a person in a terminal and
for Ember in a chat. Finding and downloading need the internet. Everything else also works off the grid, with files
from a USB stick.
"""

from __future__ import annotations

import datetime
import getpass
import hashlib
import json
import logging
import os
import re
import secrets
import subprocess  # nosec B404  # fixed programs, no shell
import time
import urllib.parse
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ember import textpdf, webget
from ember.config import Settings
from ember.httpjson import call_json
from ember.kb import NomadKB

LOG = logging.getLogger("ember.shelf")
COLLECTION = "offgrid-manuals"
ITS_COMMAND = re.compile(r"\s*ember\s+(?:library|device)\s")
KINDS = (".pdf", ".txt", ".md", ".html", ".htm")
MAX_SEEN = 20_000
MAX_DEPTH = 5
MAX_SHOWN = 12
MAX_FOLDER = 2_000
MAX_LINKED = 60
WAIT_SEC = 600
LOOK_SEC = 60
ASK_SEC = 30
THIN = 30  # words on a page; fewer and it is a scan
SCAN_READ = 4  # pages: of every longer scan the library kept one passage, and still called it indexed
PAGES_A_PASSAGE = 8  # a manual gives about one passage for every page or two
_SMALL = frozenset({"manual", "the", "for", "and", "pdf", "guide", "a", "of", "to", "user", "users", "document", "my"})


class ShelfError(RuntimeError):
    """Something the user should read as it is."""


@dataclass
class Paper:
    """A document on its way to the library."""
    name: str
    source: str
    data: bytes
    pages: int = 0
    words: int = 0
    start: str = ""
    text: str = ""  # its own words, without the title and source that Ember puts on top of a web page


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", text.lower()) if w not in _SMALL]


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def matches(wanted: str, name: str) -> bool:
    """Whether a name has every word of a question in it. "MFJ 993B" finds "MFJ-993B_Manual.pdf"."""
    words = _words(wanted)
    return bool(words) and all(_plain(w) in _plain(name) for w in words)


# ---------- the library itself ----------

def held(settings: Settings) -> list[dict[str, Any]]:
    """Every file the library knows, with its state."""
    files = call_json(f"{settings.nomad_url}/api/rag/files", None, LOOK_SEC).get("files")
    if not isinstance(files, list):
        raise ShelfError("The library did not give its list of files.")
    return [f for f in files if isinstance(f, dict)]


def _bare(name: str) -> str:
    """Nomad adds "-a97d68b6fe8e.pdf" to what it is given."""
    return re.sub(r"-[0-9a-f]{12}\.\w{1,5}$", "", name)


def _upload(settings: Settings, name: str, data: bytes) -> str:
    """Hand one file over. Returns the name the library gave it."""
    mark = secrets.token_hex(16)
    head = (f'--{mark}\r\nContent-Disposition: form-data; name="collection"\r\n\r\n{COLLECTION}\r\n'
            f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
            "Content-Type: application/pdf\r\n\r\n").encode()
    request = urllib.request.Request(  # noqa: S310  # the settings only take a loopback address
        f"{settings.nomad_url}/api/rag/upload", data=head + data + f"\r\n--{mark}--\r\n".encode(), method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={mark}", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=LOOK_SEC * 2) as answer:  # noqa: S310  # nosec B310
            given = json.loads(answer.read(100_000))
    except (OSError, ValueError) as exc:
        raise ShelfError(f"The library did not take {name}: {exc}") from exc
    return str(given.get("fileName") or "")


def _state(settings: Settings, given: str) -> tuple[str, int]:
    for item in held(settings):
        if item.get("fileName") == given:
            return str(item.get("state") or ""), int(item.get("chunksEmbedded") or 0)
    return "", 0


def _wait(settings: Settings, given: str, seconds: int) -> int:
    """The number of passages once the file is indexed, or 0 when it is still waiting."""
    end = time.monotonic() + seconds
    for _ in range(seconds // 5 + 1):
        state, pieces = _state(settings, given)
        if state == "indexed" and pieces:
            return pieces
        if state == "failed" or time.monotonic() > end:
            break
        time.sleep(5)
    return 0


def _found_by_search(settings: Settings, question: str, given: str) -> bool:
    hits = NomadKB(settings.ollama_url, settings.qdrant_url).search(question, 8)
    return any(_bare(given) in str(hit) for hit in hits)


# ---------- finding ----------

def _sticks() -> list[Path]:
    """Where files wait to be added: USB sticks and the Downloads folder."""
    user = os.environ.get("USER") or getpass.getuser()
    places = [Path("/media") / user, Path("/run/media") / user, Path.home() / "Downloads"]
    return [p for p in places if p.is_dir()]


def _files(top: Path) -> Iterator[Path]:
    seen = 0
    for folder, folders, names in os.walk(top):
        if len(Path(folder).relative_to(top).parts) >= MAX_DEPTH:
            folders.clear()
        folders[:] = sorted(f for f in folders if not f.startswith("."))
        for name in sorted(names):
            seen += 1
            if seen > MAX_SEEN:
                return
            if name.lower().endswith(KINDS) and not name.startswith("."):
                yield Path(folder) / name


def files_in(folder: Path) -> list[Path]:
    """Every document on the shelf."""
    return list(_files(folder)) if folder.is_dir() else []


def _archive_rows(ask: str) -> list[dict[str, Any]]:
    query = urllib.parse.urlencode({"q": f"{ask} AND mediatype:texts AND NOT access-restricted-item:true",
                                    "rows": 6, "output": "json"}) + "&fl[]=identifier&fl[]=title"
    answer = webget.get_json(f"https://archive.org/advancedsearch.php?{query}")
    rows = answer.get("response", {}).get("docs", []) if isinstance(answer, dict) else []
    return [r for r in rows if isinstance(r, dict) and r.get("identifier")]


def _archive(wanted: str) -> list[tuple[str, str]]:
    """(title, address) of PDFs on archive.org. "TS-440" also finds the TS-440S; a name that is in no title is looked
    for in the descriptions."""
    words = [part for word in _words(wanted) for part in word.split("-")][:8]  # its index knows no hyphens
    rows = (_archive_rows(" AND ".join(f"title:{w}*" for w in words))
            or _archive_rows(" AND ".join(f"{w}*" for w in words)))
    out = []
    for row in rows[:6]:
        name = str(row["identifier"])
        listed = webget.get_json(f"https://archive.org/metadata/{urllib.parse.quote(name)}").get("files", [])
        pdfs = [str(f["name"]) for f in listed if str(f.get("name", "")).lower().endswith(".pdf")
                and not str(f["name"]).endswith("_text.pdf")]
        best = [p for p in pdfs if matches(wanted, p)] or pdfs[:1]
        out += [(str(row.get("title"))[:90], f"https://archive.org/download/{name}/{urllib.parse.quote(p)}")
                for p in best[:2]]
    return out


def find(settings: Settings, wanted: str) -> list[str]:
    """Where a document is: already in the library, on a stick, or on the internet."""
    if not _words(wanted):
        raise ShelfError("Say what to look for, for example: ember library find MFJ-993B")
    out = [f"Already in the library: {_bare(str(f.get('fileName')))}" for f in held(settings)
           if matches(wanted, str(f.get("fileName")))][:MAX_SHOWN]
    out += [f"On this computer, not added yet: {path}" for top in _sticks() for path in _files(top)
            if matches(wanted, path.name)][:MAX_SHOWN]
    try:
        out += [f"On the internet: {title}\n  {url}" for title, url in _archive(wanted)]
    except webget.WebError as exc:
        out.append(f"The internet was not searched: {exc}")
    return out or [f"Nothing found for: {wanted}. If you know its web address, add it with: "
                   "ember library add ADDRESS --name NAME"]


# ---------- checking and adding ----------

def _run(args: list[str], data: bytes) -> bytes:
    done = subprocess.run(args, input=data, capture_output=True, timeout=LOOK_SEC, check=False)  # noqa: S603  # nosec B603
    return done.stdout


def check(paper: Paper) -> None:
    """Fill in the pages and words, or say why this is not the document it should be."""
    if not paper.data.startswith(b"%PDF"):
        raise ShelfError(f"{paper.source} is not a PDF. The site sent something else, often a page that says no.")
    about = _run(["/usr/bin/pdfinfo", "-"], paper.data).decode("utf-8", "replace")
    pages = re.search(r"^Pages:\s+(\d+)", about, re.MULTILINE)
    if not pages:
        raise ShelfError(f"{paper.name}: the PDF is damaged or locked, so it was not added.")
    text = " ".join(_run(["/usr/bin/pdftotext", "-", "-"], paper.data).decode("utf-8", "replace").split())
    paper.pages, paper.words, paper.start = int(pages[1]), len(text.split()), text[:200]
    paper.text = paper.text or text


def _as_pdf(name: str, source: str, data: bytes) -> tuple[bytes, str]:
    """(PDF, its own words): a web page or text file becomes a PDF; a PDF stays as it is."""
    if data.startswith(b"%PDF"):
        return data, ""
    if b"\0" in data[:4096]:
        raise ShelfError(f"{source} is neither a PDF, a web page nor a text file.")
    text, title = data.decode("utf-8", "replace"), name.replace("_", " ")
    if re.search(r"<(?:html|body|!doctype)", text[:2000], re.IGNORECASE):
        text = textpdf.from_html(text)[1]
    if len(text.split()) < 50:
        raise ShelfError(f"{source} has almost no words on it, so there is nothing to add.")
    return textpdf.make(title, source, text), text


def _linked(url: str, page: bytes) -> list[str]:
    """The pages under the same folder that a manual in pieces links to."""
    base = url.rsplit("/", 1)[0] + "/"
    links = textpdf.from_html(page.decode("utf-8", "replace"))[2]
    full = [urllib.parse.urljoin(url, link).split("#")[0] for link in links]
    good = [u for u in dict.fromkeys(full) if u.startswith(base) and "?" not in u and u != url
            and not re.search(r"\.(?:pdf|zip|png|jpe?g|gif|css|js|exe)$", u, re.IGNORECASE)]
    return good[:MAX_LINKED]


def _whole(name: str, url: str, first: bytes) -> tuple[bytes, str]:
    """(PDF, its own words) of a manual that is spread over several web pages."""
    parts, own = [], []
    for address in [url, *_linked(url, first)]:
        try:
            page = first if address == url else webget.get(address, 5_000_000)[0]
        except webget.WebError as exc:
            LOG.warning("a page was left out: %s", exc)
            continue
        title, text, _ = textpdf.from_html(page.decode("utf-8", "replace"))
        parts.append(f"{name.replace('_', ' ')}: {title}\n\n{text}")
        own.append(f"{title} {text}")
    return textpdf.make(name.replace("_", " "), url, "\n\n".join(parts)), " ".join(own)


def clean_name(text: str) -> str:
    """A file name that says what is in it."""
    stem = re.sub(r"\.(?:pdf|txt|md|html?|php)$", "", urllib.parse.unquote(text).rsplit("/", 1)[-1], flags=re.I)
    return re.sub(r"[^A-Za-z0-9.-]+", "_", stem).strip("_.-")[:90] or "document"


def fetch(source: str, name: str, whole: bool) -> Paper:
    """The document at a web address or a path, as a checked PDF."""
    if re.match(r"https?://", source):
        data, came_from = webget.get(source)
        named = clean_name(name or source)
        if source.lower().split("?")[0].endswith(".pdf") and not data.startswith(b"%PDF"):
            raise ShelfError(f"{source} sent a web page instead of the PDF. Use another source.")
    else:
        path = Path(source).expanduser()
        if not path.is_file() or path.stat().st_size > webget.MAX_BYTES:
            raise ShelfError(f"There is no file at {source}, or it is larger than 100 MB.")
        data, named, came_from = path.read_bytes(), clean_name(name or path.name), str(path)
    take_all = whole and source.startswith("http") and not data.startswith(b"%PDF")
    made, own = _whole(named, came_from, data) if take_all else _as_pdf(named, came_from, data)
    paper = Paper(named, came_from, made, text=own)
    check(paper)
    return paper


def _models(name: str) -> list[str]:
    """Words like BCD996XT in a name: letters and digits together."""
    return [w for w in _words(name.replace("_", " ")) if re.search(r"[a-z]", w) and re.search(r"\d{2}", w)]


def doubts(paper: Paper) -> list[str]:
    """What a careful person would notice about it."""
    out = []
    if paper.words < THIN * paper.pages:
        return ["It is a scan: the library reads the words off the pictures itself, which takes longer and is less "
                "exact." if paper.pages <= SCAN_READ else
                f"It is a scan of {paper.pages} pages, pictures with no text. The library reads little of a scan "
                "this long, so a search will miss most of it. Look for a copy with text in it."]
    text = _plain(paper.text)
    out += [f"Its text never says {m.upper()}. Check that it is about the right model."
            for m in _models(paper.name) if _plain(m) not in text][:2]
    return out


def _same_file(settings: Settings, paper: Paper) -> str:
    """The name of a copy that is on the shelf already."""
    mark = hashlib.sha256(paper.data).hexdigest()
    for path in _files(settings.shelf_dir) if settings.shelf_dir.is_dir() else ():
        if path.stat().st_size == len(paper.data) and hashlib.sha256(path.read_bytes()).hexdigest() == mark:
            return path.name
    return ""


def _keep(settings: Settings, paper: Paper, topic: str) -> Path:
    """Put the file on the shelf, and write down where it came from."""
    folder = settings.shelf_dir / clean_name(topic or "manuals").lower()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{paper.name}.pdf"
    if path.exists() and path.read_bytes() != paper.data:
        raise ShelfError(f"There is another document named {path.name} on the shelf. Give this one its own --name.")
    path.write_bytes(paper.data)
    with (settings.shelf_dir / "SOURCES.md").open("a", encoding="utf-8") as book:
        book.write(f"- {paper.name}: {paper.source} ({datetime.date.today().isoformat()})\n")
    return path


def add(settings: Settings, source: str, name: str = "", topic: str = "", whole: bool = False,
        wait: int = WAIT_SEC) -> list[str]:
    """One document, from its address or path to a search that finds it."""
    paper = fetch(source, name, whole)
    there = [f for f in held(settings) if _bare(str(f.get("fileName"))) == f"{paper.name}.pdf"]
    if there:
        return [f"{paper.name} is in the library already ({there[0].get('state')})."]
    copy = _same_file(settings, paper)
    if copy and copy != f"{paper.name}.pdf":
        return [f"This is the same document as {copy}, which is on the shelf already. Nothing was added."]
    out = [f"{paper.name}: {paper.pages} pages, {paper.words:,} words. It starts: {paper.start}", *doubts(paper)]
    _keep(settings, paper, topic)
    given = _upload(settings, f"{paper.name}.pdf", paper.data)
    pieces = _wait(settings, given, wait) if wait else 0
    if not pieces:
        return [*out, "Added, and waiting to be indexed. See how it goes with: ember library status"]
    title = paper.name.replace("_", " ")
    seen = _found_by_search(settings, title, given)
    if pieces * PAGES_A_PASSAGE < paper.pages:
        out.append(f"Only {pieces} passages came out of {paper.pages} pages, so most of it cannot be searched.")
    return [*out, f"In the library: {pieces} passages. " + (
        f"A search for \"{title}\" finds it." if seen else
        f"A search for \"{title}\" did NOT bring it up, so ask for it by other words that are in it.")]


def _only_stick() -> str:
    """The one USB stick that is plugged in, when nobody said which folder."""
    sticks = [path for place in _sticks() if place != Path.home() / "Downloads"
              for path in sorted(place.iterdir()) if path.is_dir()]
    if len(sticks) == 1:
        return str(sticks[0])
    raise ShelfError("No USB stick is plugged into Ember's computer." if not sticks else
                     "There are several sticks, so say which one: " + ", ".join(str(s) for s in sticks[:MAX_SHOWN]))


def add_folder(settings: Settings, folder: str = "") -> list[str]:
    """Everything in a folder, for a USB stick full of manuals. Its subfolders become the topics."""
    top = Path(folder or _only_stick()).expanduser()
    if not top.is_dir():
        raise ShelfError(f"There is no folder at {folder}.")
    out, added = [], 0
    for path in list(_files(top))[:MAX_FOLDER]:
        inside = path.relative_to(top).parts
        try:
            said = add(settings, str(path), topic=inside[0] if len(inside) > 1 else top.name, wait=0)
        except (ShelfError, subprocess.SubprocessError, OSError, RuntimeError) as exc:
            out.append(f"Left out {path.name}: {exc}")
            continue
        new = said[-1].startswith("Added")
        added += new
        out += [f"{path.name}: {line}" for line in said[1:-1]] if new else said
    return [*out, f"{added} added. They still have to be indexed, one after the other, before a search finds them; "
                  "see: ember library status"]


def status(settings: Settings) -> list[str]:
    """What is being indexed, and what went wrong."""
    def rows(what: str) -> list[dict[str, Any]]:
        url = f"{settings.nomad_url}/api/rag/{what}"
        with urllib.request.urlopen(url, timeout=ASK_SEC) as answer:  # noqa: S310  # nosec B310  # loopback only
            got = json.loads(answer.read(5_000_000))
        return [r for r in got if isinstance(r, dict)] if isinstance(got, list) else []

    files = held(settings)
    busy, failed = rows("active-jobs"), rows("failed-jobs")
    done = {_bare(str(f.get("fileName"))) for f in files if f.get("state") == "indexed"}
    bad = [f for f in failed if _bare(str(f.get("fileName"))) not in done]  # a second try may have worked
    out = [f"{len(done)} documents are in the library. {len(busy)} are being indexed or waiting."]
    out += [f"Failed: {_bare(str(f.get('fileName')))}: {f.get('error')}" for f in bad[:MAX_SHOWN]]
    return out
