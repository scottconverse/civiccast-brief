"""Read public pages that turn away a plain program, in the installed Google Chrome.

Some city record sites answer a plain HTTP client with 403 but open for anyone in a browser
(Louisville's Laserfiche WebLink, checked on 2026-11-11). This opens the Google Chrome installed
on this computer, as it is (its window starts minimized, on the taskbar, so it does not
pop up over your work): no stealth patches, no changed browser name,
no answering of challenges. It opens pages and downloads files the way a person's browser does. If
a site still stops Chrome, the read fails and says so.

It needs Playwright (``pip install playwright``) and Google Chrome. Playwright drives the
installed Chrome (``channel="chrome"``); it does not download a browser of its own.
"""

from __future__ import annotations

import atexit
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Final, Protocol

from civiccast_brief.citybuild.fetch import FetchError, Page

#: The largest file read. Meeting packets run large (Louisville's reach 80 MB); only their first
#: pages are read.
MAX_BYTES: Final = 150_000_000
TIMEOUT_MS: Final = 60_000
#: The longest a page is given to finish its own requests after it loads, before it is read.
SETTLE_MS: Final = 8_000
#: Seconds between requests to a site, so the reader asks no faster than a person clicks.
PAUSE_S: Final = 1.0
#: How a site that turns this program away is reported.
BLOCKED: Final = "the site stopped Chrome with a challenge page"
_CHALLENGE: Final = ("just a moment", "attention required", "cf-chl")

#: A link that downloads ``url``, clicked the way a person clicks a document's link. Louisville's
#: site answers a page's script asking for the file with a challenge, and a click with the file.
_CLICK_JS: Final = """(url) => {
  const a = document.createElement('a');
  a.href = url; a.download = ''; a.rel = 'noopener';
  document.body.appendChild(a); a.click(); a.remove();
}"""
_POST_JS: Final = """async ([url, data, headers]) => {
  const r = await fetch(url, {method: 'POST', credentials: 'same-origin',
    headers: Object.assign({'Content-Type': 'application/json'}, headers),
    body: JSON.stringify(data)});
  return {status: r.status, type: r.headers.get('content-type') || '', text: await r.text()};
}"""


#: A line of YouTube's transcript panel: the 2026 markup, then the older one.
_PANEL_LINE: Final = "transcript-segment-view-model, ytd-transcript-segment-renderer"
_PANEL_JS: Final = """() => {
  const rows = [];
  for (const el of document.querySelectorAll('transcript-segment-view-model')) {
    const stamp = el.querySelector('[aria-hidden="true"]'), text = el.querySelector('[role="text"]');
    if (stamp && text) rows.push([stamp.innerText.trim(), text.innerText]);
  }
  for (const el of document.querySelectorAll('ytd-transcript-segment-renderer')) {
    const stamp = el.querySelector('.segment-timestamp'), text = el.querySelector('.segment-text');
    if (stamp && text) rows.push([stamp.innerText.trim(), text.innerText]);
  }
  const player = window.ytInitialPlayerResponse;
  const length = player && player.videoDetails ? Number(player.videoDetails.lengthSeconds) : null;
  return {rows, length: length || null};
}"""


#: What an open watch page's own player says: whether the video plays, which one it is, and how
#: many caption tracks it has.
_PLAYER_JS: Final = """() => {
  const player = window.ytInitialPlayerResponse || {};
  const list = ((player.captions || {}).playerCaptionsTracklistRenderer || {}).captionTracks;
  return {status: (player.playabilityStatus || {}).status || null,
    video: (player.videoDetails || {}).videoId || null, tracks: (list || []).length};
}"""


class NoTranscript(FetchError):
    """The watch page opened and plays, and YouTube shows no captions and no transcript on it."""


class Browser(Protocol):
    """What a reader asks of the browser. Tests give a fake one."""

    def open_and_catch(self, url: str, part: str) -> Any:
        """Open ``url`` and return the JSON of the first response whose address has ``part``."""
        ...

    def post_json(self, url: str, data: Any, headers: dict[str, str] | None = None) -> Any:
        """POST ``data`` as JSON from the open page and return the JSON answer."""
        ...

    def get(self, url: str) -> Page:
        """Download ``url`` from the open page, as a click on its link, and return the file."""
        ...


def open_page(url: str) -> Page:
    """``url`` opened in the shared Chrome, as the page's HTML after its scripts ran."""
    reader = shared()
    if not isinstance(reader, Chrome):
        raise FetchError(f"{url}: the browser given cannot open pages")
    return reader.page(url)


def challenged(status: int, text: str) -> bool:
    """A challenge page ("Just a moment...") in place of the page or file asked for."""
    lowered = text[:2000].casefold()
    return status in (403, 429, 503) and any(word in lowered for word in _CHALLENGE)


def _navigation_block(nav: Any, page: Any) -> str:
    """The challenge the page's own navigation hit, or "" when it opened normally."""
    try:
        status = int(getattr(nav, "status", 0) or 0)
        text = page.content()
    except Exception:  # noqa: BLE001 - a page that cannot be read names no block
        return ""
    if challenged(status, text):
        return f"{BLOCKED} (HTTP {status})"
    return ""


def kind_of_file(content: bytes) -> str:
    """The content type of a downloaded file, which a download does not report."""
    if content.startswith(b"%PDF"):
        return "application/pdf"
    if content.lstrip()[:1] == b"<":
        return "text/html"
    return "application/octet-stream"


def _minimize(page: Any, log: Any) -> None:
    """Minimize the page's window, so reads do not pop a window up over the user's work. It is
    still the same headed Chrome. If Chrome will not minimize, the window stays open."""
    try:
        cdp = page.context.new_cdp_session(page)
        window = cdp.send("Browser.getWindowForTarget")["windowId"]
        cdp.send(
            "Browser.setWindowBounds", {"windowId": window, "bounds": {"windowState": "minimized"}}
        )
    except Exception as exc:  # noqa: BLE001 - a window left open is not a failed read
        log(f"Chrome's window could not be minimized, so it stays open: {exc}")


class Chrome:
    """The installed Google Chrome, opened on first use and closed by :meth:`close`."""

    def __init__(self, log: Any = None) -> None:
        self._log = log or (lambda _line: None)
        self._playwright: Any = None
        self._browser: Any = None
        self._page: Any = None
        self._last = 0.0

    def _open(self) -> Any:
        if self._page is not None:
            return self._page
        try:
            from playwright.sync_api import Error, sync_playwright
        except ImportError as exc:
            raise FetchError(
                "this site opens only in a browser; install Playwright (pip install playwright) "
                "and Google Chrome"
            ) from exc
        self._playwright = sync_playwright().start()
        try:
            headless = os.environ.get("CIVICCAST_BROWSER_HEADLESS") == "1"
            self._browser = self._playwright.chromium.launch(channel="chrome", headless=headless)
        except Error as exc:
            self.close()
            raise FetchError(f"Google Chrome could not be opened: {exc}") from exc
        self._page = self._browser.new_page()
        self._page.set_default_timeout(TIMEOUT_MS)
        if not headless:
            _minimize(self._page, self._log)
        self._log("opened Google Chrome to read pages that open only in a browser")
        return self._page

    def _wait_turn(self) -> None:
        gap = PAUSE_S - (time.monotonic() - self._last)
        if gap > 0:
            time.sleep(gap)
        self._last = time.monotonic()

    def open_and_catch(self, url: str, part: str) -> Any:
        from playwright.sync_api import Error

        page = self._open()
        self._wait_turn()
        nav = None
        try:
            with page.expect_response(lambda r: part in r.url, timeout=TIMEOUT_MS) as caught:
                nav = page.goto(url, wait_until="domcontentloaded")
            response = caught.value
            text = response.text()
        except Error as exc:
            # A blocked or challenged navigation never asks for the list, so waiting for it
            # times out. Name the block (Louisville's Laserfiche folder answered Cloudflare's
            # "Attention Required" 403 on Dec 3 2026) instead of a misleading 60-second timeout.
            blocked = _navigation_block(nav, page)
            if blocked:
                raise FetchError(f"{url}: {blocked}") from exc
            raise FetchError(f"{url} did not open in Chrome: {exc}") from exc
        if challenged(response.status, text):
            raise FetchError(f"{url}: {BLOCKED}")
        if response.status != 200:
            raise FetchError(f"{url}: the page's list answered {response.status} in Chrome")
        try:
            return json.loads(text)
        except ValueError as exc:
            raise FetchError(f"{url}: the page's list is not JSON") from exc

    def post_json(self, url: str, data: Any, headers: dict[str, str] | None = None) -> Any:
        from playwright.sync_api import Error

        page = self._open()
        self._wait_turn()
        try:
            out = page.evaluate(_POST_JS, [url, data, headers or {}])
        except Error as exc:
            raise FetchError(f"{url} could not be asked from Chrome: {exc}") from exc
        if challenged(out["status"], out["text"]):
            raise FetchError(f"{url}: {BLOCKED}")
        if out["status"] != 200:
            raise FetchError(f"{url} answered {out['status']} in Chrome")
        try:
            return json.loads(out["text"])
        except ValueError as exc:
            raise FetchError(f"{url} did not answer JSON") from exc

    def get(self, url: str) -> Page:
        from playwright.sync_api import Error

        page = self._open()
        self._wait_turn()
        try:
            with page.expect_download(timeout=TIMEOUT_MS) as caught:
                page.evaluate(_CLICK_JS, url)
            download = caught.value
            failure = download.failure()
            if failure:
                raise FetchError(f"{url} did not download in Chrome: {failure}")
            path = Path(download.path())
            size = path.stat().st_size
            content = path.read_bytes() if size <= MAX_BYTES else b""
            download.delete()
        except Error as exc:
            raise FetchError(f"{url} could not be read in Chrome: {exc}") from exc
        if size > MAX_BYTES:
            raise FetchError(f"{url} is larger than {MAX_BYTES} bytes")
        kind = kind_of_file(content)
        if kind == "text/html" and challenged(403, content.decode("utf-8", errors="replace")):
            raise FetchError(f"{url}: {BLOCKED}")
        return Page(url=url, status=200, content=content, content_type=kind)

    def page(self, url: str) -> Page:
        """Open ``url`` as a person would and return the page's HTML once it has loaded."""
        from playwright.sync_api import Error

        page = self._open()
        self._wait_turn()
        try:
            response = page.goto(url, wait_until="load")
            status = response.status if response is not None else 0
            # A site that builds its menus with scripts can still be a bare shell at "load"
            # (lovgov.org gave a 1,853-character page with no links twice on 2026-11-12), so
            # wait, a little, for the page's own requests to settle before reading it.
            try:
                page.wait_for_load_state("networkidle", timeout=SETTLE_MS)
            except Error:
                pass  # a page that never goes quiet is read as it stands
            text = page.content()
        except Error as exc:
            raise FetchError(f"{url} did not open in Chrome: {exc}") from exc
        if challenged(status, text):
            raise FetchError(f"{url}: {BLOCKED}")
        if status != 200:
            raise FetchError(f"{url} answered {status} in Chrome")
        return Page(
            url=page.url, status=200, content=text.encode("utf-8"), content_type="text/html"
        )

    def transcript_panel(self, url: str) -> dict[str, Any]:
        """Open a YouTube watch page, press "Show transcript" and return the panel's lines."""
        from playwright.sync_api import Error

        page = self._open()
        self._wait_turn()
        try:
            page.goto(url, wait_until="load")
            expand = page.locator("#description-inline-expander #expand:visible").first
            try:
                expand.wait_for(state="visible", timeout=15_000)
                expand.click()
            except Error:
                pass  # a short description has no "more" to press; the button may still be there
            # The page holds a second, hidden copy of the button; the visible one is pressed.
            button = page.locator(
                "ytd-video-description-transcript-section-renderer button:visible"
            )
            try:
                button.first.wait_for(state="visible", timeout=15_000)
            except Error as exc:
                player = page.evaluate(_PLAYER_JS)
                plays = player["status"] == "OK" and url.endswith(f"v={player['video']}")
                kind = NoTranscript if plays and not player["tracks"] else FetchError
                raise kind(f"{url}: the page has no Show transcript button") from exc
            button.first.click()
            page.wait_for_selector(_PANEL_LINE, timeout=TIMEOUT_MS)
            return dict(page.evaluate(_PANEL_JS))
        except Error as exc:
            raise FetchError(f"{url}: the transcript panel did not open in Chrome: {exc}") from exc

    def close(self) -> None:
        # Closing must not hide the run's own result, so a failure to close is only logged.
        for thing, how in ((self._browser, "close"), (self._playwright, "stop")):
            if thing is None:
                continue
            try:
                getattr(thing, how)()
            except Exception as exc:  # noqa: BLE001
                self._log(f"Chrome did not {how} cleanly: {exc}")
        self._playwright = self._browser = self._page = None


#: Each thread's own Chrome. Playwright objects belong to the thread that made them, and the
#: desk runs each Find/Add in a threadpool thread; one process-wide Chrome made a second thread
#: fail with "Cannot switch to a different thread" (2026-11-25).
_shared = threading.local()
#: A browser given by :func:`use`, returned to every thread (tests give a fake one).
_used: Browser | None = None


def shared() -> Browser:
    """This thread's browser, opened when it first asks for a page. A browser given by
    :func:`use` is returned to every thread instead."""
    if _used is not None:
        return _used
    chrome = getattr(_shared, "browser", None)
    if chrome is None:
        chrome = Chrome()
        _shared.browser = chrome
        atexit.register(close_shared)
    return chrome


def use(browser: Browser | None) -> None:
    """Read with ``browser`` in every thread (tests give a fake one); ``None`` goes back to a
    Chrome of each thread's own."""
    global _used
    _used = browser


def close_shared() -> None:
    """Close this thread's Chrome. A browser given by :func:`use` is left as it is, and another
    thread's Chrome is never touched: it belongs to that thread."""
    chrome = getattr(_shared, "browser", None)
    if _used is None and isinstance(chrome, Chrome):
        chrome.close()
        _shared.browser = None
