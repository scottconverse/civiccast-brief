"""The export gate, staging with auto-publish, and redraft."""

from __future__ import annotations

import json
import sqlite3

import pytest

from civiccast_brief.review import desk
from civiccast_brief.review.export import export_published
from civiccast_brief.review.store import ReviewError, ReviewStore


def stage(db, meeting_id="m1", body="Planning Commission", checks=False, **kw):
    fields = (
        {"speakers": {"voice 01": "unknown"}, "recap": "R", "script": "S"}
        if "article" not in kw
        else {}
    )
    return desk.stage_item(
        db,
        kind="article" if "article" in kw else "episode",
        meeting_id=meeting_id,
        title="T",
        meeting_date="2026-11-04",
        body=body,
        checks_passed=checks,
        **fields,
        **kw,
    )


def test_export_writes_only_published_items_and_removes_ones_pulled_back(tmp_path, article):
    db, out = tmp_path / "d.db", tmp_path / "out"
    a = stage(db, "m1")
    b = stage(db, "m2", article=article)
    stage(db, "m3")
    with ReviewStore(db) as store:
        store.publish(a.id)
        store.publish(b.id)
    first = export_published(db, out)
    assert sorted(p.name for p in first.exported) == ["0001-m1", "0002-m2"]
    assert (out / "0001-m1" / "script.txt").read_text(encoding="utf-8") == "S"
    assert (
        json.loads((out / "0002-m2" / "article.json").read_text(encoding="utf-8"))["headline"]
        == article["headline"]
    )
    meta = json.loads((out / "0002-m2" / "item.json").read_text(encoding="utf-8"))
    assert meta["kind"] == "article" and meta["body"] == "Planning Commission"
    assert {s.meeting_id: s.reason for s in first.skipped} == {
        "m3": "status is review; only published items are exported"
    }

    with ReviewStore(db) as store:
        store.hold(a.id)
    second = export_published(db, out)
    assert [p.name for p in second.exported] == ["0002-m2"]
    assert not (out / "0001-m1").exists()


def test_export_refuses_text_changed_behind_the_desk(tmp_path):
    db = tmp_path / "d.db"
    item = stage(db)
    with ReviewStore(db) as store:
        store.publish(item.id)
    conn = sqlite3.connect(db)
    conn.execute("UPDATE items SET script = 'tampered' WHERE id = ?", (item.id,))
    conn.commit()
    conn.close()
    result = export_published(db, tmp_path / "out")
    assert result.exported == ()
    assert "content changed after publishing" in result.skipped[0].reason


def test_export_cli_distinguishes_intentional_holds_from_broken_published_items(tmp_path, capsys):
    from civiccast_brief.review.cli import main
    from civiccast_brief.review.export import EXPORT_INTEGRITY_EXIT

    db = tmp_path / "d.db"
    broken = stage(db, "broken", checks=True)
    stage(db, "valid", checks=True)
    stage(db, "editor-review", checks=True, auto_publish=False)
    out = tmp_path / "out"
    args = ["export", "--db", str(db), "--out", str(out)]
    assert main(args) == 0
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE items SET script = 'tampered' WHERE id = ?", (broken.id,))
    assert main(args) == EXPORT_INTEGRITY_EXIT
    assert "published item failed verification" in capsys.readouterr().out
    assert sorted(path.name for path in out.iterdir()) == ["0002-valid", "manifest.json"]


def test_export_never_creates_a_database(tmp_path):
    with pytest.raises(ReviewError, match="database not found"):
        export_published(tmp_path / "missing.db", tmp_path / "out")
    assert not (tmp_path / "missing.db").exists()


def test_every_item_that_passed_its_checks_is_published_for_every_body(tmp_path):
    """No per-body switch: a single body, one never seen before, and a roundup's joined body
    name all publish at once. Only failed checks hold an item."""
    db = tmp_path / "d.db"
    assert stage(db, "a", checks=True).status == "published"
    assert stage(db, "c", body="City Council", checks=True).status == "published"
    roundup = stage(db, "d", body="City Council and Historic Preservation Commission", checks=True)
    assert roundup.status == "published"
    assert roundup.published_by == "auto-publish (checks passed)"
    held = stage(db, "b", checks=False)
    assert held.status == "review" and held.published_hash is None


def test_auto_publish_false_keeps_a_passing_item_in_review_and_the_default_publishes(tmp_path):
    """The desk's Test one meeting passes auto_publish=False; the default is unchanged."""
    db = tmp_path / "d.db"
    assert stage(db, "default", checks=True).status == "published"
    held = stage(db, "manual", checks=True, auto_publish=False)
    assert held.status == "review" and held.published_hash is None
    assert held.checks_passed is True


def test_redraft_sends_the_note_to_the_writer_and_returns_to_review(tmp_path, article):
    db = tmp_path / "d.db"
    item = stage(db)
    seen = []

    def writer(current, note):
        seen.append((current.id, note))
        return {
            "recap": "R, shorter.",
            "script": "S, shorter.",
            "checks_passed": True,
        }

    with ReviewStore(db) as store:
        store.publish(item.id)
        with pytest.raises(ReviewError, match="write a note"):
            desk.redraft(store, item.id, "  ", writer)
        desk.redraft(store, item.id, "Make it shorter.", writer)
        after = store.get_item(item.id)
        assert seen == [(item.id, "Make it shorter.")]
        # The recap is the run's checked facts and stays; the script is the editor's to change.
        assert (after.recap, after.script, after.status, after.checks_passed) == (
            "R",
            "S, shorter.",
            "review",
            True,
        )
        assert after.note == "Make it shorter."
        assert store.history(item.id)[0].action == "redrafted"
        with pytest.raises(ReviewError, match="same text"):
            desk.redraft(store, item.id, "Again.", lambda i, n: {"recap": "R, shorter."})
        with pytest.raises(ReviewError, match="fields an episode has not"):
            desk.redraft(store, item.id, "Again.", lambda i, n: {"article": article})


def test_an_episode_redraft_keeps_the_recap_so_assemble_can_still_build_it(tmp_path):
    db = tmp_path / "d.db"
    item = stage(db)

    def writer(item, note):
        return {
            "recap": "a recap that differs from the run's recap.json",
            "script": "S, redrafted.",
        }

    with ReviewStore(db) as store:
        desk.redraft(store, item.id, "Tighten it.", writer)
        after = store.get_item(item.id)
    assert after.recap == "R"
    assert after.script == "S, redrafted."
