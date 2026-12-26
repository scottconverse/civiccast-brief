"""A meeting document may be larger than a page: packets with plans and photos run past 8 MB."""

from __future__ import annotations

import io
import tracemalloc
import zipfile
from datetime import date

import pytest

from civiccast_brief.citybuild import documents, fetch
from civiccast_brief.citybuild.documents import read_document
from civiccast_brief.citybuild.fetch import FetchError

from .conftest import text_pdf

PACKET = "https://www.lafayetteco.gov/ArchiveCenter/ViewFile/Item/7281"


def big_pdf() -> bytes:
    """A real PDF with a large picture-like stream added after it, past the page limit."""
    pdf = text_pdf("Zoning Board of Adjustment", "Agenda", "October 9, 2024")
    padding = b"%" + b"x" * (fetch.MAX_BYTES + 1_000_000) + b"\n"
    head, tail = pdf.rsplit(b"startxref", 1)
    # The padding goes before the cross-reference offset's keyword, after every object, so the
    # file still opens: the offsets it lists are unchanged.
    return head + padding + b"startxref" + tail


def test_a_document_past_the_page_limit_is_read(web):
    web.add(PACKET, big_pdf(), "application/pdf")
    read = read_document(PACKET, web.fetcher(), "agenda")
    assert read.first_date == date(2024, 10, 9)
    assert read.lines[:2] == ["Zoning Board of Adjustment", "Agenda"]


def test_a_page_past_the_page_limit_is_still_refused(web):
    web.add(PACKET, b"<html>" + b"x" * (fetch.MAX_BYTES + 1) + b"</html>")
    with pytest.raises(FetchError, match=f"larger than {fetch.MAX_BYTES} bytes"):
        web.fetcher().get(PACKET)


def test_a_document_past_the_document_limit_is_refused(web, monkeypatch):
    monkeypatch.setattr(fetch, "DOCUMENT_BYTES", 1000)
    monkeypatch.setattr("civiccast_brief.citybuild.documents.DOCUMENT_BYTES", 1000)
    web.add(PACKET, big_pdf(), "application/pdf")
    with pytest.raises(FetchError, match="larger than 1000 bytes"):
        read_document(PACKET, web.fetcher(), "agenda")


def word_file(body: bytes, says: int | None = None, method: int = zipfile.ZIP_DEFLATED) -> bytes:
    """A Word file holding ``body``; ``says`` is a false unpacked size for its directory."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", method) as archive:
        archive.writestr("word/document.xml", body)
    content = out.getvalue()
    if says is None:
        return content
    entry = content.rindex(b"PK\x01\x02") + 24  # the unpacked size in the central directory
    return content[:entry] + says.to_bytes(4, "little") + content[entry + 4 :]


def test_a_word_file_that_lies_about_its_size_is_not_unpacked(monkeypatch):
    monkeypatch.setattr(documents, "DOCX_BYTES", 1_000_000)
    bomb = word_file(b" " * 60_000_000, says=100)
    tracemalloc.start()
    try:
        with pytest.raises(FetchError, match="Word file"):
            documents._docx_text(bomb, "https://example.test/a.docx")
        assert tracemalloc.get_traced_memory()[1] < 5_000_000
    finally:
        tracemalloc.stop()


@pytest.mark.parametrize("method", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
@pytest.mark.parametrize("says", [None, 100])
def test_a_word_file_packed_another_way_is_not_unpacked(method, says):
    """Word writes only stored and deflated parts; the others unpack whole, whatever is asked."""
    bomb = word_file(b" " * 60_000_000, says=says, method=method)
    tracemalloc.start()
    try:
        with pytest.raises(FetchError, match="Word file"):
            documents._docx_text(bomb, "a.docx")
        assert tracemalloc.get_traced_memory()[1] < 5_000_000
    finally:
        tracemalloc.stop()


def test_a_word_file_that_says_it_is_too_large_is_not_opened(monkeypatch):
    monkeypatch.setattr(documents, "DOCX_BYTES", 1000)
    large = word_file(b" " * 1001)
    monkeypatch.setattr(zipfile.ZipFile, "open", lambda *a, **k: pytest.fail("it was opened"))
    with pytest.raises(FetchError, match="too large to read"):
        documents._docx_text(large, "a.docx")


def test_a_stored_word_file_is_read():
    body = b"<w:p><w:r><w:t>Call to Order</w:t></w:r></w:p>"
    assert documents._docx_text(word_file(body, method=zipfile.ZIP_STORED), "a") == "Call to Order"


def broken_word_file() -> bytes:
    """A Word file whose packed text is not valid deflate."""
    content = bytearray(word_file(b"some text " * 100))
    start = 30 + len("word/document.xml")
    content[start : start + 4] = b"\xff\xff\xff\xff"
    return bytes(content)


def locked_word_file() -> bytes:
    """A Word file whose part is marked as encrypted, in both of its headers."""
    content = bytearray(word_file(b"some text"))
    content[6] |= 1
    content[content.rindex(b"PK\x01\x02") + 8] |= 1
    return bytes(content)


def cut_word_file() -> bytes:
    """A Word file whose packed text runs past the end of the file."""
    content = bytearray(word_file(b"some text", method=zipfile.ZIP_STORED))
    entry = content.rindex(b"PK\x01\x02")
    content[entry + 20 : entry + 28] = (100_000).to_bytes(4, "little") * 2
    return bytes(content)


@pytest.mark.parametrize("make", [broken_word_file, locked_word_file, cut_word_file])
def test_a_word_file_that_cannot_be_unpacked_is_a_fetch_error(make):
    with pytest.raises(FetchError, match="not a Word file that could be read"):
        documents._docx_text(make(), "a.docx")


def test_a_word_file_is_read_up_to_the_limit_and_not_past_it(monkeypatch):
    body = b"<w:p><w:r><w:t>Call to Order</w:t></w:r></w:p>"
    monkeypatch.setattr(documents, "DOCX_BYTES", len(body))
    assert documents._docx_text(word_file(body), "a.docx") == "Call to Order"
    with pytest.raises(FetchError, match="too large to read"):
        documents._docx_text(word_file(body + b" "), "a.docx")


def test_read_document_recognizes_octet_stream_markup_and_legacy_office(web):
    html = "https://example.test/AgendaCenter/ViewFile/Agenda/_page"
    web.add(html, "<!DOCTYPE html><html><body>Sign in</body></html>", "application/octet-stream")
    with pytest.raises(FetchError, match="web page, not the document"):
        read_document(html, web.fetcher())

    ole = "https://example.test/AgendaCenter/ViewFile/Agenda/_doc"
    web.add(ole, b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1Legacy Word", "application/octet-stream")
    with pytest.raises(FetchError, match="legacy Office file"):
        read_document(ole, web.fetcher())
