"""The native acceptance capture uses real SMTP and restores process configuration."""

from __future__ import annotations

import importlib.util
import os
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
