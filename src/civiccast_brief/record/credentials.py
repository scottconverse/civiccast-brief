"""API keys, read from the operating system's credential store.

TownRecord spec 17: "API keys go in the operating system's credential store (Windows
Credential Manager, macOS Keychain)" and "An environment variable overrides a
saved key." So a key is looked up in that order: the environment variable,
then the store. Nothing here prints, logs or returns a key anywhere but to its
caller; log lines name the target and the error code, never the value.

On Windows the store is read with ``CredReadW`` through ctypes, so no new
dependency is needed. A generic credential saved with
``cmdkey /generic:TownRecord/youtube-data-api /user:youtube /pass:...`` holds
its password as UTF-16LE, and that is how the blob is decoded. Other
platforms use macOS Keychain or Linux Secret Service. Store failures never fall
back to plaintext files. Secrets never appear in subprocess arguments.
"""

from __future__ import annotations

import ctypes
import logging
import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Mapping
from ctypes import wintypes
from typing import Any

logger = logging.getLogger(__name__)

#: The Credential Manager target that holds the YouTube Data API key.
YOUTUBE_API_KEY_TARGET = "TownRecord/youtube-data-api"

#: The environment variable that overrides the saved key .
YOUTUBE_API_KEY_ENV = "TOWNRECORD_YOUTUBE_API_KEY"

#: ``CRED_TYPE_GENERIC``: a credential saved by ``cmdkey /generic``.
CRED_TYPE_GENERIC = 1

#: ``ERROR_NOT_FOUND``: the store has no credential under that target.
ERROR_NOT_FOUND = 1168


class CREDENTIALW(ctypes.Structure):
    """The Win32 ``CREDENTIALW`` structure that ``CredReadW`` fills in."""

    _fields_ = [  # noqa: RUF012 -- ctypes reads this class attribute
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


class _Advapi:
    """``advapi32``'s two credential calls, typed, and the thread's last error."""

    def __init__(self) -> None:
        dll = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
        self.CredReadW = dll.CredReadW
        self.CredReadW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.POINTER(CREDENTIALW)),
        ]
        self.CredReadW.restype = wintypes.BOOL
        self.CredFree = dll.CredFree
        self.CredFree.argtypes = [ctypes.c_void_p]
        self.CredFree.restype = None

    def last_error(self) -> int:
        return ctypes.get_last_error()  # type: ignore[attr-defined]


def _decode(blob: bytes) -> str:
    """The password of a generic credential: UTF-16LE as cmdkey writes it."""
    if len(blob) % 2 == 0:
        try:
            return blob.decode("utf-16-le")
        except UnicodeDecodeError:
            pass
    return blob.decode("utf-8", errors="strict")


def read_windows_credential(target: str, *, api: Any = None) -> str | None:
    """Return the password of the generic credential `target`, or None.

    None when the store has no such credential (``ERROR_NOT_FOUND``), and also
    when the store refuses for another reason; that one is logged with its
    error code. `api` is for tests: an object with ``CredReadW``, ``CredFree``
    and ``last_error``.
    """
    if api is None:
        if sys.platform != "win32":
            return None
        api = _Advapi()
    pointer = ctypes.POINTER(CREDENTIALW)()
    if not api.CredReadW(target, CRED_TYPE_GENERIC, 0, ctypes.byref(pointer)):
        error = api.last_error()
        if error != ERROR_NOT_FOUND:
            logger.warning("The credential store could not read %s (error %s).", target, error)
        return None
    try:
        cred = pointer.contents
        blob = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
    finally:
        api.CredFree(pointer)
    value = _decode(blob).strip().strip("\x00").strip()
    return value or None


class CredentialStoreError(RuntimeError):
    """The OS store is unavailable or refused the operation (no secret in the message)."""


_MAC_LOCK = threading.Lock()
_MAC_ACCOUNT = b"CivicCastBrief"


def _mac_operation(operation: str, target: str, secret: str | None = None) -> str | None:
    """Use Security.framework directly, with UI disabled for scheduled/headless jobs.

    The service is the existing target name and the account is CivicCastBrief.
    A locked keychain fails instead of prompting or saving a plaintext substitute.
    """
    lib = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
    ptr = ctypes.c_void_p
    uint = ctypes.c_uint32
    lib.SecKeychainFindGenericPassword.argtypes = [
        ptr,
        uint,
        ctypes.c_char_p,
        uint,
        ctypes.c_char_p,
        ctypes.POINTER(uint),
        ctypes.POINTER(ptr),
        ctypes.POINTER(ptr),
    ]
    lib.SecKeychainFindGenericPassword.restype = ctypes.c_int32
    lib.SecKeychainAddGenericPassword.argtypes = [
        ptr,
        uint,
        ctypes.c_char_p,
        uint,
        ctypes.c_char_p,
        uint,
        ptr,
        ctypes.POINTER(ptr),
    ]
    lib.SecKeychainAddGenericPassword.restype = ctypes.c_int32
    lib.SecKeychainItemModifyAttributesAndData.argtypes = [ptr, ptr, uint, ptr]
    lib.SecKeychainItemModifyAttributesAndData.restype = ctypes.c_int32
    lib.SecKeychainItemDelete.argtypes = [ptr]
    lib.SecKeychainItemDelete.restype = ctypes.c_int32
    lib.SecKeychainItemFreeContent.argtypes = [ptr, ptr]
    lib.SecKeychainItemFreeContent.restype = ctypes.c_int32
    lib.SecKeychainGetUserInteractionAllowed.argtypes = [ctypes.POINTER(ctypes.c_ubyte)]
    lib.SecKeychainGetUserInteractionAllowed.restype = ctypes.c_int32
    lib.SecKeychainSetUserInteractionAllowed.argtypes = [ctypes.c_ubyte]
    lib.SecKeychainSetUserInteractionAllowed.restype = ctypes.c_int32
    core = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    core.CFRelease.argtypes = [ptr]
    core.CFRelease.restype = None
    service = target.encode("utf-8")
    account = _MAC_ACCOUNT
    length, data, item = uint(), ptr(), ptr()
    allowed = ctypes.c_ubyte()
    with _MAC_LOCK:
        status = lib.SecKeychainGetUserInteractionAllowed(ctypes.byref(allowed))
        if status:
            raise CredentialStoreError(f"Keychain interaction status failed (error {status}).")
        status = lib.SecKeychainSetUserInteractionAllowed(False)
        if status:
            raise CredentialStoreError(f"Keychain headless access failed (error {status}).")
        try:
            status = lib.SecKeychainFindGenericPassword(
                None,
                len(service),
                service,
                len(account),
                account,
                ctypes.byref(length),
                ctypes.byref(data),
                ctypes.byref(item),
            )
            if status not in (0, -25300):  # errSecItemNotFound
                raise CredentialStoreError(f"Keychain lookup failed (error {status}).")
            if operation == "read":
                return ctypes.string_at(data, length.value).decode("utf-8") if status == 0 else None
            if operation == "delete":
                if status == 0:
                    status = lib.SecKeychainItemDelete(item)
                else:
                    return None
            elif operation == "write":
                value = (secret or "").encode("utf-8")
                if status == 0:
                    status = lib.SecKeychainItemModifyAttributesAndData(
                        item, None, len(value), value
                    )
                else:
                    status = lib.SecKeychainAddGenericPassword(
                        None,
                        len(service),
                        service,
                        len(account),
                        account,
                        len(value),
                        value,
                        None,
                    )
            if status:
                raise CredentialStoreError(f"Keychain {operation} failed (error {status}).")
            return None
        finally:
            if data.value:
                lib.SecKeychainItemFreeContent(None, data)
            if item.value:
                core.CFRelease(item)
            lib.SecKeychainSetUserInteractionAllowed(allowed)


def _linux_operation(operation: str, target: str, secret: str | None = None) -> str | None:
    executable = shutil.which("secret-tool")
    if not executable:
        raise CredentialStoreError("Linux Secret Service needs secret-tool (libsecret-tools).")
    argv = [executable, {"read": "lookup", "write": "store", "delete": "clear"}[operation]]
    if operation == "write":
        argv += ["--label=CivicCast Brief"]
    argv += ["application", "CivicCastBrief", "target", target]
    try:
        result = subprocess.run(
            argv,
            input=secret if operation == "write" else "",
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        raise CredentialStoreError(
            "Linux Secret Service could not complete the operation."
        ) from None
    if result.returncode:
        # secret-tool lookup/clear use 1 for a missing item. An error diagnostic
        # means locked/unavailable/denied; never include its potentially private text.
        if operation in ("read", "delete") and result.returncode == 1 and not result.stderr.strip():
            return None
        raise CredentialStoreError("Linux Secret Service refused the operation; unlock the store.")
    return result.stdout.removesuffix("\n") if operation == "read" else None


def read_credential(target: str) -> str | None:
    """Read the OS store; never create a plaintext fallback on any platform.

    A missing item returns None. Native store errors are raised so operators can
    distinguish a locked/unavailable store from an absent credential.
    """
    if sys.platform == "win32":
        return read_windows_credential(target)
    if sys.platform == "darwin":
        return _mac_operation("read", target)
    if sys.platform.startswith("linux"):
        return _linux_operation("read", target)
    raise CredentialStoreError("This operating system has no supported credential store.")


def write_credential(target: str, secret: str) -> None:
    """Save a credential in the current user's secure OS store."""
    if not target or not secret or "\x00" in target or "\x00" in secret:
        raise ValueError("A nonempty target and secret without NUL characters are required.")
    if sys.platform == "darwin":
        _mac_operation("write", target, secret)
    elif sys.platform.startswith("linux"):
        _linux_operation("write", target, secret)
    elif sys.platform == "win32":
        api = ctypes.WinDLL("advapi32", use_last_error=True)
        api.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIALW), wintypes.DWORD]
        api.CredWriteW.restype = wintypes.BOOL
        blob = secret.encode("utf-16-le")
        buffer = ctypes.create_string_buffer(blob, len(blob))
        cred = CREDENTIALW()
        cred.Type, cred.TargetName, cred.UserName = CRED_TYPE_GENERIC, target, "CivicCastBrief"
        cred.CredentialBlobSize = len(blob)
        cred.CredentialBlob = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))
        cred.Persist = 2  # CRED_PERSIST_LOCAL_MACHINE, available to this user's scheduled jobs.
        if not api.CredWriteW(ctypes.byref(cred), 0):
            raise CredentialStoreError(
                f"Credential Manager write failed (error {ctypes.get_last_error()})."
            )
    else:
        raise CredentialStoreError("This operating system has no supported credential store.")


def delete_credential(target: str) -> None:
    """Delete only the named credential; missing credentials are harmless."""
    if sys.platform == "darwin":
        _mac_operation("delete", target)
    elif sys.platform.startswith("linux"):
        _linux_operation("delete", target)
    elif sys.platform == "win32":
        api = ctypes.WinDLL("advapi32", use_last_error=True)
        api.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        api.CredDeleteW.restype = wintypes.BOOL
        if not api.CredDeleteW(target, CRED_TYPE_GENERIC, 0):
            error = ctypes.get_last_error()
            if error != ERROR_NOT_FOUND:
                raise CredentialStoreError(f"Credential Manager delete failed (error {error}).")
    else:
        raise CredentialStoreError("This operating system has no supported credential store.")


def youtube_api_key(environ: Mapping[str, str] | None = None) -> str | None:
    """The YouTube Data API key: the environment variable, then the store, or None."""
    env = os.environ if environ is None else environ
    from_env = (env.get(YOUTUBE_API_KEY_ENV) or "").strip()
    if from_env:
        return from_env
    return read_credential(YOUTUBE_API_KEY_TARGET)
