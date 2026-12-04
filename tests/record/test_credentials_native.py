"""Native credential contracts; only the Windows roundtrip touches a unique fake target."""

from __future__ import annotations

import subprocess
import sys
import uuid
from types import SimpleNamespace

import pytest
from civiccast_brief.record import credentials as c
from civiccast_brief.record.credentials import read_credential as native_read


@pytest.mark.parametrize(
    "platform,backend", [("darwin", "_mac_operation"), ("linux", "_linux_operation")]
)
def test_native_dispatch(monkeypatch, platform, backend):
    calls = []
    monkeypatch.setattr(c.sys, "platform", platform)
    monkeypatch.setattr(c, backend, lambda *args: calls.append(args) or "saved")
    assert native_read("test-target") == "saved"
    c.write_credential("test-target", "secret")
    c.delete_credential("test-target")
    assert calls == [
        ("read", "test-target"),
        ("write", "test-target", "secret"),
        ("delete", "test-target"),
    ]


def test_windows_read_dispatch_stays_compatible(monkeypatch):
    monkeypatch.setattr(c.sys, "platform", "win32")
    monkeypatch.setattr(c, "read_windows_credential", lambda target: "saved:" + target)
    assert native_read("target") == "saved:target"


@pytest.mark.parametrize("operation", ["read", "write", "delete"])
def test_linux_secrets_only_on_stdin(monkeypatch, operation):
    monkeypatch.setattr(c.shutil, "which", lambda name: "/usr/bin/secret-tool")
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(returncode=0, stdout="fake-secret\n", stderr="")

    monkeypatch.setattr(c.subprocess, "run", run)
    result = c._linux_operation(operation, "test-target", "fake-secret")
    argv, kwargs = calls[0]
    assert "fake-secret" not in " ".join(argv)
    assert kwargs["input"] == ("fake-secret" if operation == "write" else "")
    assert kwargs["timeout"] == 20
    assert argv[-4:] == ["application", "CivicCastBrief", "target", "test-target"]
    assert result == ("fake-secret" if operation == "read" else None)


@pytest.mark.parametrize("operation", ["read", "delete"])
def test_linux_missing_item(monkeypatch, operation):
    monkeypatch.setattr(c.shutil, "which", lambda name: "/usr/bin/secret-tool")
    monkeypatch.setattr(
        c.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=1, stdout="", stderr="")
    )
    assert c._linux_operation(operation, "test-target") is None


@pytest.mark.parametrize("operation", ["read", "write", "delete"])
def test_linux_locked_store_sanitizes_errors(monkeypatch, operation):
    monkeypatch.setattr(c.shutil, "which", lambda name: "/usr/bin/secret-tool")
    monkeypatch.setattr(
        c.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(
            returncode=1, stdout="fake-secret", stderr="private diagnostic fake-secret"
        ),
    )
    with pytest.raises(c.CredentialStoreError) as error:
        c._linux_operation(operation, "test-target", "fake-secret")
    assert "fake-secret" not in str(error.value)
    assert "private" not in str(error.value)


def test_linux_missing_tool_fails_closed(monkeypatch):
    monkeypatch.setattr(c.shutil, "which", lambda name: None)
    with pytest.raises(c.CredentialStoreError, match="libsecret-tools"):
        c._linux_operation("write", "test-target", "fake-secret")


def test_linux_timeout_does_not_expose_subprocess_input(monkeypatch):
    monkeypatch.setattr(c.shutil, "which", lambda name: "/usr/bin/secret-tool")

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("fake-secret", 20, output="fake-secret")

    monkeypatch.setattr(c.subprocess, "run", timeout)
    with pytest.raises(c.CredentialStoreError) as error:
        c._linux_operation("write", "test-target", "fake-secret")
    assert "fake-secret" not in str(error.value)
    assert error.value.__suppress_context__


@pytest.mark.skipif(sys.platform != "win32", reason="Windows API")
def test_windows_public_write_read_update_delete_roundtrip():
    target = "CivicCastBrief/test-native-" + uuid.uuid4().hex
    try:
        c.write_credential(target, "fake-one")
        assert native_read(target) == "fake-one"
        c.write_credential(target, "fake-two")
        assert native_read(target) == "fake-two"
    finally:
        c.delete_credential(target)
    assert native_read(target) is None
    c.delete_credential(target)


def test_env_override_never_touches_locked_native_store(monkeypatch):
    def locked(target):
        raise c.CredentialStoreError("locked")

    monkeypatch.setattr(c, "read_credential", locked)
    assert c.youtube_api_key({c.YOUTUBE_API_KEY_ENV: "env-key"}) == "env-key"
    with pytest.raises(c.CredentialStoreError, match="locked"):
        c.youtube_api_key({})


@pytest.mark.parametrize("status", [-25300, -25308, -25293])
def test_mac_headless_lookup_missing_or_locked(monkeypatch, status):
    """No real Keychain access; verify status handling and UI restoration."""
    calls = []

    class Function:
        def __init__(self, name):
            self.name = name

        def __call__(self, *args):
            calls.append((self.name, args))
            if self.name == "SecKeychainGetUserInteractionAllowed":
                args[0]._obj.value = 1
            if self.name == "SecKeychainFindGenericPassword":
                return status
            return 0

    class Library:
        def __getattr__(self, name):
            value = Function(name)
            setattr(self, name, value)
            return value

    monkeypatch.setattr(c.ctypes, "CDLL", lambda path: Library())
    if status == -25300:
        assert c._mac_operation("read", "throwaway-target") is None
    else:
        with pytest.raises(c.CredentialStoreError, match=str(status)):
            c._mac_operation("read", "throwaway-target")
    ui = [args[0] for name, args in calls if name == "SecKeychainSetUserInteractionAllowed"]
    assert ui[0] is False
    assert ui[1].value == 1


@pytest.mark.parametrize(
    "module_name,reader,env_name",
    [
        ("civiccast_brief.station.deploy", "cloudflare_token", "CLOUDFLARE_API_TOKEN"),
        ("civiccast_brief.station.worker", "worker_token", "CIVICCAST_WORKER_TOKEN"),
    ],
)
def test_station_consumers_use_shared_store_and_environment_override(
    monkeypatch, module_name, reader, env_name
):
    import importlib

    module = importlib.import_module(module_name)
    monkeypatch.delenv(env_name, raising=False)
    asked = []
    monkeypatch.setattr(c, "read_credential", lambda target: asked.append(target) or "stored")
    assert getattr(module, reader)() == "stored"
    assert asked == [module.TOKEN_CREDENTIAL]
    monkeypatch.setenv(env_name, "environment")
    assert getattr(module, reader)() == "environment"
    assert len(asked) == 1


def test_desk_credential_presence_uses_shared_store_without_retaining_value(monkeypatch):
    from civiccast_brief.review import site_settings

    monkeypatch.setattr(c, "read_credential", lambda target: "fake-token")
    assert site_settings.credential_exists() is True

    def locked(target):
        raise c.CredentialStoreError("locked")

    monkeypatch.setattr(c, "read_credential", locked)
    assert site_settings.credential_exists() is False
