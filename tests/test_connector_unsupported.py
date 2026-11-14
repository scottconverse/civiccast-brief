"""An unavailable SDK operation is evidence-only, not an automatic retry job."""

import json
from dataclasses import replace

from civic_data_connectors import OperationResult
from test_connectors import FIRST, LAST, setup

from civiccast_brief.review.store import ReviewStore
from civiccast_brief.weekly.run import Settings, State, run_week


def test_unsupported_attachment_stays_unapproved_without_retry_or_recap(
    tmp_path, monkeypatch, request
):
    client, config, network = setup(tmp_path)
    request.addfinalizer(client.close)
    monkeypatch.setattr(
        client.engine,
        "fetch_attachment",
        lambda *a, **k: OperationResult.unsupported(
            "recording_bytes", reason="Only a player link is supplied."
        ),
    )
    meetings, _ = client.found(config, FIRST, LAST)
    meetings = [replace(meetings[0], video="iSA3M9yvlH0")]
    settings = Settings(tmp_path, tmp_path / "work", tmp_path / "review.db")
    result = run_week(settings, meetings, LAST)
    assert result.failed == 0
    state = State(settings.work / "weekly-state.json").meeting(meetings[0].key)
    assert state["evidence_only"] is True
    assert state["unsupported_attachments"][0]["result"]["status"] == "unsupported"
    assert not state["attachment_failures"]
    assert "recap" not in state["done"]
    assert not list(settings.work.rglob("transcript.json"))
    assert len(network.calls) == 1  # Discovery only; no attempt to download a player page.
    assert run_week(settings, meetings, LAST).failed == 0
    with ReviewStore(settings.db) as store:
        items = store.list_items()
        assert len(items) == 1 and items[0].status == "review" and not items[0].checks_passed
        assert "Only a player link is supplied." in json.dumps(items[0].article)


def test_unsupported_optional_attachment_preserves_usable_supplied_captions(
    tmp_path, monkeypatch, request
):
    client, config, _ = setup(tmp_path, captions=True)
    request.addfinalizer(client.close)
    original = client.engine.fetch_attachment

    def fetch(*args, **kwargs):
        if kwargs["index"] == 0:
            return OperationResult.unsupported(
                "attachment", reason="This attachment path is not implemented."
            )
        return original(*args, **kwargs)

    monkeypatch.setattr(client.engine, "fetch_attachment", fetch)
    meetings, _ = client.found(config, FIRST, LAST)
    evidence = meetings[0].connector_prepare(tmp_path / "captions")
    assert evidence["status"] == "partial" and not evidence["failures"]
    assert evidence["supplied_capture"] and len(evidence["unsupported_attachments"]) == 1
    with open(evidence["supplied_capture"], encoding="utf-8") as stream:
        assert json.load(stream)["source"]["caption_kind"] == "provider_supplied_captions"
