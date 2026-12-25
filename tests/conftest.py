"""Settings shared by every test."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def no_real_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test reads the machine's real YouTube key.

    A developer's machine can hold a real key in Credential Manager or the environment. Every
    test starts with neither; a test that wants a key sets a fake one itself.
    """
    from civiccast_brief.record import credentials

    monkeypatch.delenv(credentials.YOUTUBE_API_KEY_ENV, raising=False)
    monkeypatch.setattr(credentials, "read_credential", lambda target: None)


class _NoChrome:
    """Stands in for Google Chrome: a test that reaches for the real browser is told no."""

    def __getattr__(self, name: str):
        from civiccast_brief.citybuild.fetch import FetchError

        def refuse(*_args, **_kwargs):
            raise FetchError("no Chrome in tests")

        return refuse


@pytest.fixture(autouse=True)
def no_real_chrome():
    """No test opens the installed Chrome; a test that needs a browser gives a fake one."""
    from civiccast_brief.citybuild import browser

    browser.use(_NoChrome())  # type: ignore[arg-type]
    yield
    browser.use(None)


@pytest.fixture(autouse=True)
def no_second_reader(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test reaches the model that checks stories: it is down unless a test gives a fake."""
    from civiccast_brief.article import ground
    from civiccast_brief.script.llm import ModelUnreachable

    def refuse(_prompt: str):
        raise ModelUnreachable("no model in tests")

    monkeypatch.setattr(ground, "second_reader", lambda _body="": refuse)


@pytest.fixture
def agreeing_reader(monkeypatch: pytest.MonkeyPatch, no_second_reader: None) -> None:
    """A second reader that backs every line with words of the meeting header, for the tests
    that are about something other than what the record says."""
    import json

    from civiccast_brief.article import ground

    def agree(prompt: str):
        proof = prompt.split("\nMEETING: ", 1)[1].split("\n", 1)[0]
        rows = json.loads(prompt.split("\nROWS\n", 1)[1])
        numbers = [line["index"] for row in rows for line in row["lines"]]
        answer = [{"index": n, "verdict": "supported", "proof": proof} for n in numbers]
        return json.dumps({"rows": answer}), None

    monkeypatch.setattr(ground, "second_reader", lambda _body="": agree)
