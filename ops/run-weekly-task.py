"""Run a city PowerShell job headlessly and return its exit status to Task Scheduler."""

from __future__ import annotations

import _winapi
import ctypes
import os
import subprocess
import sys
from collections.abc import Sequence
from ctypes import wintypes


class _JobLimits(ctypes.Structure):
    _fields_ = [
        ("process_time", ctypes.c_int64),
        ("job_time", ctypes.c_int64),
        ("flags", wintypes.DWORD),
        ("min_working_set", ctypes.c_size_t),
        ("max_working_set", ctypes.c_size_t),
        ("active_processes", wintypes.DWORD),
        ("affinity", ctypes.c_size_t),
        ("priority", wintypes.DWORD),
        ("scheduling", wintypes.DWORD),
    ]


class _ExtendedJobLimits(ctypes.Structure):
    _fields_ = [
        ("basic", _JobLimits),
        ("io_counters", ctypes.c_uint64 * 6),
        ("memory", ctypes.c_size_t * 4),
    ]


def run(argv: Sequence[str]) -> int:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel.SetInformationJobObject.restype = wintypes.BOOL
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel.ResumeThread.argtypes = [wintypes.HANDLE]
    kernel.ResumeThread.restype = wintypes.DWORD

    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError()
    try:
        # This handle belongs to the exact process Task Scheduler starts. Closing it on exit
        # or forced termination ends the whole PowerShell tree, including the audio tools.
        limits = _ExtendedJobLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError()

        # Assign the suspended child before any of the wrapper's commands are allowed to run.
        process, thread, _, _ = _winapi.CreateProcess(
            argv[0],
            subprocess.list2cmdline(argv),
            None,
            None,
            False,
            subprocess.CREATE_NO_WINDOW | 0x00000004,  # CREATE_SUSPENDED
            None,
            None,
            subprocess.STARTUPINFO(),
        )
        try:
            if not kernel.AssignProcessToJobObject(job, process):
                error = ctypes.WinError()
                _winapi.TerminateProcess(process, 1)
                raise error
            if kernel.ResumeThread(thread) == 0xFFFFFFFF:
                raise ctypes.WinError()
            _winapi.WaitForSingleObject(process, _winapi.INFINITE)
            return _winapi.GetExitCodeProcess(process)
        finally:
            _winapi.CloseHandle(thread)
            _winapi.CloseHandle(process)
    finally:
        _winapi.CloseHandle(job)


def main() -> int:
    if len(sys.argv) < 3:
        return 2
    os.environ["CIVICCAST_BROWSER_HEADLESS"] = "1"
    try:
        return run(sys.argv[1:])
    except OSError as exc:
        return exc.winerror or 1


if __name__ == "__main__":
    raise SystemExit(main())
