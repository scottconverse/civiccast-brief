"""Keep console-child windows hidden when the desktop app has no console."""

import os
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path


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
    child that never reads a long prompt hangs it for good. Here the prompt comes from a file,
    and the child's whole tree is stopped. Raises ``subprocess.TimeoutExpired``."""
    with tempfile.TemporaryFile() as prompt:
        prompt.write(stdin.encode("utf-8"))
        prompt.seek(0)
        process = subprocess.Popen(
            list(argv),
            stdin=prompt,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=None if env is None else dict(env),
            cwd=cwd,
            **hidden_process_kwargs(),
        )
        try:
            out, err = process.communicate(timeout=timeout)
        except BaseException:
            kill_owned_tree(process)
            raise
    return subprocess.CompletedProcess(process.args, process.returncode, out, err)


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
