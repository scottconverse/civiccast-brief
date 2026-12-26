"""Meeting documents on the open web: which links are documents, and reading one's text.

A document is a PDF, a Word file, a Google Doc, a Google Drive file or a OneDrive share link. Reading one gives its first lines and the
first date written in it, which is what a person checks to see that the source is live.
"""

from __future__ import annotations

import html
import io
import logging
import re
import zipfile
import zlib
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Final
from urllib.parse import urlsplit

from civiccast_brief.citybuild import onedrive
from civiccast_brief.citybuild.fetch import DOCUMENT_BYTES, Fetcher, FetchError, Unreadable
from civiccast_brief.citybuild.page import Link, find_dates, squash

if TYPE_CHECKING:
    from civiccast_brief.citybuild.browser import Browser

_GDOC: Final = re.compile(r"^/document/(?:u/\d+/)?d/([A-Za-z0-9_-]{20,100})")
_DRIVE_FILE: Final = re.compile(r"^/file/(?:u/\d+/)?d/([A-Za-z0-9_-]{20,100})")
_DOC_SUFFIXES: Final = (".pdf", ".docx", ".doc")
_TEXT_SUFFIXES: Final = (".txt", ".text")
_HTML_SUFFIXES: Final = (".html", ".htm")
_PDF_MAGIC: Final = b"%PDF"
_ZIP_MAGIC: Final = b"PK"
_OLE_MAGIC: Final = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_HTML_STARTS: Final = (b"<!doctype html", b"<html", b"<head", b"<body")
#: How many pages of a PDF are read for the proof lines.
PDF_PAGES: Final = 3
#: The most text a Word file's body may unpack to; a larger one is not read.
DOCX_BYTES: Final = 50_000_000
_PARAGRAPH: Final = re.compile(r"<w:p[ >].*?</w:p>", re.DOTALL)
_RUN_TEXT: Final = re.compile(r"<w:t(?: [^>]*)?>([^<]*)</w:t>")


def is_document(url: str) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    path = parts.path
    if host == "docs.google.com":
        return bool(_GDOC.match(path))
    if host == "drive.google.com":
        return bool(_DRIVE_FILE.match(path))
    if onedrive.is_share(url):
        return True
    return path.lower().endswith(_DOC_SUFFIXES)


def sniff_document(content: bytes, url: str = "", content_type: str = "") -> str:
    """What kind of document these bytes are: pdf, docx, doc, html, text, or empty.

    Magic bytes are checked first, then the server's Content-Type, then HTML markup and the
    URL's extension. That lets a CivicPlus Agenda Center link served as
    ``application/octet-stream`` be read as the PDF, Word file, HTML page or text it really is.
    """
    declared = content_type.split(";", 1)[0].strip().lower()
    suffix = urlsplit(url).path.lower()
    if content.startswith(_PDF_MAGIC):
        return "pdf"
    if content.startswith(_ZIP_MAGIC):
        return "docx"
    if content.startswith(_OLE_MAGIC):
        return "doc"
    if "html" in declared:
        return "html"
    if declared.startswith("text/plain"):
        return "text"
    if "pdf" in declared:
        return "pdf"
    if declared in ("application/msword", "application/vnd.ms-word"):
        return "doc"
    if declared == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
        return "docx"
    head = content[:1024].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if head.startswith(_HTML_STARTS):
        return "html"
    if suffix.endswith(_HTML_SUFFIXES):
        return "html"
    if suffix.endswith(".pdf"):
        return "pdf"
    if suffix.endswith(".docx"):
        return "docx"
    if suffix.endswith(".doc"):
        return "doc"
    if suffix.endswith(_TEXT_SUFFIXES):
        return "text"
    return ""


def download_url(url: str) -> str:
    """Where the document's text or bytes can be read without a sign-in."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host == "docs.google.com":
        found = _GDOC.match(parts.path)
        if found:
            return f"https://docs.google.com/document/d/{found[1]}/export?format=txt"
    if host == "drive.google.com":
        found = _DRIVE_FILE.match(parts.path)
        if found:
            return f"https://drive.google.com/uc?export=download&id={found[1]}"
    return url


def kind_of(text: str) -> str:
    """agenda, minutes, packet or document, from a title or a document's first lines."""
    lowered = text.casefold()
    for word in ("minutes", "agenda", "packet"):
        if word in lowered:
            return word
    return "document"


@dataclass(frozen=True)
class Read:
    """A document that was read: what it is and the lines that show it."""

    url: str
    what: str
    pages: int | None
    lines: list[str] = field(default_factory=list)
    first_date: date | None = None


def read_document(url: str, fetcher: Fetcher | Browser, title: str = "") -> Read:
    """Download one document and read its first lines. Raises FetchError when it cannot.

    ``fetcher`` is the plain client, or the browser for a site that opens only in one.
    """
    where = download_url(url)
    page = (
        fetcher.get(where, max_bytes=DOCUMENT_BYTES)
        if isinstance(fetcher, Fetcher)
        else fetcher.get(where)
    )
    content = page.content
    pages: int | None = None
    kind = sniff_document(content, url, page.content_type)
    if kind == "pdf":
        if not content.startswith(_PDF_MAGIC):
            raise Unreadable(f"{url} was to be a PDF but is not one")
        text, pages = _pdf_text(content, url)
    elif kind == "docx":
        text = _docx_text(content, url)
    elif kind == "doc":
        raise Unreadable(f"{url} is a legacy Office file (OLE .doc or .msg) that cannot be read")
    elif kind == "html":
        raise Unreadable(
            f"{url} answered with a web page, not the document (it may need a sign-in)"
        )
    else:
        text = page.content.decode("utf-8-sig", errors="replace")
    lines = [squash(line)[:160] for line in text.splitlines() if squash(line)]
    if not lines:
        raise Unreadable(f"{url} has no text to read (a scan without text?)")
    head = " ".join(lines[:12])
    what = kind_of(head)
    if what == "document":
        what = kind_of(title)
    dates = find_dates(head)
    return Read(
        url=url, what=what, pages=pages, lines=lines[:4], first_date=dates[0] if dates else None
    )


def _pdf_text(content: bytes, url: str) -> tuple[str, int]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    # pypdf logs a warning for each broken index entry it repairs; city PDFs have hundreds.
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    try:
        reader = PdfReader(io.BytesIO(content))
        count = len(reader.pages)
        text = "\n".join(
            (reader.pages[n].extract_text() or "") for n in range(min(count, PDF_PAGES))
        )
    except (PdfReadError, ValueError, KeyError, TypeError) as exc:
        raise Unreadable(f"{url} is a PDF that could not be read: {exc}") from exc
    return text, count


def _docx_text(content: bytes, url: str) -> str:
    """The paragraphs of a Word file, one to a line."""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            info = archive.getinfo("word/document.xml")
            if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                # Word writes no other kind, and zipfile unpacks the others whole in one step.
                raise Unreadable(f"{url} is a Word file packed in a way that is not read")
            if info.file_size > DOCX_BYTES:
                raise Unreadable(f"{url} is a Word file too large to read")
            # That size may be false, so what is unpacked is counted too.
            with archive.open(info) as part:
                body = part.read(DOCX_BYTES + 1)
    except FetchError:
        raise  # it is a RuntimeError too, which zipfile raises for an encrypted part
    except (zipfile.BadZipFile, zlib.error, KeyError, EOFError, RuntimeError) as exc:
        raise Unreadable(f"{url} is not a Word file that could be read: {exc}") from exc
    if len(body) > DOCX_BYTES:
        raise Unreadable(f"{url} is a Word file too large to read")
    return "\n".join(
        html.unescape("".join(_RUN_TEXT.findall(paragraph)))
        for paragraph in _PARAGRAPH.findall(body.decode("utf-8", errors="replace"))
    )


def document_links(links: list[Link]) -> list[Link]:
    seen: set[str] = set()
    found: list[Link] = []
    for link in links:
        if is_document(link.url) and link.url not in seen:
            seen.add(link.url)
            found.append(link)
    return found
