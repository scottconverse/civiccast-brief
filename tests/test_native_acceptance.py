"""The native acceptance capture uses real SMTP and restores process configuration."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import platform
import smtplib
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from pathlib import Path

import pytest


@pytest.fixture
def acceptance():
    path = Path(__file__).resolve().parents[1] / "ops/native/acceptance.py"
    spec = importlib.util.spec_from_file_location("native_acceptance_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_native_smtp_captures_actual_multipart_bytes_and_restores_environment(
    acceptance, monkeypatch
):
    monkeypatch.setenv("NEWSLETTER_TEST_TO", "previous@example.invalid")
    monkeypatch.delenv("NEWSLETTER_SMTP_PORT", raising=False)
    with acceptance.local_mail() as received:
        message = EmailMessage()
        message["From"] = os.environ["NEWSLETTER_FROM"]
        message["To"] = os.environ["NEWSLETTER_TEST_TO"]
        message["Subject"] = "Controlled capture"
        message.set_content("First line\n.A dot-prefixed real line\n")
        message.add_alternative("<p>Actual HTML</p>", subtype="html")
        with smtplib.SMTP("127.0.0.1", int(os.environ["NEWSLETTER_SMTP_PORT"]), timeout=5) as smtp:
            smtp.send_message(message)
        assert len(received) == 1
        parsed = BytesParser(policy=policy.default).parsebytes(received[0])
        assert parsed["To"] == "operator@example.invalid"
        assert parsed["Subject"] == "Controlled capture"
        assert (
            ".A dot-prefixed real line" in parsed.get_body(preferencelist=("plain",)).get_content()
        )
        assert "Actual HTML" in parsed.get_body(preferencelist=("html",)).get_content()
    assert os.environ["NEWSLETTER_TEST_TO"] == "previous@example.invalid"
    assert "NEWSLETTER_SMTP_PORT" not in os.environ


def test_native_capture_restores_environment_on_failure(acceptance, monkeypatch):
    monkeypatch.setenv("NEWSLETTER_SMTP_HOST", "previous-host")
    with pytest.raises(ValueError, match="expected"), acceptance.local_mail():
        raise ValueError("expected")
    assert os.environ["NEWSLETTER_SMTP_HOST"] == "previous-host"


def test_native_writer_prerequisites_report_missing_without_claiming_generation(acceptance):
    def refuse():
        raise OSError("private diagnostic not for artifacts")

    result = acceptance.writer_prerequisites(which=lambda name: None, get_tags=refuse)
    assert result["claude_cli_present"] is False
    assert result["ollama_cli_present"] is False
    assert result["ollama_loopback_reachable"] is False
    assert len(result["missing_prerequisites"]) == 2
    assert result["loopback_error_type"] == "OSError"
    assert "private diagnostic" not in str(result)
    assert result["full_native_pipeline_verified"] is False


def test_native_writer_metadata_presence_is_not_generation_acceptance(acceptance):
    from civiccast_brief.script.llm import DEFAULT_MODEL

    result = acceptance.writer_prerequisites(
        which=lambda name: "/usr/bin/" + name,
        get_tags=lambda: {"models": [{"name": DEFAULT_MODEL}]},
    )
    assert result["required_writer_model_present"] is True
    assert result["missing_prerequisites"] == []
    assert result["full_native_pipeline_verified"] is False
    assert result["fresh_llm_generation"].startswith("Not performed")


@pytest.fixture
def full_meeting_acceptance():
    path = Path(__file__).resolve().parents[1] / "ops/native/full-meeting-acceptance.py"
    spec = importlib.util.spec_from_file_location("native_full_meeting_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_normal_meeting_evidence_paths_preserve_exact_official_bytes(
    full_meeting_acceptance, tmp_path
):
    documents = tmp_path / "official-documents.json"
    roster = tmp_path / "official-roster.json"
    documents.write_bytes(b'{"documents":[{"pages":[{"page":1,"text":"Official record"}]}]}\n')
    roster.write_bytes(b'{"members":[{"name":"Printed official name"}]}\n')
    work = tmp_path / "meeting"
    receipt = full_meeting_acceptance.meeting_evidence_paths(work, roster, documents)
    assert (work / "documents.json").read_bytes() == documents.read_bytes()
    assert (work / "roster.json").read_bytes() == roster.read_bytes()
    assert receipt["documents.json"]["source"] == str(documents)
    assert len(receipt["documents.json"]["sha256"]) == 64


def test_one_extra_script_repair_requires_new_named_failure(full_meeting_acceptance):
    initial = "line 3 ERROR uncited: states a fact but cites no claim id\n"
    changed = "line 36 [CHAPTER: Item count] ERROR name: name 'Item' is not in the cited claim(s)\n"
    decide = full_meeting_acceptance.distinct_repair_failure
    assert decide(initial, changed)
    assert not decide(initial, "line 40 ERROR uncited: states a fact but cites no claim id\n")
    assert not decide(initial, changed + initial)
    assert not decide(initial, "model connection failed")
    assert not decide("model connection failed", changed)


def test_script_attempt_evidence_survives_following_repair(full_meeting_acceptance, tmp_path):
    work = tmp_path / "meeting"
    work.mkdir()
    script = work / "script.txt"
    script.write_text("Original actually rejected output")
    full_meeting_acceptance.snapshot_script_attempt(tmp_path, work, "initial")
    script.write_text("Later actual repair output")
    full_meeting_acceptance.snapshot_script_attempt(tmp_path, work, "repair-1")
    assert (tmp_path / "script-attempts/initial/script.txt").read_text().startswith("Original")
    assert (tmp_path / "script-attempts/repair-1/script.txt").read_text().startswith("Later")


@pytest.mark.parametrize("write_code", [0, 1])
def test_transport_resume_preserves_third_script_and_never_allows_fourth_write(
    full_meeting_acceptance, tmp_path, monkeypatch, write_code
):
    monkeypatch.setattr(full_meeting_acceptance.platform, "system", lambda: "Linux")
    prior, out = tmp_path / "prior", tmp_path / "out"
    (prior / "meeting").mkdir(parents=True)
    (out / "meeting").mkdir(parents=True)
    (prior / "full-meeting-summary.json").write_text(
        json.dumps(
            {
                "platform": "Linux-native",
                "architecture": platform.machine(),
                "explicit_test_model": "authorized-model",
                "downstream": {
                    "checked_article": True,
                    "publication": {"published_locally_only": True},
                },
            }
        )
    )
    (prior / "published-source").mkdir()
    (prior / "desk-export").mkdir()
    (prior / "published-source/actual-item.json").write_text("unchanged source item")
    manifest = {}
    for name in ("meeting/recap.json", "meeting/article.json", "official-documents.json"):
        (prior / name).write_bytes(b'"unchanged actual artifact bytes"')
        manifest[name] = hashlib.sha256((prior / name).read_bytes()).hexdigest()
    (prior / "script-attempt-manifest.json").write_text(
        json.dumps(
            {
                "prior_actual_writes": 2,
                "new_attempts": [{"attempt": 3}],
            }
        )
    )
    (prior / "downstream-stages.json").write_text(
        json.dumps(
            [
                {
                    "command": ["python", "-m", "civiccast_brief.script", "write"],
                    "returncode": write_code,
                },
                {
                    "command": ["python", "-m", "civiccast_brief.script", "check"],
                    "returncode": 1,
                    "failure_tail": "Relay client budget 32 cannot complete 51 authenticated script line checks",
                },
            ]
        )
    )
    (prior / "meeting/script.txt").write_text("The preserved third actual draft")
    (prior / "meeting/script.json").write_text("[]")
    if write_code:
        with pytest.raises(ValueError, match="held, no fourth write"):
            full_meeting_acceptance.copy_actual_third_script(
                out, prior, manifest, "authorized-model"
            )
    else:
        result = full_meeting_acceptance.copy_actual_third_script(
            out, prior, manifest, "authorized-model"
        )
        assert result["attempts_before"] == 3 and result["deterministic_script_reuse"]
        assert (out / "meeting/script.txt").read_bytes() == (
            prior / "meeting/script.txt"
        ).read_bytes()
        assert (
            manifest["meeting/script.txt"]
            == hashlib.sha256((prior / "meeting/script.txt").read_bytes()).hexdigest()
        )
