"""The one way the city search asks the web: a named, size-limited GET (or, for a meeting
calendar that is only asked that way, a JSON POST).

Every request follows at most four
redirects and reads at most a few megabytes; a meeting document may be larger
(:data:`DOCUMENT_BYTES`). Requests to YouTube take their turn in the process
pace (:mod:`civiccast_brief.record.pacing`), and a 429 from YouTube holds every later YouTube
request instead of asking again.

Links and redirects come from other people's pages, so nothing is asked of an address that is not
on the public internet: this computer, its network, or a reserved range (:class:`_PublicOnly`).
"""

from __future__ import annotations

import ipaddress
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Final
from urllib.parse import urlsplit
from urllib.request import getproxies

import httpx

from civiccast_brief.record import pacing
from civiccast_brief.record.adapters.primegov import MAX_REDIRECTS, decode_html
from civiccast_brief.record.video.civicclerk.listing import (
    RETRY_STATUS as CIVICCLERK_RETRY_STATUS,
)
from civiccast_brief.record.video.civicclerk.listing import (
    RETRY_WAITS_S as CIVICCLERK_RETRY_WAITS_S,
)

TIMEOUT_S = 30.0
MAX_BYTES = 8_000_000
#: The largest meeting document read: packets with plans and photos run past 8 MB (Lafayette's
#: Zoning Board of Adjustment packet for 9 October 2024 is 15.7 MB). The same as the browser's.
DOCUMENT_BYTES = 150_000_000
_YOUTUBE_HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com")
#: The CivicClerk API hosts. Their document GETs are asked again after a brief server failure.
_CIVICCLERK_HOST_SUFFIX = ".api.civicclerk.com"


class FetchError(RuntimeError):
    """A page could not be read. The message says which and why."""


class Unreadable(FetchError):
    """The document came, but holds nothing this program can read (a scan without text, an old
    Office file). It is how the city posted it, not a failure."""


@dataclass(frozen=True)
class Page:
    url: str
    status: int
    content: bytes
    content_type: str

    @property
    def text(self) -> str:
        return decode_html(self.content, self.content_type)

    def json(self) -> Any:
        import json

        return json.loads(self.content.decode("utf-8-sig"))


#: IPv6 addresses that hold an IPv4 one: NAT64 (how an IPv6-only network reaches the IPv4
#: internet), and an old form nothing public uses.
_NAT64: Final = ipaddress.ip_network("64:ff9b::/96")
_IPV4_COMPATIBLE: Final = ipaddress.ip_network("::/96")


def _is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address):
        if ip in _IPV4_COMPATIBLE or ip.is_site_local:
            return False
        if ip in _NAT64:
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        else:
            ip = ip.ipv4_mapped or ip
    return ip.is_global and not ip.is_multicast


def _proxies() -> set[tuple[str, int]]:
    """The host and port of each web proxy this computer is set to use, as httpx reads them."""
    found = set()
    for scheme, value in getproxies().items():
        if scheme in ("http", "https", "all"):
            parts = urlsplit(value if "://" in value else f"http://{value}")
            port = parts.port or (443 if parts.scheme == "https" else 80)
            found.add((parts.hostname or "", port))
    return found


class _PublicOnly:
    """Refuses a new connection to an address that is not public, before anything is sent on it.

    This is httpcore's ``trace`` hook. It sees the address each connection really reached, for
    every redirect too, so a name that resolves to a private address is caught. A proxy the owner
    set may be on this computer or its network; it is let through and does its own lookups.
    """

    def __init__(self) -> None:
        self._target = ("", 0)

    def __call__(self, event: str, info: dict[str, Any]) -> None:
        if event == "connection.connect_tcp.started":
            self._target = (info["host"], info["port"])
        elif event == "connection.connect_tcp.complete":
            stream = info["return_value"]
            address = stream.get_extra_info("server_addr")[0]
            if not _is_public(address) and self._target not in _proxies():
                stream.close()
                raise FetchError(
                    f"{self._target[0]} is at {address}, which is not a public internet address"
                )


@dataclass
class Fetcher:
    """GETs over one :class:`httpx.Client`. ``log`` hears one line per request."""

    client: httpx.Client | None = None
    log: Callable[[str], None] = lambda _line: None
    max_bytes: int = MAX_BYTES
    asked: list[str] = field(default_factory=list)
    sleep: Callable[[float], None] = time.sleep
    #: Why the last :meth:`try_get` could not read its page ("... answered HTTP 403"); empty when
    #: it could. Kept so a caller can tell a site that turns a plain client away from a missing one.
    last_error: str = ""

    def __post_init__(self) -> None:
        if self.client is None:
            self.client = httpx.Client(
                timeout=TIMEOUT_S,
                follow_redirects=True,
                max_redirects=MAX_REDIRECTS,
            )

    def get(self, url: str, max_bytes: int | None = None) -> Page:
        """GET ``url``, reading at most ``max_bytes`` (default :attr:`max_bytes`). Any answer but
        200 is a :class:`FetchError`."""
        host = (urlsplit(url).hostname or "").lower()
        youtube = host in _YOUTUBE_HOSTS
        if youtube:
            try:
                pacing.pacer().wait(what="the city search")
            except pacing.PaceHeld as exc:
                raise FetchError(f"{url}: {exc}") from exc
        retry = host.endswith(_CIVICCLERK_HOST_SUFFIX)
        return self._send("GET", url, youtube=youtube, limit=max_bytes, retry=retry)

    def post_json(self, url: str, data: Any) -> Page:
        """POST ``data`` as JSON to ``url``, for a meeting calendar that is asked that way."""
        return self._send("POST", url, data=data)

    def _send(
        self,
        method: str,
        url: str,
        *,
        youtube: bool = False,
        data: Any = None,
        limit: int | None = None,
        retry: bool = False,
    ) -> Page:
        limit = self.max_bytes if limit is None else limit
        attempts = len(CIVICCLERK_RETRY_WAITS_S) + 1 if retry else 1
        for attempt in range(1, attempts + 1):
            self.asked.append(url)
            self.log(f"{method} {url}")
            assert self.client is not None
            extra: dict[str, Any] = {"extensions": {"trace": _PublicOnly()}}
            if data is not None:
                extra["json"] = data
            try:
                with self.client.stream(method, url, **extra) as response:
                    if youtube and response.status_code == pacing.RATE_LIMIT_STATUS:
                        pacing.pacer().rate_limited(what="the city search", marker="HTTP 429")
                        raise FetchError(f"{url}: YouTube answered 429; YouTube requests now wait")
                    if response.status_code != 200:
                        if (
                            retry
                            and response.status_code in CIVICCLERK_RETRY_STATUS
                            and attempt < attempts
                        ):
                            self.sleep(CIVICCLERK_RETRY_WAITS_S[attempt - 1])
                            continue
                        raise FetchError(f"{url} answered HTTP {response.status_code}")
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in response.iter_bytes():
                        total += len(chunk)
                        if total > limit:
                            raise FetchError(f"{url} is larger than {limit} bytes")
                        chunks.append(chunk)
                    return Page(
                        url=str(response.url),
                        status=response.status_code,
                        content=b"".join(chunks),
                        content_type=response.headers.get("content-type", ""),
                    )
            except (httpx.ConnectTimeout, httpx.ReadTimeout) as exc:
                if retry and attempt < attempts:
                    self.sleep(CIVICCLERK_RETRY_WAITS_S[attempt - 1])
                    continue
                raise FetchError(f"{url} could not be reached: {exc}") from exc
            except httpx.HTTPError as exc:
                raise FetchError(f"{url} could not be reached: {exc}") from exc
        raise AssertionError("unreachable: the loop returns or raises on its last attempt")

    def try_get(self, url: str) -> Page | None:
        """GET ``url``, or None when it cannot be read. Why not is kept in :attr:`last_error`."""
        try:
            page = self.get(url)
        except FetchError as exc:
            self.last_error = str(exc)
            self.log(f"  no: {exc}")
            return None
        self.last_error = ""
        return page
