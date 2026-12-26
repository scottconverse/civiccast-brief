"""The fetcher talks only to public internet addresses, whatever a link or a redirect says.

No test reaches the network: names resolve through a fake backend, or to a server on 127.0.0.1.
"""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import httpcore
import httpx
import pytest

from civiccast_brief.citybuild.fetch import Fetcher, FetchError

PAGE = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"


def moved(to: str) -> bytes:
    return f"HTTP/1.1 302 Found\r\nLocation: {to}\r\nContent-Length: 0\r\n\r\n".encode()


class Stream(httpcore.MockStream):
    def __init__(self, address: str, answer: bytes, sent: list[str]) -> None:
        super().__init__([answer])
        self.address, self.sent = address, sent

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self.sent.append(self.address)

    def get_extra_info(self, info: str) -> Any:
        return (self.address, 80) if info == "server_addr" else None


class Net(httpcore.NetworkBackend):
    """Each name's real address and its answer; ``sent`` holds the addresses sent a request."""

    def __init__(self, names: dict[str, tuple[str, bytes]]) -> None:
        self.names = names
        self.sent: list[str] = []

    def connect_tcp(self, host: str, port: int, *_: Any, **__: Any) -> Stream:
        return Stream(*self.names[host], self.sent)

    def fetcher(self) -> Fetcher:
        transport = httpx.HTTPTransport()
        transport._pool = httpcore.ConnectionPool(network_backend=self)
        return Fetcher(client=httpx.Client(transport=transport, follow_redirects=True))


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.5",
        "172.16.3.4",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",
        "240.0.0.1",
        "224.0.0.1",
        "::1",
        "fe80::1%4",
        "fd00::1",
        "::ffff:127.0.0.1",
        "::127.0.0.1",
        "::8.8.8.8",
        "fec0::1",
        "64:ff9b::7f00:1",
        "64:ff9b::a9fe:a9fe",
        "64:ff9b::e000:1",
    ],
)
def test_a_public_name_at_an_address_that_is_not_public_is_refused(address):
    net = Net({"www.example.gov": (address, PAGE)})
    with pytest.raises(FetchError, match="not a public internet address"):
        net.fetcher().get("http://www.example.gov/agenda.pdf")
    assert net.sent == []


def test_a_redirect_to_a_private_address_is_refused_before_it_is_asked():
    net = Net(
        {
            "www.example.gov": ("93.184.215.14", moved("http://inside.example.gov/")),
            "inside.example.gov": ("192.168.1.1", PAGE),
        }
    )
    with pytest.raises(FetchError, match="inside.example.gov"):
        net.fetcher().get("http://www.example.gov/")
    assert net.sent and set(net.sent) == {"93.184.215.14"}


@pytest.mark.parametrize("address", ["93.184.215.14", "2606:4700::6810:84e5", "64:ff9b::808:808"])
def test_a_public_address_is_read_also_after_a_redirect(address):
    net = Net(
        {
            "example.gov": (address, moved("http://www.example.gov/")),
            "www.example.gov": (address, PAGE),
        }
    )
    assert net.fetcher().get("http://example.gov/").content == b"ok"


@pytest.fixture
def local_server():
    """A web server on this computer and the request lines it was sent."""
    asked: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            asked.append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *_: Any) -> None: ...

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_port, asked
    server.shutdown()
    server.server_close()


def test_a_real_connection_to_this_computer_is_refused(local_server, monkeypatch):
    port, asked = local_server
    monkeypatch.setenv("NO_PROXY", "*")
    fetcher = Fetcher()
    assert fetcher.try_get(f"http://127.0.0.1:{port}/") is None
    assert "not a public internet address" in fetcher.last_error
    assert fetcher.try_get(f"http://localhost:{port}/") is None
    assert asked == []


def test_a_proxy_set_on_this_computer_still_works(local_server, monkeypatch):
    port, asked = local_server
    monkeypatch.setenv("HTTP_PROXY", f"http://127.0.0.1:{port}")
    monkeypatch.delenv("NO_PROXY", raising=False)
    assert Fetcher().get("http://www.example.gov/").content == b"ok"
    assert asked == ["http://www.example.gov/"]
