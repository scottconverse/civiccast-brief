"""What a press asked of the site, kept in desk.db until a deploy has done it."""

from __future__ import annotations

import sqlite3

import pytest

from civiccast_brief.review.store import ALWAYS, IF_PUBLIC, ReviewStore, published_by_person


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
    store.kill(item.id, site=IF_PUBLIC)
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
    store.publish(item.id, site=ALWAYS)
    [older] = store.open_site_changes()
    assert older.wanted == "on"
    store.kill(item.id, site=IF_PUBLIC)
    store.settle_site_change(older, "done")
    [change] = store.open_site_changes()
    assert (change.wanted, change.state) == ("off", "waiting")


def _published(store):
    return _item(store)


def _waiting(store):
    return store.add_item(meeting_id="m3", title="T", meeting_date="2026-12-01")


def _set_aside(store):
    item = _waiting(store)
    store.hold(item.id)
    return item


@pytest.mark.parametrize(
    ("make", "press"),
    [
        (_published, lambda store, item: store.kill(item.id, site=IF_PUBLIC)),
        (_published, lambda store, item: store.hold(item.id, site=IF_PUBLIC)),
        (_published, lambda store, item: store.publish(item.id, site=ALWAYS)),
        (_waiting, lambda store, item: store.publish(item.id, site=IF_PUBLIC)),
        (_set_aside, lambda store, item: store.publish(item.id, site=IF_PUBLIC)),
        (
            _published,
            lambda store, item: store.update_content(
                item.id, script="[S1] New.", republish=True, site=IF_PUBLIC
            ),
        ),
    ],
)
def test_a_crash_never_keeps_the_press_without_its_site_record(store, make, press):
    """Both are one transaction: a takedown whose record is lost would never be done."""
    item = make(store)
    before = store.get_item(item.id)
    store._conn.execute(
        "CREATE TRIGGER crash BEFORE INSERT ON site_changes BEGIN SELECT RAISE(ABORT, 'x'); END"
    )
    with pytest.raises(sqlite3.Error):
        press(store, item)
    assert store.get_item(item.id) == before
    store._conn.execute("DROP TRIGGER crash")
    press(store, item)
    assert len(store.open_site_changes()) == 1


def test_a_press_on_an_item_readers_never_saw_records_nothing(store):
    item = store.add_item(meeting_id="m2", title="T", meeting_date="2026-12-01")
    store.kill(item.id, site=IF_PUBLIC)
    assert store.site_changes() == {}


@pytest.mark.parametrize(
    ("by", "person"),
    [
        ("editor", True),
        ("editor (edited)", True),
        ("coordinator", False),
        ("verified Lyons episode correction", False),
        ("verified city cache recovery", False),
        ("checked Superior recovery", False),
        ("auto-publish (checks passed)", False),
        ("producer screen (approved before the desk)", False),
        (None, False),
    ],
)
def test_only_the_desk_s_own_press_is_a_person(by, person):
    assert published_by_person(by) is person
