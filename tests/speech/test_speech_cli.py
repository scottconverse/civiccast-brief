"""The speech program's ``diarize`` command finds the pinned models.

The models are a Hugging Face cache at a fixed folder, not the empty user cache. ``diarize``
must point ``HF_HOME`` there when it is unset, honour an explicit ``HF_HOME``, and when the
folder is missing say where to get the models and how to unpack them.
"""

from __future__ import annotations

import json

from civiccast_brief.speech import __main__ as speech


def _last_line(capsys) -> dict:
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_diarize_uses_the_pinned_models_folder_when_hf_home_is_unset(tmp_path, monkeypatch, capsys):
    models = tmp_path / "hf"
    models.mkdir()
    monkeypatch.delenv("HF_HOME", raising=False)
    monkeypatch.setenv("CIVICCAST_MODELS_HF_HOME", str(models))
    code = speech.diarize(tmp_path / "missing.wav", tmp_path / "out.json")
    # The models folder exists, so the run goes on to the next check (the audio file).
    assert code == 1
    assert "no audio file" in _last_line(capsys)["error"]


def test_diarize_keeps_an_explicit_hf_home(tmp_path, monkeypatch, capsys):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.setenv("HF_HOME", str(elsewhere))
    monkeypatch.setenv("CIVICCAST_MODELS_HF_HOME", str(tmp_path / "not-used"))
    speech.diarize(tmp_path / "missing.wav", tmp_path / "out.json")
    # It read the explicit HF_HOME (which exists), not the unused pinned folder.
    assert "no audio file" in _last_line(capsys)["error"]


def test_diarize_says_where_to_get_the_models_when_the_folder_is_missing(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.delenv("HF_HOME", raising=False)
    monkeypatch.setenv("CIVICCAST_MODELS_HF_HOME", str(tmp_path / "nowhere"))
    code = speech.diarize(tmp_path / "missing.wav", tmp_path / "out.json")
    assert code == 1
    error = _last_line(capsys)["error"]
    assert speech.MODELS_RELEASE_URL in error
    assert "unzip" in error
    assert "HF_HOME" in error


def test_the_default_models_folder_is_the_release_folder():
    default = str(speech.DEFAULT_MODELS_HF_HOME).replace("\\", "/")
    assert default.endswith("civiccast-brief-models/hf")
