"""What a press asked of the site, kept in desk.db until a deploy has done it."""

from __future__ import annotations

import pytest

from civiccast_brief.review.store import ReviewStore


@pytest.fixture
def store(tmp_path):
    with ReviewStore(tmp_path / "desk.db") as store:
        yield store


def _item(store, meeting_id="m1"):
    return store.add_item(
        meeting_id=meeting_id,
        title="City Council",
        meeting_date="2026-12-01",
        checks_passed=True,
        auto_publish=True,
    )


def test_a_press_is_open_until_it_is_settled(store, tmp_path):
    item = _item(store)
    assert store.site_change(item.id) is None
    store.kill(item.id)
    store.want_on_site(item.id)
    [change] = store.open_site_changes()
    assert (change.item_id, change.wanted, change.state) == (item.id, "off", "waiting")
    with ReviewStore(tmp_path / "desk.db") as again:  # it survives a desk restart
        assert again.open_site_changes() == [change]

    store.settle_site_change(change, "failed", "wrangler is signed out")
    [failed] = store.open_site_changes()  # a failed change is still to be done
    assert (failed.state, failed.reason) == ("failed", "wrangler is signed out")
    store.settle_site_change(failed, "done")
    assert store.open_site_changes() == []
    assert store.site_change(item.id).state == "done"


def test_an_older_run_cannot_settle_a_newer_press(store):
    item = _item(store)
    store.want_on_site(item.id)
    [older] = store.open_site_changes()
    assert older.wanted == "on"
    store.kill(item.id)
    store.want_on_site(item.id)
    store.settle_site_change(older, "done")
    [change] = store.open_site_changes()
    assert (change.wanted, change.state) == ("off", "waiting")
