"""The names the desk, the station and the status page answer to: one setting for all three."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from civiccast_brief.hosts import host_allowed
from civiccast_brief.review.hub import make_hub_app
from civiccast_brief.review.store import ReviewStore
from civiccast_brief.review.web import make_desk_app
from civiccast_brief.station.app import make_station_app
from civiccast_brief.status.app import create_app

SETTING = "CIVICCAST_DESK_HOSTS"


class Collector:
    def refresh(self) -> None: ...

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def snapshot(self) -> dict[str, bool]:
        return {"ready": True}


@pytest.fixture(params=["desk", "hub", "station", "status"])
def door(request, tmp_path, monkeypatch):
    """One app and a page of it that needs no sign-in."""
    monkeypatch.delenv(SETTING, raising=False)
    if request.param == "status":
        config = SimpleNamespace(machine_name="test")
        yield create_app(config, start_collector=False, collector=Collector()), "/api/status"
        return
    if request.param == "hub":
        yield make_hub_app(tmp_path / "hub.db", tmp_path / "cities"), "/sign-in"
        return
    with ReviewStore(tmp_path / "desk.db") as store:
        if request.param == "desk":
            yield make_desk_app(store), "/sign-in"
        else:
            yield make_station_app(store, SimpleNamespace()), "/desk/sign-in"


def ask(door, host: str) -> int:
    app, path = door
    return (
        TestClient(app, base_url="https://127.0.0.1").get(path, headers={"Host": host}).status_code
    )


@pytest.mark.parametrize("host", ["127.0.0.1:8765", "localhost:8765", "LOCALHOST", "[::1]:8770"])
def test_this_computer_needs_no_setting(door, host):
    assert ask(door, host) == 200


@pytest.mark.parametrize("host", ["evil.example", "127.0.0.1.evil.example:8765", ""])
def test_any_other_name_is_refused(door, host):
    assert ask(door, host) == 400


def test_the_setting_adds_names_and_keeps_this_computer(door, monkeypatch):
    monkeypatch.setenv(SETTING, "Desk.Example.org, other.example.org,")
    assert ask(door, "desk.example.org") == 200
    assert ask(door, "other.example.org:443") == 200
    assert ask(door, "127.0.0.1:8765") == 200
    assert ask(door, "evil.example") == 400
    assert ask(door, "") == 400


@pytest.mark.parametrize(
    "written",
    [
        "desk.example.org:8443",
        "https://desk.example.org",
        "https://Desk.Example.org:8443/desk/",
        "x.example.org , http://desk.example.org/",
    ],
)
def test_the_setting_may_be_written_as_an_address(monkeypatch, written):
    monkeypatch.setenv(SETTING, written)
    assert host_allowed("desk.example.org")
    assert host_allowed("desk.example.org:443")
    assert not host_allowed("evil.example")
    assert not host_allowed("https")
    assert not host_allowed("https://desk.example.org")


def test_a_status_page_put_on_the_network_answers_to_any_name():
    config = SimpleNamespace(machine_name="test")
    app = create_app(config, start_collector=False, collector=Collector(), host="0.0.0.0")
    assert ask((app, "/api/status"), "blackwell:8770") == 200
