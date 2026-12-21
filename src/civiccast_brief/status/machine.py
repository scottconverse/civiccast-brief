"""Current machine gauges and the 24-hour history sparklines."""

from __future__ import annotations

import ctypes
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from civiccast_brief.status.history import HistoryStore

GPU_QUERY = "name,utilization.gpu,memory.used,memory.total,temperature.gpu"


class _FileTime(ctypes.Structure):
    _fields_ = [
        ("low", ctypes.c_ulong),
        ("high", ctypes.c_ulong),
    ]


class _MemoryStatus(ctypes.Structure):
    _fields_ = [
        ("length", ctypes.c_ulong),
        ("memory_load", ctypes.c_ulong),
        ("total_phys", ctypes.c_ulonglong),
        ("available_phys", ctypes.c_ulonglong),
        ("total_page", ctypes.c_ulonglong),
        ("available_page", ctypes.c_ulonglong),
        ("total_virtual", ctypes.c_ulonglong),
        ("available_virtual", ctypes.c_ulonglong),
        ("available_extended", ctypes.c_ulonglong),
    ]


def _ft_value(value: _FileTime) -> int:
    return (int(value.high) << 32) | int(value.low)


def _cpu_times() -> tuple[int, int, int] | None:
    if sys.platform != "win32":
        return None
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        kernel32.GetSystemTimes.argtypes = [
            ctypes.POINTER(_FileTime),
            ctypes.POINTER(_FileTime),
            ctypes.POINTER(_FileTime),
        ]
        kernel32.GetSystemTimes.restype = ctypes.c_int
        idle, kernel, user = _FileTime(), _FileTime(), _FileTime()
        if not kernel32.GetSystemTimes(
            ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
        ):
            return None
        return _ft_value(idle), _ft_value(kernel), _ft_value(user)
    except (OSError, AttributeError):
        return None


def _memory() -> dict[str, float] | None:
    if sys.platform != "win32":
        return None
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        status = _MemoryStatus()
        status.length = ctypes.sizeof(_MemoryStatus)
        kernel32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(_MemoryStatus)]
        kernel32.GlobalMemoryStatusEx.restype = ctypes.c_int
        if not kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) or not status.total_phys:
            return None
        used = status.total_phys - status.available_phys
        return {
            "percent": round(used / status.total_phys * 100.0, 1),
            "used_gb": round(used / (1024**3), 2),
            "total_gb": round(status.total_phys / (1024**3), 2),
        }
    except (OSError, AttributeError):
        return None


def _disk(path: str) -> dict[str, Any]:
    target = Path(path)
    try:
        if sys.platform == "win32" and not target.exists():
            return {"available": False}
        usage = shutil.disk_usage(path)
    except OSError:
        return {"available": False}
    if not usage.total:
        return {"available": False}
    used_pct = usage.used / usage.total * 100.0
    free_pct = usage.free / usage.total * 100.0
    return {
        "available": True,
        "used_percent": round(used_pct, 1),
        "free_percent": round(free_pct, 1),
        "used_gb": round(usage.used / (1024**3), 1),
        "free_gb": round(usage.free / (1024**3), 1),
        "total_gb": round(usage.total / (1024**3), 1),
    }


def _parse_gpu_number(text: str) -> float | None:
    value = text.strip()
    if not value or "N/A" in value.upper():
        return None
    try:
        return float(value)
    except ValueError:
        return None


def sample_gpu() -> dict[str, Any]:
    """Read the whole GPU, which is shared with TownCompute; it is never attributed to CivicCast."""
    command = [
        "nvidia-smi",
        f"--query-gpu={GPU_QUERY}",
        "--format=csv,noheader,nounits",
    ]
    try:
        done = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"available": False, "error": type(exc).__name__}
    if done.returncode != 0:
        return {"available": False, "error": "nvidia-smi did not answer"}
    rows = [line.strip() for line in done.stdout.splitlines() if line.strip()]
    if not rows:
        return {"available": False, "error": "no NVIDIA GPU reported"}
    utils: list[float] = []
    temps: list[float] = []
    used_mb = 0.0
    total_mb = 0.0
    names: list[str] = []
    for row in rows:
        parts = [part.strip() for part in row.rsplit(",", 4)]
        if len(parts) != 5:
            continue
        names.append(parts[0])
        util = _parse_gpu_number(parts[1])
        used = _parse_gpu_number(parts[2])
        total = _parse_gpu_number(parts[3])
        temp = _parse_gpu_number(parts[4])
        if util is not None:
            utils.append(util)
        if used is not None and total is not None:
            used_mb += used
            total_mb += total
        if temp is not None:
            temps.append(temp)
    if not names:
        return {"available": False, "error": "nvidia-smi output was not readable"}
    vram_pct = (used_mb / total_mb * 100.0) if total_mb else None
    return {
        "available": True,
        "name": " + ".join(names),
        "gpu_count": len(names),
        "utilization": round(sum(utils) / len(utils), 1) if utils else None,
        "vram_percent": round(vram_pct, 1) if vram_pct is not None else None,
        "vram_used_gb": round(used_mb / 1024.0, 2),
        "vram_total_gb": round(total_mb / 1024.0, 2),
        "temperature_c": round(sum(temps) / len(temps), 1) if temps else None,
    }


def _optional_float(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


class MachineCollector:
    """Sample CPU/RAM/GPU/disks and append one row to the dashboard's 30-day history."""

    def __init__(self, history: HistoryStore | None = None) -> None:
        self.history = history
        self._last_cpu: tuple[int, int, int] | None = None

    def _cpu(self) -> float | None:
        current = _cpu_times()
        if current is None:
            return None
        previous = self._last_cpu
        if previous is None:
            time.sleep(0.12)
            previous = current
            current = _cpu_times()
            if current is None:
                return None
        self._last_cpu = current
        d_idle = _ft_value_diff(current[0], previous[0])
        d_kernel = _ft_value_diff(current[1], previous[1])
        d_user = _ft_value_diff(current[2], previous[2])
        total = d_kernel + d_user
        if total <= 0:
            return None
        busy = max(0, total - d_idle)
        return round(min(100.0, max(0.0, busy / total * 100.0)), 1)

    def collect(self, *, now: datetime | None = None) -> dict[str, Any]:
        moment = (now or datetime.now().astimezone()).astimezone()
        cpu = self._cpu()
        ram = _memory()
        try:
            gpu = sample_gpu()
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            gpu = {"available": False, "error": type(exc).__name__}
        disk_c = _disk("C:\\")
        disk_f = _disk("F:\\")
        values: dict[str, float | None] = {
            "cpu": cpu,
            "ram": _optional_float(ram.get("percent")) if ram else None,
            "gpu_util": _optional_float(gpu.get("utilization")) if gpu.get("available") else None,
            "vram": _optional_float(gpu.get("vram_percent")) if gpu.get("available") else None,
            "gpu_temp": _optional_float(gpu.get("temperature_c")) if gpu.get("available") else None,
            "disk_c": _optional_float(disk_c.get("free_percent"))
            if disk_c.get("available")
            else None,
            "disk_f": _optional_float(disk_f.get("free_percent"))
            if disk_f.get("available")
            else None,
        }
        sparklines: dict[str, list[dict[str, object]]] = {}
        if self.history is not None:
            try:
                self.history.append(values, at=moment)
                sparklines = self.history.series(hours=24, now=moment)
            except (OSError, sqlite3.Error, ValueError):
                sparklines = {}
        return {
            "available": any(value is not None for value in values.values()),
            "sampled_at": moment.isoformat(),
            "cpu": {"percent": cpu} if cpu is not None else None,
            "ram": ram,
            "gpu": gpu,
            "disk": {"c": disk_c, "f": disk_f},
            "sparklines": sparklines,
        }


def _ft_value_diff(current: int, previous: int) -> int:
    return max(0, current - previous)
