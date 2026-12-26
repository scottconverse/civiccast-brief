"""Keep console-child windows hidden when the desktop app has no console."""

import contextlib
import os
import subprocess
import sys
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import IO, Any


def hidden_process_kwargs() -> dict[str, int]:
    """Start a Windows child with no console of its own; leave other systems unchanged.

    The weekly run is a long-lived console process that starts hundreds of children (a writer,
    ffmpeg, ffprobe, yt-dlp, the speech engines). A child started with no flags gets a console
    of its own, and every console takes desktop heap from the shared window station. Boulder's
    26 November 2026 run started children for nine hours and then both the writer and ffmpeg
    failed at 0xC0000142 (STATUS_DLL_INIT_FAILED) while the parent kept working: the child's
    DLL init failed, not the child's code. ``CREATE_NO_WINDOW`` starts the child without a
    console at all, so a long run does not accumulate that heap, and no window can flash."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def kill_owned_tree(proc: subprocess.Popen) -> None:
    """Terminate exactly this process's tree, and nothing by image name."""
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=10,
                check=False,
                **hidden_process_kwargs(),
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    if proc.poll() is None:
        proc.kill()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


@contextlib.contextmanager
def _owned(argv: Sequence[str], **options: Any) -> Iterator[subprocess.Popen]:
    """Start a program, and on the way out stop it and every program it started.

    On Windows it runs in a job object of its own. What it starts joins that job by itself, so
    ending the job reaches a program whose parent is gone, and can reach nothing else. It starts
    suspended, so it can start nothing before it is in the job. A job in a job is allowed. If
    Windows gives no job, only a program that still runs is stopped, with its tree."""
    if sys.platform != "win32":
        process = subprocess.Popen(argv, **options)
        try:
            yield process
        finally:
            if process.poll() is None:
                kill_owned_tree(process)
        return
    import ctypes
    from ctypes import wintypes

    create_suspended = 0x4
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    ntdll = ctypes.WinDLL("ntdll")
    ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
    flags = hidden_process_kwargs()["creationflags"] | create_suspended
    job = kernel32.CreateJobObjectW(None, None)
    try:
        process = subprocess.Popen(argv, creationflags=flags, **options)
        in_job = False
        try:
            handle = int(process._handle)  # type: ignore[attr-defined]
            in_job = bool(job and kernel32.AssignProcessToJobObject(job, handle))
            if ntdll.NtResumeProcess(handle) < 0:
                raise OSError(f"Windows could not start {argv[0]}")
            yield process
        finally:
            if in_job:
                kernel32.TerminateJobObject(job, 1)
            if process.poll() is None:
                kill_owned_tree(process)
    finally:
        if job:
            kernel32.CloseHandle(job)


def _text(output: IO[bytes]) -> str:
    """What a child wrote. A bad byte, which one cut character makes, does not lose the rest."""
    output.seek(0)
    text = output.read().decode("utf-8", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def run_to_deadline(
    argv: Sequence[str],
    stdin: str,
    timeout: float,
    *,
    cwd: Path,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """``subprocess.run`` with captured text, that really ends at its timeout.

    On Windows ``subprocess.run`` stops only the child and then waits until every program the
    child started has closed the output. It also writes ``stdin`` before it starts to count, so a
    child that never reads a long prompt hangs it for good. Here the prompt and the output are
    files, so only the child itself is waited for, and what it started is stopped when it ends.
    Raises ``subprocess.TimeoutExpired``."""
    with (
        tempfile.TemporaryFile() as prompt,
        tempfile.TemporaryFile() as out,
        tempfile.TemporaryFile() as err,
    ):
        prompt.write(stdin.encode("utf-8"))
        prompt.seek(0)
        with _owned(
            list(argv),
            stdin=prompt,
            stdout=out,
            stderr=err,
            env=None if env is None else dict(env),
            cwd=cwd,
        ) as process:
            code = process.wait(timeout=timeout)
        return subprocess.CompletedProcess(process.args, code, _text(out), _text(err))


def parent_alive(pid: int) -> bool:
    """Whether the process with ``pid`` is still running.

    Windows stops a scheduled task's own process but leaves a python child it started to run
    with no console, where every child it starts fails with 0xC0000142. A handle that cannot be
    opened counts as gone. Other systems always answer True, since nothing stops the caller's
    task this way."""
    if sys.platform != "win32":
        return True
    import ctypes

    process_query_limited_information = 0x1000
    still_active = 259
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    kernel32.GetExitCodeProcess.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == still_active
    finally:
        kernel32.CloseHandle(handle)


def task_parent_pid() -> int:
    """The pid of the process the task scheduler started, past a virtual environment's launcher.

    A venv's ``python.exe`` starts the real interpreter as its child and waits for it, so the
    interpreter's own parent is the launcher, which outlives the task. Running under a launcher,
    step once past it to the launcher's parent; anywhere else, the parent is the answer."""
    parent = os.getppid()
    if sys.platform != "win32":
        return parent
    executable = sys.executable
    base = getattr(sys, "_base_executable", executable)
    if os.path.normcase(executable) == os.path.normcase(base):
        return parent
    import ctypes

    class ProcessEntry32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", ctypes.c_ulong),
            ("cntUsage", ctypes.c_ulong),
            ("th32ProcessID", ctypes.c_ulong),
            ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", ctypes.c_ulong),
            ("cntThreads", ctypes.c_ulong),
            ("th32ParentProcessID", ctypes.c_ulong),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", ctypes.c_ulong),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    th32cs_snapprocess = 0x2
    invalid_handle = ctypes.c_void_p(-1).value
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.argtypes = [ctypes.c_ulong, ctypes.c_ulong]
    kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    kernel32.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ProcessEntry32W)]
    kernel32.Process32FirstW.restype = ctypes.c_int
    kernel32.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ProcessEntry32W)]
    kernel32.Process32NextW.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    try:
        snapshot = kernel32.CreateToolhelp32Snapshot(th32cs_snapprocess, 0)
    except OSError:
        return parent
    if not snapshot or snapshot == invalid_handle:
        return parent
    try:
        entry = ProcessEntry32W()
        entry.dwSize = ctypes.sizeof(ProcessEntry32W)
        found = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while found:
            if entry.th32ProcessID == parent:
                name = Path(executable).name
                if entry.szExeFile.lower() == name.lower():
                    return int(entry.th32ParentProcessID)
                return parent
            found = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        return parent
    finally:
        kernel32.CloseHandle(snapshot)


def streaming_python() -> str:
    """A pythonw parent needs the console interpreter for worker stdio."""
    executable = Path(sys.executable)
    console = executable.with_name("python.exe")
    if executable.name.lower() == "pythonw.exe" and console.is_file():
        return str(console)
    return sys.executable
