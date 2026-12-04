"""Installed and public versions must identify the same release."""

import importlib.metadata
import tomllib
from pathlib import Path

import civiccast_brief
import civiccast_brief.record


def test_installed_and_public_versions_match_release_metadata():
    project = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())
    expected = project["project"]["version"]
    assert importlib.metadata.version("civiccast-brief") == expected
    assert civiccast_brief.__version__ == expected
    assert civiccast_brief.record.__version__ == expected
