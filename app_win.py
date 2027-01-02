#!/usr/bin/env python3
"""Bonjohr Optimizer — Windows-native local backend (stdlib only, shares web/ with Linux)."""

from __future__ import annotations

import argparse
import base64
import csv
import ctypes
import ctypes.wintypes
import hashlib
import io
import json
import mimetypes
import os
import platform
import re
import secrets
import shutil
import socket
import string
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

# Python 3.12 Embeddable ignores the script directory in sys.path because of python312._pth
_BASE_DIR_STR = str(Path(__file__).resolve().parent)
if _BASE_DIR_STR not in sys.path:
    sys.path.insert(0, _BASE_DIR_STR)

from core.runtime import (
    BoostLog,
    extract_checksum_for_asset,
    setup_logger,
    start_safe_daemon,
    verify_sha256,
)

# Safe optional import for Windows Registry
try:
    import winreg  # type: ignore
except ImportError:  # Allows syntax/unit testing on Linux
    winreg = None  # type: ignore

HOME = Path.home().resolve()
BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = (BASE_DIR / "web").resolve()
AUTH_TOKEN = secrets.token_urlsafe(24)

APP_VERSION = "1.9.6"
APP_VERSION_LABEL = "1.9.6"
DEFAULT_GITHUB_REPO = "Mazen-bonjohr/bonjohr-optimizer"
APP_CHANGELOG = [
    "Added Duplicate File Finder image previews + Keep Newest / Keep Oldest bulk actions, Boot Time & Slow Services tracker, Live Network Speed badge/graph + Active Apps table, one-click Update All, Release Notes viewer, and slimmer Bazzite Chrome flags",
    "Replaced DNS with OS Update (Bazzite rpm-ostree / Windows Update) in System Health Score, hid running games from Game Mode Boost optional apps, and added 5s auto-close on the summary card",
    "Upgraded Linux Task Manager to detect any user app dynamically using real PSS memory, made global Camera/Mic disable persistent across reboots on Bazzite, and fixed Homebrew cache scan/cleanup",
    "Show trimmed amount and RAM before/after summary after Trim Page Cache / RAM Trim, remove RAM Usage from Temp Cleanup Complete, and auto-check for program updates on startup (notify only without auto-updating)",
    "Bundled official WireGuard & OpenVPN MSI installers in Windows release ZIP (tools\\vpn\\) for instant offline one-click setup",
    "Added integrated Windows WireGuard (.conf) tunnel connect/disconnect, DPAPI-encrypted Remember Login for OpenVPN, and native Windows OpenFileDialog VPN import",
    "Fixed ModuleNotFoundError 'core' on embedded Python 3.12 by adding script dir to sys.path automatically",
    "Moved Unnecessary Windows Apps into a tab next to Apps (installed apps sorted first) & fixed pollJob button freeze on errors",
    "Added shared core/ package: rotating app.log (1 MB), auto-restarting safe daemon supervisor, BoostLog, TTLCache, and constant-time SHA-256 verification",
    "Added strict /api/ route-parity check (69 shared routes) and Windows CI smoke test with embedded Python 3.12",
]

LOCALAPPDATA = Path(os.environ.get("LOCALAPPDATA") or (HOME / "AppData" / "Local"))
APPDATA = Path(os.environ.get("APPDATA") or (HOME / "AppData" / "Roaming"))
CFG_DIR = APPDATA / "bonjohr-optimizer"
APP_CFG_PATH = CFG_DIR / "settings.json"
DISCORD_CFG_PATH = CFG_DIR / "discord.json"

DEFAULT_DISCORD_CLIENT_ID = "1587759118675087392"
DEFAULT_DISCORD_ICON_URL = "https://cdn.discordapp.com/app-icons/1587759118675087392/a8faad70946efaff1fa6b581becee2d0.png?size=512"

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_DISABLED_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run-BonjohrDisabled"
AUTOSTART_VALUE_NAME = "Bonjohr Optimizer"
STARTUP_DIR = APPDATA / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"

ALLOWED_POWER_PROFILES = [
    {
        "id": "e9a42b02-d5df-448d-aa00-03f14749eb61",
        "name": "Ultimate Performance",
        "desc": "Maximum performance for plugged-in gaming & heavy workloads (if available).",
    },
    {
        "id": "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c",
        "name": "High Performance",
        "desc": "Higher sustained clocks and responsiveness at higher power draw.",
    },
    {
        "id": "381b4222-f694-41f0-9685-ff5bb260df2e",
        "name": "Balanced",
        "desc": "Recommended balance of performance and power efficiency.",
    },
    {
        "id": "a1841308-3541-4fab-bc81-f71556f20b4a",
        "name": "Power Saver",
        "desc": "Lower power draw and quieter fans for light everyday tasks.",
    },
]

ALLOWED_CLEANUP_TARGETS = {
    "win_temp": "Windows Temp",
    "win_thumbnails": "Thumbnail Cache",
    "recycle_bin": "Recycle Bin",
    "pip_cache": "Pip Cache",
    "dx_shader": "DirectX Shader Cache",
    "browser_cookies": "Browser Cookies (Optional)",
    "steam_shader": "Steam Shader Cache (Optional)",
}

PLATFORM_META = {
    "platform": "windows",
    "os_label": "Windows",
    "brand_sub": "Windows Optimizer",
    "overview_sub": "Live Windows performance & health telemetry",
    "boost_sub": "Real Windows RAM working-set trim, DNS cache & SSD ReTrim",
    "autostart_label": "Start with Windows",
    "autostart_desc": "Launch Bonjohr Optimizer automatically when you sign in to Windows.",
    "trim_title": "Trim RAM Working Sets",
    "trim_desc": "Asks Windows to reclaim unused memory pages from background processes using EmptyWorkingSet.",
    "trim_cmd": "psapi!EmptyWorkingSet (accessible user processes)",
    "trim_note": "Apps stay open and reload needed pages automatically. No admin prompt needed.",
    "flush_cmd": "ipconfig /flushdns",
    "fstrim_cmd": "Optimize-Volume -DriveLetter C -ReTrim",
    "upd_title_1": "Winget Apps",
    "upd_btn_1": "Update Winget Apps",
    "upd_title_2": "Chocolatey",
    "upd_btn_2": "Update Chocolatey",
    "upd_title_3": "Windows Update",
    "upd_btn_3": "Open Windows Update",
    "upd_sub": "Updates Winget and Chocolatey apps directly in-app (live logs go to Activity Log), or opens Windows Update.",
    "apps_tab_1": "Apps",
    "apps_tab_2": "Chocolatey",
    "tweaks_sub": "Windows power plans (powercfg), Secure Boot & system health",
    "startup_sub": "Manage apps in Windows Registry Run key & Startup folder.",
    "cleanup_sub": "Only clears safe Windows user temp folders & caches. Never touches system files.",
    "apps_sub": "Uninstall Winget apps and Chocolatey packages safely",
    "updates_sub": "Keep Winget, Chocolatey and Windows up to date",
    "safe_badge": "Windows Safe",
    "quick_boost_desc": "Trim working sets, flush DNS, ReTrim SSD",
    "quick_cleanup_desc": "Clear %TEMP%, thumbnails & shader caches",
    "quick_updates_desc": "Winget, Chocolatey & Windows Update",
    "quick_apps_desc": "Uninstall Winget or Chocolatey apps",
    "boost_hint": "Windows keeps recently closed or idle memory pages in Standby / Working Sets and releases them automatically under load. Trimming working sets safely nudges idle background apps to release unused RAM.",
    "fstrim_title": "SSD ReTrim (Optimize-Volume)",
    "fstrim_desc": "Tells Windows to send TRIM commands to drive C: so unused SSD blocks stay fast.",
    "fstrim_btn": "Run ReTrim",
    "fstrim_tag": "May require Admin",
    "tweaks_plan_title": "Power & Performance Plan (powercfg)",
    "tweaks_plan_desc": "Switches official Windows power plans via powercfg — no unsafe registry hacks.",
    "health_title": "Security & System Health",
    "health_hint": "Secure Boot is configured in your PC's UEFI/BIOS settings. Run Bonjohr Optimizer as Administrator if SSD ReTrim or DNS switching needs elevation.",
    "health_card2_title": "Security & Privileges",
    "health_card2_chip": "Windows Defender",
    "health_card3_title": "Windows Version & Build",
    "health_card3_chip": "Win32 / Registry",
    "settings_auto_hint": "Auto trim uses Windows EmptyWorkingSet (user-level, no admin prompt needed) while Bonjohr Optimizer is open.",
}

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_cache_lock = threading.Lock()
_static_cache: dict[str, Any] = {}
_jobs_lock = threading.Lock()
_jobs: dict[str, dict[str, Any]] = {}
_proc_lock = threading.Lock()
_prev_proc_cpu: dict[int, tuple[float, float]] = {}
_prev_sys_cpu: tuple[int, int] | None = None


def run_cmd(args: list[str], timeout: int = 30, env: dict[str, str] | None = None) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            stdin=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except FileNotFoundError:
        return 127, "", f"Command not found: {args[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", f"Command timed out after {timeout}s"
    except Exception as exc:
        return 1, "", str(exc)


def run_ps(script: str, timeout: int = 20) -> tuple[int, str, str]:
    return run_cmd(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
        timeout=timeout,
    )


def create_job(title: str, command_preview: str) -> str:
    job_id = uuid.uuid4().hex[:12]
    with _jobs_lock:
        if len(_jobs) >= 40:
            finished = sorted(
                ((k, v.get("finished_at") or 0) for k, v in _jobs.items() if v.get("status") != "running"),
                key=lambda x: x[1],
            )
            for old_id, _ in finished[: max(0, len(_jobs) - 30)]:
                _jobs.pop(old_id, None)
        _jobs[job_id] = {
            "id": job_id,
            "title": title,
            "command": command_preview,
            "status": "running",
            "logs": [f"> {command_preview}"],
            "result": None,
            "started_at": time.time(),
            "finished_at": None,
        }
    return job_id


def append_job_log(job_id: str, line: str) -> None:
    if not line:
        return
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job:
            job["logs"].append(line)
            if len(job["logs"]) > 500:
                job["logs"] = job["logs"][-500:]


def finish_job(job_id: str, status: str, result: Any = None) -> None:
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job:
            job["status"] = status
            job["result"] = result
            job["finished_at"] = time.time()


def run_cmd_streaming(job_id: str, args: list[str], timeout: int = 300) -> int:
    try:
        proc = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            stdin=subprocess.DEVNULL,
            bufsize=1,
            creationflags=CREATE_NO_WINDOW,
        )
    except FileNotFoundError:
        append_job_log(job_id, f"ERROR: Command not found: {args[0]}")
        return 127
    except Exception as exc:
        append_job_log(job_id, f"ERROR: {exc}")
        return 1

    start = time.time()
    assert proc.stdout is not None
    try:
        for line in proc.stdout:
            append_job_log(job_id, line.rstrip())
            if time.time() - start > timeout:
                proc.kill()
                append_job_log(job_id, f"ERROR: Timed out after {timeout}s")
                return 124
        proc.wait(timeout=10)
        return proc.returncode
    except Exception as exc:
        proc.kill()
        append_job_log(job_id, f"ERROR: {exc}")
        return 1


def format_bytes(num: int) -> str:
    value = float(max(0, num))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{value:.1f} TB"


def dir_size(path: Path) -> int:
    if not path.exists() or path.is_symlink():
        return 0
    total = 0
    try:
        if path.is_file():
            return path.stat().st_size
        for root, dirs, files in os.walk(path, followlinks=False):
            dirs[:] = [d for d in dirs if not (Path(root) / d).is_symlink()]
            for name in files:
                fp = Path(root) / name
                try:
                    if not fp.is_symlink():
                        total += fp.stat().st_size
                except OSError:
                    continue
    except OSError:
        pass
    return total


def safe_clear_dir(path: Path) -> int:
    resolved = path.resolve()
    allowed_roots = [HOME.resolve(), LOCALAPPDATA.resolve(), APPDATA.resolve()]
    if resolved in allowed_roots or not any(r in resolved.parents for r in allowed_roots):
        raise ValueError(f"Refusing to clear unsafe path: {resolved}")
    if not resolved.exists() or path.is_symlink():
        return 0
    freed = 0
    for entry in list(resolved.iterdir()):
        low = entry.name.lower()
        if low in ("bonjohr-optimizer", "bonjohroptimizer"):
            continue
        try:
            if entry.is_symlink() or entry.is_file():
                try:
                    freed += entry.stat().st_size
                except OSError:
                    pass
                entry.unlink(missing_ok=True)
            elif entry.is_dir():
                freed += dir_size(entry)
                shutil.rmtree(entry, ignore_errors=True)
        except OSError:
            continue
    return freed


def get_cached(key: str, ttl: float, loader) -> Any:
    now = time.time()
    with _cache_lock:
        entry = _static_cache.get(key)
        if entry and now - entry["ts"] < ttl:
            return entry["val"]
    val = loader()
    with _cache_lock:
        _static_cache[key] = {"ts": now, "val": val}
    return val


def invalidate_cached(*keys: str) -> None:
    with _cache_lock:
        for k in keys:
            _static_cache.pop(k, None)


def read_meminfo() -> dict[str, int]:
    if os.name == "nt":
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        class PERFORMANCE_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("CommitTotal", ctypes.c_size_t),
                ("CommitLimit", ctypes.c_size_t),
                ("CommitPeak", ctypes.c_size_t),
                ("PhysicalTotal", ctypes.c_size_t),
                ("PhysicalAvailable", ctypes.c_size_t),
                ("SystemCache", ctypes.c_size_t),
                ("KernelTotal", ctypes.c_size_t),
                ("KernelPaged", ctypes.c_size_t),
                ("KernelNonpaged", ctypes.c_size_t),
                ("PageSize", ctypes.c_size_t),
                ("HandleCount", ctypes.c_ulong),
                ("ProcessCount", ctypes.c_ulong),
                ("ThreadCount", ctypes.c_ulong),
            ]
        st = MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
        total = int(st.ullTotalPhys)
        avail = int(st.ullAvailPhys)
        used = max(0, total - avail)
        cached = 0
        try:
            pi = PERFORMANCE_INFORMATION()
            pi.cb = ctypes.sizeof(PERFORMANCE_INFORMATION)
            if ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(pi), pi.cb):
                cached = int(pi.SystemCache) * int(pi.PageSize)
        except Exception:
            cached = 0
        swap_total = max(0, int(st.ullTotalPageFile) - total)
        commit_used = max(0, int(st.ullTotalPageFile) - int(st.ullAvailPageFile))
        swap_used = max(0, min(swap_total, commit_used - used))
        return {
            "total": total,
            "available": avail,
            "used": used,
            "cached": min(cached, avail) if avail else 0,
            "buffers": 0,
            "swap_total": swap_total,
            "swap_used": swap_used,
            "used_pct": round((used / total) * 100, 1) if total else 0.0,
        }
    return {"total": 0, "available": 0, "used": 0, "cached": 0, "buffers": 0, "swap_total": 0, "swap_used": 0, "used_pct": 0.0}


def read_cpu_pct() -> float:
    global _prev_sys_cpu
    if os.name != "nt":
        return 0.0
    try:
        class FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", ctypes.c_ulong), ("dwHighDateTime", ctypes.c_ulong)]
        idle, kernel, user = FILETIME(), FILETIME(), FILETIME()
        ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
        to_i = lambda ft: (ft.dwHighDateTime << 32) | ft.dwLowDateTime
        idle_i = to_i(idle)
        total_i = to_i(kernel) + to_i(user)
        if _prev_sys_cpu is None:
            _prev_sys_cpu = (idle_i, total_i)
            return 0.0
        p_idle, p_total = _prev_sys_cpu
        _prev_sys_cpu = (idle_i, total_i)
        dt = total_i - p_total
        di = idle_i - p_idle
        if dt <= 0:
            return 0.0
        return round(max(0.0, min(100.0, (1.0 - di / dt) * 100.0)), 1)
    except Exception:
        return 0.0


def read_uptime() -> str:
    if os.name != "nt":
        return "—"
    try:
        fn = ctypes.windll.kernel32.GetTickCount64
        fn.restype = ctypes.c_ulonglong
        seconds = int(fn() // 1000)
        days, rem = divmod(seconds, 86400)
        hours, rem = divmod(rem, 3600)
        mins, _ = divmod(rem, 60)
        if days:
            return f"{days}d {hours}h {mins}m"
        if hours:
            return f"{hours}h {mins}m"
        return f"{mins}m"
    except Exception:
        return "—"


class _NvmlUtil(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


class _NvmlMem(ctypes.Structure):
    _fields_ = [
        ("total", ctypes.c_ulonglong),
        ("free", ctypes.c_ulonglong),
        ("used", ctypes.c_ulonglong),
    ]


class _NvmlProc(ctypes.Structure):
    _fields_ = [
        ("pid", ctypes.c_uint),
        ("usedGpuMemory", ctypes.c_ulonglong),
        ("gpuInstanceId", ctypes.c_uint),
        ("computeInstanceId", ctypes.c_uint),
    ]


class _NvmlProcUtil(ctypes.Structure):
    _fields_ = [
        ("pid", ctypes.c_uint),
        ("timeStamp", ctypes.c_ulonglong),
        ("smUtil", ctypes.c_uint),
        ("memUtil", ctypes.c_uint),
        ("encUtil", ctypes.c_uint),
        ("decUtil", ctypes.c_uint),
    ]


_nvml_lock = threading.Lock()
_nvml_lib: Any = None
_nvml_dev: Any = None
_nvml_failed = False
_nvml_last_ts = 0


def _nvml_get_device() -> tuple[Any, Any] | tuple[None, None]:
    global _nvml_lib, _nvml_dev, _nvml_failed
    if _nvml_failed or os.name != "nt":
        return None, None
    with _nvml_lock:
        if _nvml_failed:
            return None, None
        if _nvml_lib is not None and _nvml_dev is not None:
            return _nvml_lib, _nvml_dev
        for dll_name in ("nvml.dll", r"C:\Windows\System32\nvml.dll"):
            try:
                lib = ctypes.CDLL(dll_name)
                if lib.nvmlInit_v2() != 0:
                    continue
                dev = ctypes.c_void_p()
                if lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(dev)) != 0:
                    continue
                _nvml_lib = lib
                _nvml_dev = dev
                return lib, dev
            except Exception:
                continue
        _nvml_failed = True
        return None, None


def _read_gpu_nvml() -> dict[str, Any] | None:
    nvml, dev = _nvml_get_device()
    if not nvml or not dev:
        return None
    try:
        name = ctypes.create_string_buffer(96)
        drv = ctypes.create_string_buffer(80)
        temp = ctypes.c_uint(0)
        util = _NvmlUtil()
        mem = _NvmlMem()
        power = ctypes.c_uint(0)
        plim = ctypes.c_uint(0)
        with _nvml_lock:
            if nvml.nvmlDeviceGetMemoryInfo(dev, ctypes.byref(mem)) != 0:
                return None
            nvml.nvmlDeviceGetName(dev, name, 96)
            nvml.nvmlSystemGetDriverVersion(drv, 80)
            nvml.nvmlDeviceGetTemperature(dev, 0, ctypes.byref(temp))
            nvml.nvmlDeviceGetUtilizationRates(dev, ctypes.byref(util))
            nvml.nvmlDeviceGetPowerUsage(dev, ctypes.byref(power))
            nvml.nvmlDeviceGetPowerManagementLimit(dev, ctypes.byref(plim))
        mem_used_mb = int(mem.used // (1024 * 1024))
        mem_total_mb = int(mem.total // (1024 * 1024))
        return {
            "name": name.value.decode("utf-8", errors="ignore").strip(),
            "driver": drv.value.decode("utf-8", errors="ignore").strip(),
            "temp_c": int(temp.value),
            "util_pct": int(util.gpu),
            "vram_used_mb": mem_used_mb,
            "vram_total_mb": mem_total_mb,
            "vram_pct": round((mem.used / mem.total) * 100, 1) if mem.total else 0.0,
            "power_w": round(power.value / 1000.0, 1),
            "power_limit_w": round(plim.value / 1000.0, 1),
        }
    except Exception:
        return None


def _read_gpu_uncached() -> dict[str, Any] | None:
    nv = _read_gpu_nvml()
    if nv is not None:
        return nv
    rc, out, _ = run_cmd(
        [
            "nvidia-smi",
            "--query-gpu=name,driver_version,temperature.gpu,utilization.gpu,memory.used,memory.total,power.draw,power.limit",
            "--format=csv,noheader,nounits",
        ],
        timeout=5,
    )
    if rc != 0 or not out:
        return None
    parts = [p.strip() for p in out.splitlines()[0].split(",")]
    if len(parts) < 8:
        return None
    def to_num(val: str) -> float:
        try:
            return float(val)
        except ValueError:
            return 0.0
    mem_used = to_num(parts[4])
    mem_total = to_num(parts[5])
    return {
        "name": parts[0],
        "driver": parts[1],
        "temp_c": int(to_num(parts[2])),
        "util_pct": int(to_num(parts[3])),
        "vram_used_mb": int(mem_used),
        "vram_total_mb": int(mem_total),
        "vram_pct": round((mem_used / mem_total) * 100, 1) if mem_total else 0.0,
        "power_w": round(to_num(parts[6]), 1),
        "power_limit_w": round(to_num(parts[7]), 1),
    }


def read_gpu() -> dict[str, Any] | None:
    return get_cached("gpu_info", 1.8, _read_gpu_uncached)


def _parse_pmon_int(val: str) -> int:
    val = (val or "").strip()
    if not val or val == "-":
        return 0
    try:
        return int(float(val))
    except ValueError:
        return 0


def _read_gpu_processes_nvml() -> dict[int, dict[str, Any]] | None:
    global _nvml_last_ts
    nvml, dev = _nvml_get_device()
    if not nvml or not dev:
        return None
    result: dict[int, dict[str, Any]] = {}
    try:
        with _nvml_lock:
            for fn_name, gtype in (
                ("nvmlDeviceGetGraphicsRunningProcesses_v3", "G"),
                ("nvmlDeviceGetComputeRunningProcesses_v3", "C"),
            ):
                fn = getattr(nvml, fn_name, None)
                if fn is None:
                    continue
                cnt = ctypes.c_uint(0)
                fn(dev, ctypes.byref(cnt), None)
                if cnt.value <= 0:
                    continue
                cap = cnt.value + 16
                cnt = ctypes.c_uint(cap)
                arr = (_NvmlProc * cap)()
                if fn(dev, ctypes.byref(cnt), arr) != 0:
                    continue
                for i in range(cnt.value):
                    pid = int(arr[i].pid)
                    raw_mem = int(arr[i].usedGpuMemory)
                    fb = raw_mem // (1024 * 1024) if 0 < raw_mem < (1 << 60) else 0
                    prev = result.get(pid)
                    if prev:
                        prev["vram_mb"] += fb
                        if gtype not in prev["gpu_type"]:
                            prev["gpu_type"] += gtype
                    else:
                        result[pid] = {
                            "gpu_pct": 0,
                            "gpu_mem_pct": 0,
                            "vram_mb": fb,
                            "gpu_type": gtype,
                            "gpu_cmd": "",
                        }
            now_us = int(time.time() * 1_000_000)
            since_us = _nvml_last_ts if _nvml_last_ts and (now_us - _nvml_last_ts) < 10_000_000 else now_us - 5_000_000
            cap = 128
            for _ in range(3):
                cnt = ctypes.c_uint(cap)
                uarr = (_NvmlProcUtil * cap)()
                rc = nvml.nvmlDeviceGetProcessUtilization(
                    dev, uarr, ctypes.byref(cnt), ctypes.c_ulonglong(max(0, since_us))
                )
                if rc == 7 and cnt.value > cap:
                    cap = int(cnt.value) + 32
                    continue
                if rc == 0:
                    max_ts = since_us
                    for i in range(cnt.value):
                        pid = int(uarr[i].pid)
                        ts = int(uarr[i].timeStamp)
                        if ts > max_ts:
                            max_ts = ts
                        sm = int(uarr[i].smUtil)
                        mbw = int(uarr[i].memUtil)
                        entry = result.get(pid)
                        if entry:
                            entry["gpu_pct"] = max(entry["gpu_pct"], sm)
                            entry["gpu_mem_pct"] = max(entry["gpu_mem_pct"], mbw)
                        elif sm > 0 or mbw > 0:
                            result[pid] = {
                                "gpu_pct": sm,
                                "gpu_mem_pct": mbw,
                                "vram_mb": 0,
                                "gpu_type": "G",
                                "gpu_cmd": "",
                            }
                    _nvml_last_ts = max_ts
                break
        return result
    except Exception:
        return None


def get_gpu_processes() -> dict[int, dict[str, Any]]:
    def _load() -> dict[int, dict[str, Any]]:
        nv = _read_gpu_processes_nvml()
        if nv is not None:
            return nv
        result: dict[int, dict[str, Any]] = {}
        rc, out, _ = run_cmd(["nvidia-smi", "pmon", "-c", "1", "-s", "um"], timeout=5)
        if rc == 0 and out:
            for line in out.splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split()
                if len(parts) >= 11 and parts[1].isdigit():
                    pid = int(parts[1])
                    sm = _parse_pmon_int(parts[3])
                    mem_bw = _parse_pmon_int(parts[4])
                    fb = _parse_pmon_int(parts[9])
                    cmd = " ".join(parts[11:]) if len(parts) > 11 else ""
                    prev = result.get(pid)
                    if prev:
                        prev["gpu_pct"] = max(prev["gpu_pct"], sm)
                        prev["gpu_mem_pct"] = max(prev["gpu_mem_pct"], mem_bw)
                        prev["vram_mb"] += fb
                    else:
                        result[pid] = {
                            "gpu_pct": sm,
                            "gpu_mem_pct": mem_bw,
                            "vram_mb": fb,
                            "gpu_type": parts[2],
                            "gpu_cmd": cmd,
                        }
        return result
    return get_cached("gpu_procs", 1.8, _load)


def _enum_win_pids() -> list[tuple[int, str]]:
    """Fast native Win32 process list via Toolhelp32 (zero PowerShell overhead)."""
    if os.name != "nt":
        return []
    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", ctypes.wintypes.DWORD),
            ("cntUsage", ctypes.wintypes.DWORD),
            ("th32ProcessID", ctypes.wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", ctypes.wintypes.DWORD),
            ("cntThreads", ctypes.wintypes.DWORD),
            ("th32ParentProcessID", ctypes.wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", ctypes.wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    k32 = ctypes.windll.kernel32
    k32.CreateToolhelp32Snapshot.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.DWORD]
    k32.CreateToolhelp32Snapshot.restype = ctypes.wintypes.HANDLE
    k32.Process32FirstW.argtypes = [ctypes.wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32FirstW.restype = ctypes.wintypes.BOOL
    k32.Process32NextW.argtypes = [ctypes.wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32NextW.restype = ctypes.wintypes.BOOL
    k32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
    k32.CloseHandle.restype = ctypes.wintypes.BOOL

    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return []
    result: list[tuple[int, str]] = []
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if k32.Process32FirstW(snap, ctypes.byref(pe)):
            while True:
                pid = int(pe.th32ProcessID)
                if pid > 0:
                    exe = pe.szExeFile.removesuffix(".exe").removesuffix(".EXE")
                    result.append((pid, exe or f"pid-{pid}"))
                if not k32.Process32NextW(snap, ctypes.byref(pe)):
                    break
    finally:
        k32.CloseHandle(snap)
    return result


def _collect_all_processes() -> list[dict[str, Any]]:
    with _proc_lock:
        return _collect_all_processes_locked()


def _collect_all_processes_locked() -> list[dict[str, Any]]:
    if os.name != "nt":
        return []
    gpu_map = get_gpu_processes()
    mem = read_meminfo()
    total_mb = (mem["total"] / (1024 * 1024)) or 1.0
    ncpu = os.cpu_count() or 1
    now = time.time()

    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.wintypes.DWORD),
            ("PageFaultCount", ctypes.wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    class FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", ctypes.wintypes.DWORD), ("dwHighDateTime", ctypes.wintypes.DWORD)]

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    k32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi
    k32.OpenProcess.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.BOOL, ctypes.wintypes.DWORD]
    k32.OpenProcess.restype = ctypes.wintypes.HANDLE
    k32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
    k32.CloseHandle.restype = ctypes.wintypes.BOOL
    k32.GetProcessTimes.argtypes = [
        ctypes.wintypes.HANDLE,
        ctypes.POINTER(FILETIME),
        ctypes.POINTER(FILETIME),
        ctypes.POINTER(FILETIME),
        ctypes.POINTER(FILETIME),
    ]
    k32.GetProcessTimes.restype = ctypes.wintypes.BOOL
    psapi.GetProcessMemoryInfo.argtypes = [
        ctypes.wintypes.HANDLE,
        ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
        ctypes.wintypes.DWORD,
    ]
    psapi.GetProcessMemoryInfo.restype = ctypes.wintypes.BOOL

    rows: list[dict[str, Any]] = []
    seen_pids: set[int] = set()
    alive_pids: set[int] = set()
    ft_to_sec = lambda ft: ((ft.dwHighDateTime << 32) | ft.dwLowDateTime) / 10_000_000.0

    for pid, name in _enum_win_pids():
        alive_pids.add(pid)
        rss_mb = 0.0
        cpu_pct = 0.0
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if h:
            try:
                pmc = PROCESS_MEMORY_COUNTERS()
                pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
                if psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                    rss_mb = round(pmc.WorkingSetSize / (1024 * 1024), 1)
                ct, et, kt, ut = FILETIME(), FILETIME(), FILETIME(), FILETIME()
                if k32.GetProcessTimes(h, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)):
                    cpu_s = ft_to_sec(kt) + ft_to_sec(ut)
                    prev = _prev_proc_cpu.get(pid)
                    if prev is not None:
                        dt = now - prev[1]
                        if dt > 0.2 and cpu_s >= prev[0]:
                            cpu_pct = round(max(0.0, min(100.0, ((cpu_s - prev[0]) / dt) * 100.0 / ncpu)), 1)
                    _prev_proc_cpu[pid] = (cpu_s, now)
            finally:
                k32.CloseHandle(h)

        mem_pct = round((rss_mb / total_mb) * 100, 1)
        g = gpu_map.get(pid)
        seen_pids.add(pid)
        rows.append(
            {
                "pid": pid,
                "name": name,
                "mem_pct": mem_pct,
                "cpu_pct": cpu_pct,
                "rss_mb": rss_mb,
                "gpu_pct": g["gpu_pct"] if g else 0,
                "gpu_mem_pct": g["gpu_mem_pct"] if g else 0,
                "vram_mb": g["vram_mb"] if g else 0,
                "gpu_type": g["gpu_type"] if g else "",
            }
        )

    # Prune exited PIDs so _prev_proc_cpu never leaks memory
    if len(_prev_proc_cpu) > len(alive_pids) + 64:
        for stale in list(_prev_proc_cpu.keys()):
            if stale not in alive_pids:
                _prev_proc_cpu.pop(stale, None)

    for pid, g in gpu_map.items():
        if pid not in seen_pids and (g["gpu_pct"] > 0 or g["vram_mb"] > 0):
            rows.append(
                {
                    "pid": pid,
                    "name": g.get("gpu_cmd") or f"pid-{pid}",
                    "mem_pct": 0.0,
                    "cpu_pct": 0.0,
                    "rss_mb": 0.0,
                    "gpu_pct": g["gpu_pct"],
                    "gpu_mem_pct": g["gpu_mem_pct"],
                    "vram_mb": g["vram_mb"],
                    "gpu_type": g["gpu_type"],
                }
            )
    return rows


def get_all_disks() -> list[dict[str, Any]]:
    disks: list[dict[str, Any]] = []
    if os.name == "nt":
        bitmask = ctypes.windll.kernel32.GetLogicalDrives()
        for i, letter in enumerate(string.ascii_uppercase):
            if bitmask & (1 << i):
                root = f"{letter}:\\"
                try:
                    dtype = ctypes.windll.kernel32.GetDriveTypeW(root)
                    if dtype != 3:  # fixed local disks only
                        continue
                    du = shutil.disk_usage(root)
                    if du.total > 0:
                        disks.append(
                            {
                                "id": root,
                                "name": f"Local Disk ({letter}:)",
                                "mount": root,
                                "model": "",
                                "kind": "Disk",
                                "fstype": "NTFS",
                                "total": du.total,
                                "used": du.used,
                                "free": du.free,
                                "used_pct": round((du.used / du.total) * 100, 1),
                            }
                        )
                except OSError:
                    continue
    if not disks:
        disks.append({"id": "C:\\", "name": "Local Disk (C:)", "mount": "C:\\", "model": "", "kind": "Disk", "fstype": "", "total": 0, "used": 0, "free": 0, "used_pct": 0.0})
    return disks


def get_os_summary() -> dict[str, str]:
    return {
        "os": platform.platform(),
        "kernel": platform.version(),
        "hostname": socket.gethostname(),
    }


def get_secure_boot_state() -> str:
    if winreg is not None:
        val = _read_reg_dword(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\SecureBoot\State",
            "UEFISecureBootEnabled",
        )
        if val is not None:
            return "Enabled" if val == 1 else "Disabled"
    rc, out, _ = run_ps("try { if (Confirm-SecureBootUEFI) { 'Enabled' } else { 'Disabled' } } catch { 'Unknown' }", timeout=6)
    return out.strip() if rc == 0 and out else "Unknown"


def _list_power_schemes() -> list[tuple[str, str, bool]]:
    rc, out, _ = run_cmd(["powercfg", "/list"], timeout=5)
    schemes: list[tuple[str, str, bool]] = []
    if rc == 0 and out:
        for line in out.splitlines():
            m = re.search(r"([0-9a-fA-F\-]{36})\s+\(([^)]+)\)\s*(\*)?", line)
            if m:
                schemes.append((m.group(1).lower(), m.group(2).strip(), bool(m.group(3))))
    return schemes


class _SystemPowerStatus(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", ctypes.c_ulong),
        ("BatteryFullLifeTime", ctypes.c_ulong),
    ]


def _is_laptop_win() -> bool:
    """Return True if Windows reports a system battery (laptop), False on desktop."""
    try:
        sps = _SystemPowerStatus()
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(sps)):
            # 128 (0x80) = no system battery; 255 = unknown
            if sps.BatteryFlag == 255:
                return False
            return (sps.BatteryFlag & 128) == 0
    except Exception:
        pass
    return False


def _resolve_power_plan_guid(requested_id: str, allow_create_ultimate: bool = True) -> str:
    req = requested_id.lower()
    schemes = _list_power_schemes()
    for guid, _, _ in schemes:
        if guid == req:
            return guid
    want = next((p["name"].lower() for p in ALLOWED_POWER_PROFILES if p["id"].lower() == req), "")
    if want:
        for guid, name, _ in schemes:
            if name.lower() == want or want in name.lower():
                return guid
    # Ultimate Performance is a hidden template on Windows until duplicated.
    # Add and activate it automatically on desktops, never on laptops, and NEVER fall back to High Performance.
    if req == "e9a42b02-d5df-448d-aa00-03f14749eb61":
        if not allow_create_ultimate or _is_laptop_win():
            return ""
        rc, out, _ = run_cmd(["powercfg", "-duplicatescheme", req], timeout=8)
        if rc == 0 and out:
            m = re.search(r"([0-9a-fA-F\-]{36})", out)
            if m:
                return m.group(1).lower()
        return ""
    return req


def get_active_power_profile() -> str:
    schemes = _list_power_schemes()
    active = next((s for s in schemes if s[2]), None)
    if active:
        aguid, aname, _ = active
        for p in ALLOWED_POWER_PROFILES:
            if p["id"].lower() == aguid:
                return p["id"]
        low = aname.lower()
        for p in ALLOWED_POWER_PROFILES:
            if p["name"].lower() == low or p["name"].lower() in low:
                return p["id"]
        return aguid
    rc, out, _ = run_cmd(["powercfg", "/getactivescheme"], timeout=5)
    if rc == 0 and out:
        m = re.search(r"([0-9a-fA-F\-]{36})", out)
        if m:
            return m.group(1).lower()
    return "unknown"


def get_active_ports() -> list[dict[str, Any]]:
    pid_names = {pid: name for pid, name in _enum_win_pids()}
    rc, out, _ = run_cmd(["netstat", "-ano", "-p", "tcp"], timeout=8)
    items: list[dict[str, Any]] = []
    seen: set[tuple[int, int]] = set()
    if rc == 0 and out:
        for line in out.splitlines():
            parts = line.split()
            if len(parts) < 5 or parts[0].upper() != "TCP":
                continue
            local_addr, state, pid_s = parts[1], parts[3].upper(), parts[4]
            if state != "LISTENING" or not pid_s.isdigit():
                continue
            if ":" not in local_addr:
                continue
            port_s = local_addr.rsplit(":", 1)[1]
            if not port_s.isdigit():
                continue
            port = int(port_s)
            pid = int(pid_s)
            if (port, pid) in seen:
                continue
            seen.add((port, pid))
            name = pid_names.get(pid, f"pid-{pid}")
            items.append({
                "port": port,
                "proto": "TCP",
                "state": state,
                "address": local_addr,
                "pid": pid,
                "name": name,
                "can_stop": not _is_protected_process(pid, name),
            })
    items.sort(key=lambda x: x["port"])
    return items[:150]


def _read_cpu_telemetry_win_uncached() -> dict[str, Any]:
    name = "CPU"
    if winreg is not None:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0", 0, winreg.KEY_READ) as k:
                raw_name = str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
                name = re.sub(r"\s+", " ", raw_name.replace("(R)", "").replace("(TM)", "").replace(" CPU", "")).strip() or name
        except OSError:
            pass
    threads = os.cpu_count() or 1
    cores = threads
    cur_ghz: float | None = None
    max_ghz: float | None = None
    temp_c: int | None = None
    if os.name == "nt":
        ps_cpu = (
            "$p = Get-CimInstance Win32_Processor -ErrorAction SilentlyContinue | Select-Object -First 1; "
            "$t = $null; "
            "try { "
            "  $z = Get-CimInstance -Namespace root/WMI -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction SilentlyContinue | Select-Object -First 1; "
            "  if ($z -and $z.CurrentTemperature -gt 2732) { $t = [math]::Round(($z.CurrentTemperature - 2732) / 10, 0) } "
            "} catch {} "
            "if ($p) { [PSCustomObject]@{ name=$p.Name; cores=$p.NumberOfCores; threads=$p.NumberOfLogicalProcessors; cur=$p.CurrentClockSpeed; max=$p.MaxClockSpeed; temp=$t } | ConvertTo-Json -Compress }"
        )
        rc, out, _ = run_ps(ps_cpu, timeout=6)
        if rc == 0 and out:
            try:
                d = json.loads(out)
                if d.get("name"):
                    name = re.sub(r"\s+", " ", str(d["name"]).replace("(R)", "").replace("(TM)", "").replace(" CPU", "")).strip() or name
                if isinstance(d.get("cores"), (int, float)) and int(d["cores"]) > 0:
                    cores = int(d["cores"])
                if isinstance(d.get("threads"), (int, float)) and int(d["threads"]) > 0:
                    threads = int(d["threads"])
                if isinstance(d.get("cur"), (int, float)) and int(d["cur"]) > 0:
                    cur_ghz = round(float(d["cur"]) / 1000.0, 2)
                if isinstance(d.get("max"), (int, float)) and int(d["max"]) > 0:
                    max_ghz = round(float(d["max"]) / 1000.0, 2)
                if isinstance(d.get("temp"), (int, float)) and 0 < int(d["temp"]) < 120:
                    temp_c = int(d["temp"])
            except Exception:
                pass
    return {
        "name": name,
        "cores": cores,
        "threads": threads,
        "cur_ghz": cur_ghz,
        "max_ghz": max_ghz,
        "temp_c": temp_c,
        "governor": "",
    }


def get_stats() -> dict[str, Any]:
    disks = get_cached("disks", 5.0, get_all_disks)
    all_procs = get_cached("all_procs", 1.8, _collect_all_processes)
    apps = _group_win_processes_into_apps(all_procs)
    top_mem = sorted(apps, key=lambda r: r["rss_mb"], reverse=True)[:10]
    top_cpu = sorted(apps, key=lambda r: (r["cpu_pct"], r["rss_mb"]), reverse=True)[:10]
    top_gpu = sorted(
        [r for r in apps if r["gpu_pct"] > 0 or r["vram_mb"] > 0],
        key=lambda r: (r["gpu_pct"], r["vram_mb"], r["gpu_mem_pct"]),
        reverse=True,
    )[:10]
    cpu_pct = read_cpu_pct()
    return {
        "platform": "windows",
        "auto_game_mode_active": _auto_gm_state["active"],
        "auto_game_mode_app": _auto_gm_state["app"],
        "is_laptop": _is_laptop_win(),
        "cpu_pct": cpu_pct,
        "cpu": get_cached("cpu_telemetry", 15.0, _read_cpu_telemetry_win_uncached),
        "load_avg": [cpu_pct, 0.0, 0.0],
        "cpu_cores": os.cpu_count() or 1,
        "memory": read_meminfo(),
        "disk": disks[0],
        "disks": disks,
        "uptime": read_uptime(),
        "gpu": read_gpu(),
        "power_profile": get_cached("power_profile", 4.0, get_active_power_profile),
        "secure_boot": get_cached("secure_boot", 30.0, get_secure_boot_state),
        "system": get_cached("os_summary", 60.0, get_os_summary),
        "top_processes": top_mem,
        "top_cpu": top_cpu,
        "top_gpu": top_gpu,
        "total_procs": len(all_procs),
        "total_apps": len(apps),
    }


_WIN_PROTECTED_NAMES = {
    "system", "idle", "system idle process", "csrss", "wininit",
    "services", "lsass", "smss", "winlogon", "dwm", "registry", "memory compression",
    "svchost", "explorer", "spoolsv", "dashost",
    "bonjohr optimizer", "msedgewebview2",
}


def _is_protected_process(pid: int, name: str, cmdline: str = "") -> bool:
    if pid <= 4 or pid == os.getpid():
        return True
    low_name = (name or "").strip().lower().removesuffix(".exe")
    low_cmd = (cmdline or "").lower()
    if low_name in _WIN_PROTECTED_NAMES:
        return True
    if "bonjohr-optimizer" in low_cmd or "bonjohroptimizer" in low_cmd or "bonjohr optimizer" in low_cmd or "bonjohr-profile" in low_cmd or "app_win.py" in low_cmd:
        return True
    if "digitalzen" in low_name or "digitalzen" in low_cmd:
        return True
    return False


def _query_process_image_path(pid: int) -> str:
    if os.name != "nt":
        return ""
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.BOOL, ctypes.wintypes.DWORD]
    k32.OpenProcess.restype = ctypes.wintypes.HANDLE
    k32.QueryFullProcessImageNameW.argtypes = [ctypes.wintypes.HANDLE, ctypes.wintypes.DWORD, ctypes.c_wchar_p, ctypes.POINTER(ctypes.wintypes.DWORD)]
    k32.QueryFullProcessImageNameW.restype = ctypes.wintypes.BOOL
    k32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf_len = ctypes.wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(buf_len)):
            return buf.value
    finally:
        k32.CloseHandle(h)
    return ""


def force_stop_process(pid: int, force: bool = True) -> tuple[bool, int, str]:
    if not isinstance(pid, int) or pid <= 4:
        return False, 400, "Invalid PID."
    img = _query_process_image_path(pid)
    name = Path(img).name if img else ""
    if not name:
        for p, n in _enum_win_pids():
            if p == pid:
                name = n
                break
    if _is_protected_process(pid, name, img):
        return False, 403, "This process cannot be stopped."
    args = ["taskkill", "/PID", str(pid)]
    if force:
        args.append("/F")
    rc2, out2, err2 = run_cmd(args, timeout=10)
    if rc2 == 0:
        return True, 200, out2 or f"Stopped PID {pid}."
    return False, 400, err2 or out2 or f"Failed to stop PID {pid}."


_WIN_APP_NAME_MAP = {
    "chrome": "Google Chrome",
    "msedge": "Microsoft Edge",
    "brave": "Brave",
    "firefox": "Firefox",
    "opera": "Opera",
    "vivaldi": "Vivaldi",
    "discord": "Discord",
    "discordcanary": "Discord Canary",
    "discordptb": "Discord PTB",
    "steam": "Steam",
    "steamwebhelper": "Steam",
    "spotify": "Spotify",
    "code": "VS Code",
    "obs64": "OBS Studio",
    "vlc": "VLC",
    "telegram": "Telegram",
    "whatsapp": "WhatsApp",
    "epicgameslauncher": "Epic Games",
    "riotclientservices": "Riot Client",
    "battle.net": "Battle.net",
    "anydesk": "AnyDesk",
    "blender": "Blender",
    "qbittorrent": "qBittorrent",
    "notepad": "Notepad",
    "windowsterminal": "Windows Terminal",
}

_WIN_NON_APP_SKIP = {
    "system", "idle", "system idle process", "svchost", "conhost", "csrss",
    "wininit", "services", "lsass", "smss", "winlogon", "dwm", "registry",
    "memory compression", "runtimebroker", "searchhost", "fontdrvhost",
    "sihost", "ctfmon", "smartscreen", "taskhostw", "dllhost", "wmiprvse",
    "spoolsv", "explorer", "shellexperiencehost", "startmenuexperiencehost",
    "textinputhost", "widgetservice", "applicationframehost", "audiodg",
    "python", "pythonw", "powershell", "cmd", "digitalzen", "bonjohr optimizer", "msedgewebview2",
}


def _is_game_process_win(pid: int, raw_name: str, user_skip: set[str], user_extra: set[str]) -> bool:
    """Return True if a Windows process looks like a running game (reuses Auto Game Mode rules)."""
    nlow = (raw_name or "").lower()
    if not nlow.endswith(".exe"):
        nlow_exe = f"{nlow}.exe"
    else:
        nlow_exe = nlow
    if "bonjohr" in nlow_exe or "digitalzen" in nlow_exe:
        return False
    if any(x in nlow_exe for x in user_skip):
        return False
    if user_extra and any(x in nlow_exe for x in user_extra):
        return True
    if nlow_exe in _AUTO_GM_SKIP_WIN_EXE:
        return False
    if any(k in nlow_exe for k in ("setup", "unins", "crash", "updater", "wallpaper")):
        return False
    exe_path = _win_process_exe_path(pid)
    if not exe_path:
        return False
    plow = exe_path.lower()
    if "wallpaper_engine" in plow:
        return False
    return any(gd in plow for gd in _AUTO_GM_GAME_DIRS)


def _group_win_processes_into_apps(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    s = _app_settings.get()
    user_skip = {str(x).strip().lower() for x in (s.get("auto_game_skip_apps") or []) if str(x).strip()}
    user_extra = {str(x).strip().lower() for x in (s.get("auto_game_extra_apps") or []) if str(x).strip()}
    active_game_low = str(_auto_gm_state.get("app") or "").strip().lower()
    for r in rows:
        raw = str(r["name"] or "").strip()
        low = raw.lower().removesuffix(".exe")
        if "digitalzen" in low or low in _WIN_NON_APP_SKIP:
            continue
        app_name = _WIN_APP_NAME_MAP.get(low)
        if not app_name:
            if r["rss_mb"] >= 40 or r["gpu_pct"] > 0 or r["vram_mb"] > 0:
                app_name = raw
            else:
                continue
        can_stop = not _is_protected_process(r["pid"], raw)
        is_game = _is_game_process_win(r["pid"], raw, user_skip, user_extra) or (
            bool(active_game_low) and low == active_game_low
        )
        g = groups.get(app_name)
        if not g:
            groups[app_name] = {
                "pid": r["pid"],
                "pids": [r["pid"]],
                "proc_count": 1,
                "name": app_name,
                "cpu_pct": float(r["cpu_pct"]),
                "rss_mb": float(r["rss_mb"]),
                "mem_pct": float(r["mem_pct"]),
                "gpu_pct": int(r["gpu_pct"]),
                "gpu_mem_pct": int(r["gpu_mem_pct"]),
                "vram_mb": int(r["vram_mb"]),
                "gpu_type": r["gpu_type"],
                "can_stop": can_stop,
                "is_game": is_game,
            }
        else:
            g["pids"].append(r["pid"])
            g["proc_count"] += 1
            g["cpu_pct"] = round(g["cpu_pct"] + float(r["cpu_pct"]), 1)
            g["rss_mb"] = round(g["rss_mb"] + float(r["rss_mb"]), 1)
            g["mem_pct"] = round(g["mem_pct"] + float(r["mem_pct"]), 1)
            g["gpu_pct"] = min(100, g["gpu_pct"] + int(r["gpu_pct"]))
            g["gpu_mem_pct"] = min(100, max(g["gpu_mem_pct"], int(r["gpu_mem_pct"])))
            g["vram_mb"] += int(r["vram_mb"])
            if r["gpu_type"] and not g["gpu_type"]:
                g["gpu_type"] = r["gpu_type"]
            if not can_stop:
                g["can_stop"] = False
            if is_game:
                g["is_game"] = True
    apps = list(groups.values())
    apps.sort(key=lambda a: (a["cpu_pct"], a["gpu_pct"], a["rss_mb"]), reverse=True)
    return apps


def force_stop_processes(pids: list[int], force: bool = True, label: str = "") -> tuple[bool, int, str]:
    clean = sorted({int(p) for p in pids if isinstance(p, int) and p > 4})
    if not clean:
        return False, 400, "No valid PIDs provided."
    stopped = 0
    for pid in clean:
        ok, code, _ = force_stop_process(pid, force=force)
        if code == 403:
            return False, 403, "This app cannot be stopped."
        if ok:
            stopped += 1
    if stopped == 0:
        return False, 404, f"{label or 'App'} already exited."
    noun = "process" if stopped == 1 else "processes"
    return True, 200, f"Force stopped {label or 'app'} ({stopped} {noun})."


def get_task_manager() -> dict[str, Any]:
    rows = [dict(r) for r in get_cached("all_procs", 1.5, _collect_all_processes)]
    for r in rows:
        r["can_stop"] = not _is_protected_process(r["pid"], r["name"])
    apps = _group_win_processes_into_apps(rows)
    gpu_rows = [r for r in rows if r["gpu_pct"] > 0 or r["vram_mb"] > 0]
    gpu_apps = [a for a in apps if a["gpu_pct"] > 0 or a["vram_mb"] > 0]
    gpu = read_gpu()
    mem = read_meminfo()
    by_cpu = sorted(rows, key=lambda r: (r["cpu_pct"], r["gpu_pct"], r["rss_mb"]), reverse=True)
    by_mem = sorted(rows, key=lambda r: r["rss_mb"], reverse=True)
    keep_pids: set[int] = set()
    selected: list[dict[str, Any]] = []
    for bucket in (gpu_rows, by_cpu[:90], by_mem[:70]):
        for r in bucket:
            if r["pid"] not in keep_pids:
                keep_pids.add(r["pid"])
                selected.append(r)
    selected.sort(key=lambda r: (r["cpu_pct"], r["gpu_pct"], r["rss_mb"]), reverse=True)
    return {
        "apps": apps,
        "processes": selected,
        "summary": {
            "total_apps": len(apps),
            "gpu_apps": len(gpu_apps),
            "total_procs": len(rows),
            "gpu_procs": len(gpu_rows),
            "mem_used_pct": mem["used_pct"],
            "mem_used": mem["used"],
            "mem_total": mem["total"],
            "gpu_util_pct": gpu["util_pct"] if gpu else 0,
            "gpu_vram_used_mb": gpu["vram_used_mb"] if gpu else 0,
            "gpu_vram_total_mb": gpu["vram_total_mb"] if gpu else 0,
            "gpu_name": gpu["name"] if gpu else "",
        },
    }


def _read_reg_dword(root, path: str, value: str) -> int | None:
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_READ) as k:
            v, _ = winreg.QueryValueEx(k, value)
            return int(v)
    except OSError:
        return None


def _get_health_uncached() -> dict[str, Any]:
    is_admin = False
    if os.name == "nt":
        try:
            is_admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            pass
    shader = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam" / "steamapps" / "shadercache"
    dx_shader = LOCALAPPDATA / "D3DSCache"
    steam_bytes = dir_size(shader)
    dx_bytes = dir_size(dx_shader)
    ver_out = platform.platform()
    def_status = "Unknown"
    def_detail = "Windows Defender status unavailable"
    if winreg is not None:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", 0, winreg.KEY_READ) as k:
                pname = str(winreg.QueryValueEx(k, "ProductName")[0])
                try:
                    dver = str(winreg.QueryValueEx(k, "DisplayVersion")[0])
                except OSError:
                    dver = ""
                build = str(winreg.QueryValueEx(k, "CurrentBuild")[0])
                try:
                    ubr = str(winreg.QueryValueEx(k, "UBR")[0])
                except OSError:
                    ubr = ""
                if build.isdigit() and int(build) >= 22000:
                    pname = pname.replace("Windows 10", "Windows 11")
                ver_out = f"{pname} {dver} (Build {build}.{ubr})".strip()
        except OSError:
            pass
        gm_val = _read_reg_dword(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\GameBar", "AutoGameModeEnabled")
        game_mode = "Disabled" if gm_val == 0 else "Enabled"
        hags_val = _read_reg_dword(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "HwSchMode")
        hags = "Enabled" if hags_val == 2 else ("Disabled" if hags_val == 1 else "Default")
    else:
        game_mode = "Unknown"
        hags = "Unknown"
    rc2, def_out, _ = run_ps("try { $s = Get-MpComputerStatus; \"RealTimeProtection: $($s.RealTimeProtectionEnabled)`nSignaturesUpdated: $($s.AntivirusSignatureLastUpdated)\" } catch { 'Windows Defender status unavailable' }", timeout=8)
    if rc2 == 0 and def_out:
        def_detail = def_out
        if "RealTimeProtection: True" in def_out:
            def_status = "Enabled"
        elif "RealTimeProtection: False" in def_out:
            def_status = "Disabled"
    return {
        "rpm_ostree": ver_out,
        "failed_services": f"Running as Admin: {'Yes' if is_admin else 'No'}\nGame Mode: {game_mode}\nGPU Scheduling (HAGS): {hags}\n{def_detail}".strip(),
        "secure_boot": get_cached("secure_boot", 30.0, get_secure_boot_state),
        "ublue_mok_enrolled": is_admin,
        "is_admin": is_admin,
        "swappiness": def_status,
        "dirty_ratio": game_mode,
        "vfs_cache_pressure": hags,
        "thp": "Windows",
        "steam_shader_bytes": steam_bytes + dx_bytes,
        "steam_shader_human": format_bytes(steam_bytes + dx_bytes),
    }


def get_health() -> dict[str, Any]:
    return get_cached("win_health", 30.0, _get_health_uncached)


def _ps_quote(val: str) -> str:
    return "'" + str(val).replace("'", "''") + "'"


def _get_antivirus_status_uncached() -> dict[str, Any]:
    is_admin = False
    if os.name == "nt":
        try:
            is_admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            pass
    base: dict[str, Any] = {
        "available": False,
        "realtime_enabled": None,
        "am_enabled": None,
        "av_enabled": None,
        "sig_version": "",
        "sig_updated": "",
        "sig_age_days": None,
        "last_quick_scan": "",
        "last_full_scan": "",
        "engine_version": "",
        "active_threats": 0,
        "threats": [],
        "is_admin": is_admin,
        "error": "",
    }
    if os.name != "nt":
        base["error"] = "Windows Defender is only available on Windows."
        return base
    ps_script = (
        "$ErrorActionPreference = 'Stop'; "
        "try { "
        "$s = Get-MpComputerStatus; "
        "$sigDate = if ($s.AntivirusSignatureLastUpdated) { $s.AntivirusSignatureLastUpdated.ToString('yyyy-MM-dd HH:mm') } else { '' }; "
        "$qDate = if ($s.QuickScanEndTime) { $s.QuickScanEndTime.ToString('yyyy-MM-dd HH:mm') } else { '' }; "
        "$fDate = if ($s.FullScanEndTime) { $s.FullScanEndTime.ToString('yyyy-MM-dd HH:mm') } else { '' }; "
        "$threatMap = @{}; "
        "$activeCount = 0; "
        "try { "
        "  foreach ($th in @(Get-MpThreat -ErrorAction SilentlyContinue)) { "
        "    if ($th -and $th.ThreatID) { $threatMap[[string]$th.ThreatID] = $th } "
        "    if ($th -and $th.IsActive) { $activeCount++ } "
        "  } "
        "} catch {} "
        "$items = @(); "
        "try { "
        "  $dets = @(Get-MpThreatDetection -ErrorAction SilentlyContinue | Sort-Object InitialDetectionTime -Descending | Select-Object -First 10); "
        "  foreach ($d in $dets) { "
        "    $th = $threatMap[[string]$d.ThreatID]; "
        "    $tName = if ($th -and $th.ThreatName) { [string]$th.ThreatName } else { \"Threat #$($d.ThreatID)\" }; "
        "    $sevId = if ($th) { [int]$th.SeverityID } else { 0 }; "
        "    $sev = switch ($sevId) { 5 { 'Severe' } 4 { 'High' } 2 { 'Moderate' } 1 { 'Low' } default { 'Unknown' } }; "
        "    $isAct = if ($th) { [bool]$th.IsActive } else { -not [bool]$d.ActionSuccess }; "
        "    $res = if ($d.Resources) { [string]($d.Resources -join ', ') } else { '' }; "
        "    $dt = if ($d.InitialDetectionTime) { $d.InitialDetectionTime.ToString('yyyy-MM-dd HH:mm') } else { '' }; "
        "    $act = if ($d.ActionSuccess) { 'Mitigated' } else { 'Action Needed' }; "
        "    $items += [PSCustomObject]@{ name=$tName; severity=$sev; action=$act; time=$dt; path=$res; active=$isAct }; "
        "  } "
        "} catch {} "
        "$out = [PSCustomObject]@{ "
        "  available=$true; "
        "  realtime_enabled=[bool]$s.RealTimeProtectionEnabled; "
        "  am_enabled=[bool]$s.AMServiceEnabled; "
        "  av_enabled=[bool]$s.AntivirusEnabled; "
        "  sig_version=[string]$s.AntivirusSignatureVersion; "
        "  sig_updated=$sigDate; "
        "  sig_age_days=if ($s.AntivirusSignatureAge -ne $null -and $s.AntivirusSignatureAge -lt 10000) { [int]$s.AntivirusSignatureAge } else { $null }; "
        "  last_quick_scan=$qDate; "
        "  last_full_scan=$fDate; "
        "  engine_version=[string]$s.AMEngineVersion; "
        "  active_threats=[int]$activeCount; "
        "  threats=@($items) "
        "}; "
        "$out | ConvertTo-Json -Depth 4 -Compress "
        "} catch { "
        "[PSCustomObject]@{ available=$false; error=$_.Exception.Message } | ConvertTo-Json -Compress "
        "}"
    )
    rc, out, err = run_ps(ps_script, timeout=15)
    if rc == 0 and out:
        try:
            data = json.loads(out)
            if isinstance(data, dict):
                base.update(data)
                if not isinstance(base.get("threats"), list):
                    base["threats"] = []
                base["is_admin"] = is_admin
                return base
        except Exception:
            pass
    base["error"] = (err or out or "Windows Defender status unavailable").strip()
    return base


def get_antivirus_status(force: bool = False) -> dict[str, Any]:
    if force:
        invalidate_cached("win_av_status")
    return get_cached("win_av_status", 30.0, _get_antivirus_status_uncached)


def execute_av_scan_job(job_id: str, scan_type: str, custom_path: str = "") -> None:
    if os.name != "nt":
        append_job_log(job_id, "Windows Defender scans are only supported on Windows.")
        finish_job(job_id, "error", {"error": "unsupported"})
        return
    if scan_type == "custom":
        target = Path(custom_path.strip()).expanduser() if custom_path.strip() else None
        if not target or not target.exists():
            append_job_log(job_id, f"Invalid scan path: {custom_path!r}")
            finish_job(job_id, "error", {"error": "invalid_path"})
            return
        ps_cmd = f"Start-MpScan -ScanType CustomScan -ScanPath {_ps_quote(str(target))}"
        append_job_log(job_id, f"Starting Windows Defender Custom Scan on: {target}")
        timeout = 900
    elif scan_type == "full":
        ps_cmd = "Start-MpScan -ScanType FullScan"
        append_job_log(job_id, "Starting Windows Defender Full Scan (this can take a long time)...")
        timeout = 3600
    else:
        scan_type = "quick"
        ps_cmd = "Start-MpScan -ScanType QuickScan"
        append_job_log(job_id, "Starting Windows Defender Quick Scan...")
        timeout = 600
    rc = run_cmd_streaming(
        job_id,
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd],
        timeout=timeout,
    )
    invalidate_cached("win_av_status", "win_health")
    status = get_antivirus_status(force=True)
    threats = int(status.get("active_threats") or 0)
    if rc == 0:
        if threats > 0:
            append_job_log(job_id, f"\nScan finished — WARNING: {threats} active threat(s) detected!")
        else:
            append_job_log(job_id, "\nScan finished — no active threats found.")
        finish_job(job_id, "done", {"scan_type": scan_type, "active_threats": threats})
    else:
        append_job_log(job_id, f"\nScan exited with code {rc}.")
        finish_job(job_id, "error", {"exit_code": rc, "active_threats": threats})


def execute_av_update_job(job_id: str) -> None:
    if os.name != "nt":
        append_job_log(job_id, "Windows Defender updates are only supported on Windows.")
        finish_job(job_id, "error", {"error": "unsupported"})
        return
    append_job_log(job_id, "Updating Windows Defender threat definitions...")
    rc = run_cmd_streaming(
        job_id,
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", "Update-MpSignature"],
        timeout=180,
    )
    invalidate_cached("win_av_status", "win_health")
    if rc == 0:
        st = get_antivirus_status(force=True)
        append_job_log(job_id, f"\nDefinitions updated (v{st.get('sig_version') or '?'}, {st.get('sig_updated') or 'just now'}).")
        finish_job(job_id, "done", {"sig_version": st.get("sig_version", ""), "sig_updated": st.get("sig_updated", "")})
    else:
        append_job_log(job_id, f"\nDefinition update failed (exit code {rc}).")
        finish_job(job_id, "error", {"exit_code": rc})


def execute_av_enable_rtp_job(job_id: str) -> None:
    if os.name != "nt":
        append_job_log(job_id, "Windows Defender is only supported on Windows.")
        finish_job(job_id, "error", {"error": "unsupported"})
        return
    append_job_log(job_id, "Enabling Windows Defender Real-Time Protection...")
    rc = run_cmd_streaming(
        job_id,
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", "Set-MpPreference -DisableRealtimeMonitoring $false"],
        timeout=30,
    )
    invalidate_cached("win_av_status", "win_health")
    if rc == 0:
        append_job_log(job_id, "\nReal-Time Protection enabled.")
        finish_job(job_id, "done", {"realtime_enabled": True})
    else:
        append_job_log(job_id, "\nCould not enable Real-Time Protection. Try running Bonjohr Optimizer as Administrator or enable it in Windows Security.")
        finish_job(job_id, "error", {"exit_code": rc})


def find_browser_cookie_files() -> tuple[list[tuple[str, Path]], list[str]]:
    chromium_roots = [
        ("Google Chrome", LOCALAPPDATA / "Google/Chrome/User Data"),
        ("Microsoft Edge", LOCALAPPDATA / "Microsoft/Edge/User Data"),
        ("Brave", LOCALAPPDATA / "BraveSoftware/Brave-Browser/User Data"),
        ("Chromium", LOCALAPPDATA / "Chromium/User Data"),
        ("Vivaldi", LOCALAPPDATA / "Vivaldi/User Data"),
        ("Opera", APPDATA / "Opera Software/Opera Stable"),
    ]
    firefox_roots = [("Firefox", APPDATA / "Mozilla/Firefox/Profiles")]
    found: list[tuple[str, Path]] = []
    browsers_seen: list[str] = []

    for label, root in chromium_roots:
        if not root.is_dir():
            continue
        matched = False
        candidates = [root] + [e for e in root.iterdir() if e.is_dir() and (e.name == "Default" or e.name == "Guest Profile" or e.name.startswith("Profile "))]
        for entry in candidates:
            for rel in ("Cookies", "Cookies-journal", "Network/Cookies", "Network/Cookies-journal"):
                fp = entry / rel
                if fp.is_file() and not fp.is_symlink():
                    resolved = fp.resolve()
                    if "bonjohr-profile" not in str(resolved).lower() and "bonjohroptimizer" not in str(resolved).lower():
                        found.append((label, resolved))
                        matched = True
        if matched and label not in browsers_seen:
            browsers_seen.append(label)

    for label, root in firefox_roots:
        if not root.is_dir():
            continue
        matched = False
        for entry in root.iterdir():
            if not entry.is_dir():
                continue
            for rel in ("cookies.sqlite", "cookies.sqlite-wal", "cookies.sqlite-shm"):
                fp = entry / rel
                if fp.is_file() and not fp.is_symlink():
                    found.append((label, fp.resolve()))
                    matched = True
        if matched and label not in browsers_seen:
            browsers_seen.append(label)
    return found, browsers_seen


def _clear_system_temp_dir(path: Path) -> tuple[int, int]:
    """Safely clear contents of C:\\Windows\\Temp or C:\\Windows\\Prefetch (skips locked/denied entries)."""
    win_root = Path(os.environ.get("WINDIR", r"C:\Windows")).resolve()
    allowed = {(win_root / "Temp").resolve(), (win_root / "Prefetch").resolve()}
    resolved = path.resolve()
    if resolved not in allowed:
        raise ValueError(f"Refusing to clear unsafe system path: {resolved}")
    if not resolved.exists():
        return 0, 0
    freed = 0
    skipped = 0
    try:
        entries = list(resolved.iterdir())
    except PermissionError:
        return 0, -1
    for entry in entries:
        try:
            if entry.is_symlink() or entry.is_file():
                sz = 0
                try:
                    sz = entry.stat().st_size
                except OSError:
                    pass
                entry.unlink(missing_ok=True)
                freed += sz
            elif entry.is_dir():
                sz = dir_size(entry)
                shutil.rmtree(entry, ignore_errors=False)
                freed += sz
        except OSError:
            skipped += 1
    return freed, skipped


def scan_cleanup() -> list[dict[str, Any]]:
    temp_dir = Path(os.environ.get("TEMP") or (LOCALAPPDATA / "Temp"))
    win_root = Path(os.environ.get("WINDIR", r"C:\Windows"))
    sys_temp_dir = win_root / "Temp"
    prefetch_dir = win_root / "Prefetch"
    pip_dir = LOCALAPPDATA / "pip" / "Cache"
    dx_dir = LOCALAPPDATA / "D3DSCache"
    steam_shader = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam" / "steamapps" / "shadercache"
    explorer_dir = LOCALAPPDATA / "Microsoft" / "Windows" / "Explorer"
    thumb_b = sum(f.stat().st_size for f in explorer_dir.glob("thumbcache_*.db") if f.is_file()) if explorer_dir.is_dir() else 0
    cookie_files, cookie_browsers = find_browser_cookie_files()
    cookie_b = sum(fp.stat().st_size for _, fp in cookie_files if fp.exists())
    browser_note = f"Found: {', '.join(cookie_browsers)}." if cookie_browsers else "No browser cookie files found."

    temp_b = dir_size(temp_dir)
    sys_temp_b = dir_size(sys_temp_dir)
    prefetch_b = dir_size(prefetch_dir)
    total_temp_b = temp_b + sys_temp_b + prefetch_b
    pip_b = dir_size(pip_dir)
    dx_b = dir_size(dx_dir)
    steam_b = dir_size(steam_shader)
    return [
        {"id": "win_temp", "name": "Windows Temp", "desc": "Clears %TEMP%, C:\\Windows\\Temp, and C:\\Windows\\Prefetch together (skips in-use files).", "size_bytes": total_temp_b, "size_human": format_bytes(total_temp_b), "safe": True, "needs_admin": False, "default": True},
        {"id": "win_thumbnails", "name": "Thumbnail Cache", "desc": "Windows Explorer thumbcache_*.db files (rebuilt automatically).", "size_bytes": thumb_b, "size_human": format_bytes(thumb_b), "safe": True, "needs_admin": False, "default": thumb_b > 0},
        {"id": "recycle_bin", "name": "Recycle Bin", "desc": "Permanently deletes files in the Recycle Bin.", "size_bytes": 0, "size_human": "Check on run", "safe": True, "needs_admin": False, "default": False},
        {"id": "pip_cache", "name": "Pip Cache", "desc": "Cached Python package downloads.", "size_bytes": pip_b, "size_human": format_bytes(pip_b), "safe": True, "needs_admin": False, "default": pip_b > 0},
        {"id": "dx_shader", "name": "DirectX Shader Cache", "desc": "Compiled DirectX shaders (rebuilt automatically when needed).", "size_bytes": dx_b, "size_human": format_bytes(dx_b), "safe": True, "needs_admin": False, "default": False},
        {"id": "browser_cookies", "name": "Browser Cookies (Optional)", "desc": f"Removes website cookies only (will sign you out of sites; leaves extensions untouched). Close browsers first. {browser_note}", "size_bytes": cookie_b, "size_human": format_bytes(cookie_b), "safe": False, "needs_admin": False, "default": False},
        {"id": "steam_shader", "name": "Steam Shader Cache (Optional)", "desc": "Only clear if low on space — games may stutter briefly while rebuilding shaders.", "size_bytes": steam_b, "size_human": format_bytes(steam_b), "safe": False, "needs_admin": False, "default": False},
    ]


def execute_cleanup_job(job_id: str, targets: list[str]) -> None:
    total_freed = 0
    errors = 0
    win_root = Path(os.environ.get("WINDIR", r"C:\Windows"))
    for tid in targets:
        append_job_log(job_id, f"\n--- {ALLOWED_CLEANUP_TARGETS[tid]} ---")
        try:
            if tid == "win_temp":
                freed_user = safe_clear_dir(Path(os.environ.get("TEMP") or (LOCALAPPDATA / "Temp")))
                total_freed += freed_user
                append_job_log(job_id, f"Cleared %TEMP%: {format_bytes(freed_user)}")
                for sys_dir in (win_root / "Temp", win_root / "Prefetch"):
                    freed_sys, skipped = _clear_system_temp_dir(sys_dir)
                    total_freed += freed_sys
                    if skipped == -1:
                        append_job_log(job_id, f"Access denied on {sys_dir} — run as Administrator for full clean.")
                    elif skipped > 0:
                        append_job_log(job_id, f"Cleared {sys_dir}: {format_bytes(freed_sys)} ({skipped} locked item(s) skipped).")
                    else:
                        append_job_log(job_id, f"Cleared {sys_dir}: {format_bytes(freed_sys)}")
            elif tid == "win_thumbnails":
                explorer_dir = LOCALAPPDATA / "Microsoft" / "Windows" / "Explorer"
                freed = 0
                if explorer_dir.is_dir():
                    for f in explorer_dir.glob("thumbcache_*.db"):
                        try:
                            sz = f.stat().st_size
                            f.unlink()
                            freed += sz
                        except OSError:
                            pass
                total_freed += freed
                append_job_log(job_id, f"Cleared thumbnail cache: {format_bytes(freed)}")
            elif tid == "recycle_bin":
                if os.name == "nt":
                    # SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND
                    hr = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x0007)
                    if hr in (0, -2147418113):  # S_OK or already empty (E_UNEXPECTED)
                        append_job_log(job_id, "Recycle Bin emptied." if hr == 0 else "Recycle Bin is already empty.")
                    else:
                        append_job_log(job_id, f"Recycle Bin notice: HRESULT {hr}")
                else:
                    rc = run_cmd_streaming(job_id, ["powershell", "-NoProfile", "-Command", "Clear-RecycleBin -Force -ErrorAction SilentlyContinue"], timeout=60)
                    if rc != 0:
                        errors += 1
            elif tid == "pip_cache":
                freed = safe_clear_dir(LOCALAPPDATA / "pip" / "Cache")
                total_freed += freed
                append_job_log(job_id, f"Cleared pip cache: {format_bytes(freed)}")
            elif tid == "dx_shader":
                freed = safe_clear_dir(LOCALAPPDATA / "D3DSCache")
                total_freed += freed
                append_job_log(job_id, f"Cleared DirectX shader cache: {format_bytes(freed)}")
            elif tid == "browser_cookies":
                files, _ = find_browser_cookie_files()
                freed = 0
                for label, fp in files:
                    try:
                        sz = fp.stat().st_size
                        fp.unlink()
                        freed += sz
                        append_job_log(job_id, f"Removed {label}: {fp.name} ({format_bytes(sz)})")
                    except OSError as exc:
                        append_job_log(job_id, f"Skipped {fp.name} (browser open?): {exc}")
                total_freed += freed
            elif tid == "steam_shader":
                steam_shader = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam" / "steamapps" / "shadercache"
                if steam_shader.is_dir():
                    for entry in list(steam_shader.iterdir()):
                        try:
                            if entry.is_file():
                                total_freed += entry.stat().st_size
                                entry.unlink(missing_ok=True)
                            elif entry.is_dir():
                                total_freed += dir_size(entry)
                                shutil.rmtree(entry, ignore_errors=True)
                        except OSError:
                            pass
                    append_job_log(job_id, "Cleared Steam shader cache.")
        except Exception as exc:
            errors += 1
            append_job_log(job_id, f"ERROR: {exc}")
    append_job_log(job_id, f"\nCleanup finished. Direct cache freed: {format_bytes(total_freed)}.")
    finish_job(job_id, "error" if errors else "done", {"freed_bytes": total_freed, "freed_human": format_bytes(total_freed)})


_WIN_SAFE_DIR_DENYLIST = {
    "microsoft", "windows", "packages", "programs", "common files",
    "internet explorer", "windowsapps", "temp", "cache", "mozilla",
    "google", "steam", "nvidia", "nvidia corporation", "amd", "intel",
    "bonjohr-optimizer", "bonjohroptimizer", "digitalzen", "startup",
    "start menu", "desktop", "documents", "downloads", "appdata",
}


def _is_excluded_app(name: str, app_id: str) -> bool:
    return "digitalzen" in f"{name} {app_id}".lower()


def _win_app_tokens(name: str, app_id: str) -> set[str]:
    tokens: set[str] = set()
    for raw in (name, app_id.split(".")[-1] if "." in app_id else app_id):
        s = (raw or "").strip().lower()
        for cand in (s, re.sub(r"[^a-z0-9]+", "", s), re.sub(r"[^a-z0-9]+", "-", s).strip("-")):
            if len(cand) >= 4 and cand not in _WIN_SAFE_DIR_DENYLIST:
                tokens.add(cand)
    return tokens


def _find_uninstall_install_dir(app_name: str, app_id: str) -> list[Path]:
    """Read InstallLocation from Windows Uninstall registry keys so custom install paths are found too."""
    dirs: list[Path] = []
    if winreg is None:
        return dirs
    low_name = (app_name or "").strip().lower()
    low_id = (app_id or "").strip().lower()
    if len(low_name) < 3:
        return dirs
    hives = [
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for hive, sub in hives:
        try:
            with winreg.OpenKey(hive, sub, 0, winreg.KEY_READ) as root:
                idx = 0
                while True:
                    try:
                        key_name = winreg.EnumKey(root, idx)
                        idx += 1
                    except OSError:
                        break
                    try:
                        with winreg.OpenKey(root, key_name, 0, winreg.KEY_READ) as item:
                            dname = ""
                            loc = ""
                            try:
                                dname = str(winreg.QueryValueEx(item, "DisplayName")[0]).strip()
                            except OSError:
                                pass
                            try:
                                loc = str(winreg.QueryValueEx(item, "InstallLocation")[0]).strip().strip('"')
                            except OSError:
                                pass
                            if not loc:
                                continue
                            kn_low = key_name.lower()
                            dn_low = dname.lower()
                            if (dn_low and (dn_low == low_name or low_name in dn_low)) or (kn_low and kn_low in low_id):
                                p = Path(loc)
                                # Refuse broad root directories like C:\ or C:\Program Files
                                if p.is_dir() and len(p.parts) >= 3 and p.name.lower() not in _WIN_SAFE_DIR_DENYLIST:
                                    dirs.append(p)
                    except OSError:
                        continue
        except OSError:
            continue
    return dirs


def scan_app_leftovers(manager: str, app_id: str, app_name: str = "") -> list[dict[str, Any]]:
    if _is_excluded_app(app_name, app_id):
        return []
    tokens = _win_app_tokens(app_name, app_id)
    found: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add_path(kind: str, p: Path) -> None:
        try:
            key = str(p.resolve()).lower()
        except OSError:
            return
        if key in seen or "digitalzen" in key or "bonjohr" in key:
            return
        if p.name.lower() in _WIN_SAFE_DIR_DENYLIST:
            return
        seen.add(key)
        sz = dir_size(p) if not p.is_symlink() else 0
        found.append({"kind": kind, "path": str(p), "size_bytes": sz, "size_human": format_bytes(sz), "default": True})

    # Exact InstallLocation from Registry Uninstall keys (catches custom D:\ / C:\ installs)
    for inst_dir in _find_uninstall_install_dir(app_name, app_id):
        add_path("install", inst_dir)

    roots = [
        ("data", APPDATA),
        ("data", LOCALAPPDATA),
        ("install", LOCALAPPDATA / "Programs"),
        ("cache", LOCALAPPDATA / "Temp"),
        ("data", Path(os.environ.get("ProgramData", r"C:\ProgramData"))),
        ("install", Path(os.environ.get("ProgramFiles", r"C:\Program Files"))),
        ("install", Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))),
        ("data", HOME / "Documents"),
        ("data", HOME / "Saved Games"),
    ]
    for kind, root in roots:
        if not root.is_dir():
            continue
        try:
            for entry in root.iterdir():
                en = entry.name.lower()
                en_clean = re.sub(r"[^a-z0-9]+", "", en)
                if en in _WIN_SAFE_DIR_DENYLIST:
                    continue
                if en in tokens or en_clean in tokens:
                    add_path(kind, entry)
        except OSError:
            continue

    # Shortcuts (Desktop, Public Desktop, Start Menu)
    pub_desktop = Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "Desktop"
    progdata_menu = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft/Windows/Start Menu/Programs"
    for root in (
        HOME / "Desktop",
        pub_desktop,
        APPDATA / "Microsoft/Windows/Start Menu/Programs",
        progdata_menu,
    ):
        if not root.is_dir():
            continue
        try:
            for lnk in root.rglob("*.lnk"):
                stem = lnk.stem.lower()
                stem_clean = re.sub(r"[^a-z0-9]+", "", stem)
                if stem in tokens or stem_clean in tokens:
                    add_path("shortcut", lnk)
        except OSError:
            continue

    # Registry leftovers (HKCU + HKLM + WOW6432Node)
    if winreg is not None:
        reg_targets = [
            ("HKCU", winreg.HKEY_CURRENT_USER, "Software"),
            ("HKLM", winreg.HKEY_LOCAL_MACHINE, "SOFTWARE"),
            ("HKLM", winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node"),
        ]
        seen_reg: set[str] = set()
        for hive_name, hive, sub_root in reg_targets:
            try:
                with winreg.OpenKey(hive, sub_root, 0, winreg.KEY_READ) as sk:
                    idx = 0
                    while True:
                        try:
                            sub = winreg.EnumKey(sk, idx)
                            idx += 1
                        except OSError:
                            break
                        sl = sub.lower()
                        if sl in _WIN_SAFE_DIR_DENYLIST or "digitalzen" in sl or "bonjohr" in sl:
                            continue
                        if sl in tokens or re.sub(r"[^a-z0-9]+", "", sl) in tokens:
                            full_reg = f"{hive_name}\\{sub_root}\\{sub}"
                            if full_reg.lower() not in seen_reg:
                                seen_reg.add(full_reg.lower())
                                found.append({"kind": "registry", "path": full_reg, "size_bytes": 0, "size_human": "Registry key", "default": True})
            except OSError:
                pass

    found.sort(key=lambda x: (-x["size_bytes"], x["kind"], x["path"]))
    return found


def _delete_reg_tree(root_key, sub_path: str) -> None:
    with winreg.OpenKey(root_key, sub_path, 0, winreg.KEY_ALL_ACCESS) as k:
        while True:
            try:
                child = winreg.EnumKey(k, 0)
            except OSError:
                break
            _delete_reg_tree(root_key, f"{sub_path}\\{child}")
    winreg.DeleteKey(root_key, sub_path)


def _parse_winget_table(out: str, require_cols: int = 2) -> list[list[str]]:
    lines = [ln.rstrip() for ln in out.splitlines() if ln.strip()]
    header_idx = -1
    for i, ln in enumerate(lines):
        if ln.startswith("Name ") and " Id " in ln:
            header_idx = i
            break
    if header_idx >= 0:
        hdr = lines[header_idx]
        starts = [0]
        for token in ("Id", "Version", "Available", "Source"):
            pos = hdr.find(f" {token}")
            if pos >= 0:
                starts.append(pos + 1)
        starts = sorted(set(starts))
        rows: list[list[str]] = []
        for ln in lines[header_idx + 1 :]:
            ln_low = ln.strip().lower()
            if (
                set(ln.strip()) <= {"-", " "}
                or ln.startswith(("No installed", "<", "The following"))
                or re.match(r"^\d+\s+upgrades?\s+available", ln_low)
                or ln_low.startswith(("the following packages", "an explicit"))
            ):
                continue
            cols: list[str] = []
            for j, st in enumerate(starts):
                end = starts[j + 1] if j + 1 < len(starts) else len(ln)
                val = ln[st:end].strip() if st < len(ln) else ""
                cols.append(val)
            if len(cols) >= require_cols and cols[0] and cols[1]:
                rows.append(cols)
        if rows:
            return rows
    # Fallback for unusual locales
    fallback: list[list[str]] = []
    for ln in lines:
        if "---" in ln or ln.startswith(("Name ", "No installed")):
            continue
        cols = re.split(r"\s{2,}", ln.strip())
        if len(cols) >= require_cols:
            fallback.append(cols)
    return fallback


def _list_installed_apps_uncached() -> dict[str, Any]:
    wingets: list[dict[str, Any]] = []
    if shutil.which("winget"):
        rc, out, _ = run_cmd(["winget", "list", "--accept-source-agreements"], timeout=25)
        if rc == 0 and out:
            for cols in _parse_winget_table(out, require_cols=2):
                if not _is_excluded_app(cols[0], cols[1]):
                    wingets.append({
                        "manager": "flatpak",
                        "name": cols[0],
                        "id": cols[1],
                        "version": cols[2] if len(cols) > 2 else "",
                        "origin": cols[4] if len(cols) > 4 and cols[4] else "winget",
                        "scope": "user",
                    })
    chocos: list[dict[str, Any]] = []
    if shutil.which("choco"):
        rc2, out2, _ = run_cmd(["choco", "list", "--local-only"], timeout=20)
        if rc2 == 0 and out2:
            for line in out2.splitlines():
                parts = line.strip().split()
                if len(parts) == 2 and parts[0].lower() not in ("chocolatey", "packages") and not _is_excluded_app(parts[0], parts[0]):
                    chocos.append({"manager": "brew", "name": parts[0], "id": parts[0], "version": parts[1], "origin": "chocolatey", "scope": "system"})
    return {"flatpak": wingets, "brew": chocos}


def list_installed_apps() -> dict[str, Any]:
    return get_cached("installed_apps", 15.0, _list_installed_apps_uncached)


def execute_app_remove_job(
    job_id: str,
    manager: str,
    app_id: str,
    app_name: str = "",
    deep: bool = False,
    leftover_paths: list[str] | None = None,
) -> None:
    if manager == "flatpak":
        args = ["winget", "uninstall", "--id", app_id, "--exact", "--accept-source-agreements"]
    else:
        args = ["choco", "uninstall", app_id, "-y"]
    rc = run_cmd_streaming(job_id, args, timeout=180)
    with _cache_lock:
        _static_cache.pop("installed_apps", None)
    freed_total = 0
    removed = 0
    if deep and leftover_paths:
        append_job_log(job_id, "\n--- Deep Leftover Cleanup (Revo Mode) ---")
        allowed = {i["path"]: i for i in scan_app_leftovers(manager, app_id, app_name)}
        for raw_p in leftover_paths:
            match = allowed.get(raw_p)
            if not match:
                continue
            try:
                if match["kind"] == "registry" and winreg is not None:
                    if match["path"].startswith("HKCU\\"):
                        _delete_reg_tree(winreg.HKEY_CURRENT_USER, match["path"][5:])
                    elif match["path"].startswith("HKLM\\"):
                        _delete_reg_tree(winreg.HKEY_LOCAL_MACHINE, match["path"][5:])
                    else:
                        continue
                    removed += 1
                    append_job_log(job_id, f"Removed [registry] {match['path']}")
                else:
                    p = Path(match["path"])
                    if p.is_file() or p.is_symlink():
                        p.unlink(missing_ok=True)
                    elif p.is_dir():
                        shutil.rmtree(p, ignore_errors=False)
                    freed_total += match["size_bytes"]
                    removed += 1
                    append_job_log(job_id, f"Removed [{match['kind']}] {p} ({format_bytes(match['size_bytes'])})")
            except Exception as exc:
                append_job_log(job_id, f"Skipped {match['path']} (may require Admin or file in use): {exc}")
    if rc == 0:
        extra = f" Deep-cleaned {removed} leftover item(s) ({format_bytes(freed_total)})." if deep else ""
        append_job_log(job_id, f"\nRemoved {app_id} successfully.{extra}")
    elif deep and removed > 0:
        append_job_log(job_id, f"\nUninstaller exited with code {rc}, but cleaned {removed} leftover item(s) ({format_bytes(freed_total)}).")
    finish_job(job_id, "done" if rc == 0 else "error", {"removed": app_id, "leftovers_removed": removed, "exit_code": rc})


# Safe, optional Windows built-in apps (never includes Store, Terminal, Photos, Calculator, Notepad, or Edge/WebView2)
WIN_BLOAT_APPS: list[dict[str, str]] = [
    {"id": "bingnews", "pkg": "Microsoft.BingNews", "name": "Microsoft News", "desc": "MSN news feed & Start headlines"},
    {"id": "cortana", "pkg": "Microsoft.549981C3F5F10", "name": "Cortana", "desc": "Discontinued voice assistant"},
    {"id": "devhome", "pkg": "Microsoft.Windows.DevHome", "name": "Dev Home", "desc": "Developer dashboard (deprecated)"},
    {"id": "bingweather", "pkg": "Microsoft.BingWeather", "name": "Weather", "desc": "MSN Weather widget app"},
    {"id": "feedback", "pkg": "Microsoft.WindowsFeedbackHub", "name": "Feedback Hub", "desc": "Windows telemetry & feedback app"},
    {"id": "gethelp", "pkg": "Microsoft.GetHelp", "name": "Get Help", "desc": "Microsoft support troubleshooter"},
    {"id": "tips", "pkg": "Microsoft.Getstarted", "name": "Microsoft Tips", "desc": "Beginner Windows tips app"},
    {"id": "people", "pkg": "Microsoft.People", "name": "Microsoft People", "desc": "Legacy contacts app"},
    {"id": "solitaire", "pkg": "Microsoft.MicrosoftSolitaireCollection", "name": "Solitaire Collection", "desc": "Pre-installed card games with ads"},
    {"id": "paint3d", "pkg": "Microsoft.MSPaint", "name": "Paint 3D", "desc": "Deprecated 3D editor"},
    {"id": "mixedreality", "pkg": "Microsoft.MixedReality.Portal", "name": "Mixed Reality Portal", "desc": "VR portal (not needed for gaming PCs)"},
    {"id": "maps", "pkg": "Microsoft.WindowsMaps", "name": "Windows Maps", "desc": "Offline maps app"},
    {"id": "clipchamp", "pkg": "Clipchamp.Clipchamp", "name": "Clipchamp", "desc": "Cloud-based video editor"},
    {"id": "copilot", "pkg": "Microsoft.Copilot", "name": "Microsoft Copilot", "desc": "Windows AI assistant app"},
    {"id": "bingsearch", "pkg": "Microsoft.BingSearch", "name": "Bing Search", "desc": "Bing web search provider"},
    {"id": "todo", "pkg": "Microsoft.Todos", "name": "Microsoft To Do", "desc": "Task & checklist app"},
    {"id": "stickynotes", "pkg": "Microsoft.MicrosoftStickyNotes", "name": "Sticky Notes", "desc": "Desktop sticky notes app"},
    {"id": "quickassist", "pkg": "MicrosoftCorporationII.QuickAssist", "name": "Quick Assist", "desc": "Remote assistance tool"},
    {"id": "teams", "pkg": "MicrosoftTeams", "name": "Teams (Personal)", "desc": "Pre-installed Windows 11 Chat app"},
    {"id": "powerautomate", "pkg": "Microsoft.PowerAutomateDesktop", "name": "Power Automate", "desc": "Workflow automation app"},
    {"id": "3dviewer", "pkg": "Microsoft.Microsoft3DViewer", "name": "3D Viewer", "desc": "Legacy 3D model viewer"},
    {"id": "zunevideo", "pkg": "Microsoft.ZuneVideo", "name": "Movies & TV", "desc": "Legacy video store app"},
    {"id": "zunemusic", "pkg": "Microsoft.ZuneMusic", "name": "Groove / Media Player", "desc": "Built-in music & media app"},
    {"id": "officehub", "pkg": "Microsoft.MicrosoftOfficeHub", "name": "Microsoft 365 Hub", "desc": "Promotional Office launcher"},
]
_WIN_BLOAT_BY_ID = {item["id"]: item for item in WIN_BLOAT_APPS}


def get_win_bloat_status() -> list[dict[str, Any]]:
    rc, out, _ = run_ps("Get-AppxPackage | Select-Object -ExpandProperty Name", timeout=15)
    installed_names = {line.strip().lower() for line in (out or "").splitlines() if line.strip()} if rc == 0 else set()
    items: list[dict[str, Any]] = []
    for entry in WIN_BLOAT_APPS:
        pkg_low = entry["pkg"].lower()
        found = pkg_low in installed_names
        items.append({
            "id": entry["id"],
            "pkg": entry["pkg"],
            "name": entry["name"],
            "desc": entry["desc"],
            "installed": found,
        })
    return items


def execute_bloat_remove_job(job_id: str, app_ids: list[str]) -> None:
    valid = [_WIN_BLOAT_BY_ID[i] for i in app_ids if i in _WIN_BLOAT_BY_ID]
    if not valid:
        append_job_log(job_id, "No valid Windows bloatware apps selected.")
        finish_job(job_id, "error")
        return
    is_admin = _is_admin()
    if not is_admin:
        append_job_log(job_id, "Note: Running as Standard User — removing for current account. Run as Admin to also de-provision for new accounts.\n")
    removed = 0
    for entry in valid:
        pkg = entry["pkg"]
        name = entry["name"]
        append_job_log(job_id, f"--- Removing {name} ({pkg}) ---")
        ps_lines = [
            f"$pkgs = Get-AppxPackage -Name '{pkg}' -ErrorAction SilentlyContinue",
            "if ($pkgs) { $pkgs | Remove-AppxPackage -ErrorAction SilentlyContinue; Write-Output 'REMOVED_USER' } else { Write-Output 'NOT_FOUND' }",
        ]
        if is_admin:
            ps_lines.append(
                f"Get-AppxProvisionedPackage -Online -ErrorAction SilentlyContinue | Where-Object DisplayName -eq '{pkg}' | Remove-AppxProvisionedPackage -Online -ErrorAction SilentlyContinue | Out-Null"
            )
        rc, out, err = run_ps("; ".join(ps_lines), timeout=60)
        if rc == 0 and "REMOVED_USER" in (out or ""):
            removed += 1
            append_job_log(job_id, f"Removed {name}.")
        elif rc == 0 and "NOT_FOUND" in (out or ""):
            append_job_log(job_id, f"{name} is already removed.")
        else:
            append_job_log(job_id, f"Could not remove {name}: {err or out or 'unknown error'}")
    append_job_log(job_id, f"\nFinished! Removed {removed} of {len(valid)} selected app(s).")
    finish_job(job_id, "done", {"removed": removed, "requested": len(valid)})


# Safe, reversible Windows tweaks inspired by Chris Titus Tech winutil (no Defender/WU/WebView2 removal)
_WIN_SAFE_SERVICES = ("DiagTrack", "dmwappushservice", "MapsBroker", "lfsvc", "SysMain")


def _write_reg_dword(root, path: str, name: str, val: int) -> None:
    with winreg.CreateKeyEx(root, path, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, int(val))


def _delete_reg_value(root, path: str, name: str) -> None:
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, name)
    except OSError:
        pass


def _service_start_type(svc: str) -> str:
    rc, out, _ = run_cmd(["sc", "qc", svc], timeout=4)
    if rc == 0 and out:
        m = re.search(r"START_TYPE\s*:\s*\d+\s+(\S+)", out)
        if m:
            return m.group(1).upper()
    return ""


def _clsid_classic_menu_enabled() -> bool:
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Classes\CLSID\{86ca1aa0-34aa-4e8b-a509-50c905bae2a2}\InprocServer32",
            0,
            winreg.KEY_READ,
        ):
            return True
    except OSError:
        return False


def get_winutil_tweaks() -> list[dict[str, Any]]:
    if winreg is None:
        return []
    hkcu = winreg.HKEY_CURRENT_USER
    hklm = winreg.HKEY_LOCAL_MACHINE

    telem = _read_reg_dword(hklm, r"SOFTWARE\Policies\Microsoft\Windows\DataCollection", "AllowTelemetry") == 0
    activity = _read_reg_dword(hklm, r"SOFTWARE\Policies\Microsoft\Windows\System", "EnableActivityFeed") == 0
    adv_off = _read_reg_dword(hkcu, r"Software\Microsoft\Windows\CurrentVersion\AdvertisingInfo", "Enabled") == 0
    loc_off = _read_reg_dword(hklm, r"SOFTWARE\Policies\Microsoft\Windows\LocationAndSensors", "DisableLocation") == 1
    consumer = _read_reg_dword(hklm, r"SOFTWARE\Policies\Microsoft\Windows\CloudContent", "DisableWindowsConsumerFeatures") == 1
    bing = _read_reg_dword(hkcu, r"Software\Policies\Microsoft\Windows\Explorer", "DisableSearchBoxSuggestions") == 1
    gamedvr = (
        _read_reg_dword(hkcu, r"System\GameConfigStore", "GameDVR_Enabled") == 0
        or _read_reg_dword(hkcu, r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled") == 0
    )
    classic_menu = _clsid_classic_menu_enabled()
    delivery_opt = _read_reg_dword(hklm, r"SOFTWARE\Policies\Microsoft\Windows\DeliveryOptimization", "DODownloadMode") == 0
    copilot_off = (
        _read_reg_dword(hkcu, r"SOFTWARE\Policies\Microsoft\Windows\WindowsCopilot", "TurnOffWindowsCopilot") == 1
        or _read_reg_dword(hklm, r"SOFTWARE\Policies\Microsoft\Windows\WindowsCopilot", "TurnOffWindowsCopilot") == 1
    )
    recall_off = (
        _read_reg_dword(hklm, r"SOFTWARE\Policies\Microsoft\Windows\WindowsAI", "DisableAIDataAnalysis") == 1
        or _read_reg_dword(hkcu, r"SOFTWARE\Policies\Microsoft\Windows\WindowsAI", "DisableAIDataAnalysis") == 1
    )
    svc_states = [_service_start_type(s) for s in _WIN_SAFE_SERVICES]
    existing_svcs = [st for st in svc_states if st]
    svc_manual = bool(existing_svcs) and all(st in ("DEMAND_START", "DISABLED") for st in existing_svcs)

    return [
        {"id": "disable_telemetry", "name": "Disable Telemetry", "desc": "Limits Windows diagnostic telemetry and disables DiagTrack data collection.", "enabled": telem, "needs_admin": True},
        {"id": "disable_copilot_recall", "name": "Disable Copilot & Recall", "desc": "Turns off Windows Copilot sidebar/button and disables Recall AI snapshots.", "enabled": copilot_off and recall_off, "needs_admin": True},
        {"id": "disable_activity_history", "name": "Disable Activity History", "desc": "Stops Windows from logging and uploading your Activity Feed history.", "enabled": activity, "needs_admin": True},
        {"id": "disable_advertising_location", "name": "Disable Advertising ID & Location", "desc": "Turns off personalized ads ID and system-wide location tracking.", "enabled": adv_off and loc_off, "needs_admin": True},
        {"id": "disable_consumer_features", "name": "Disable Consumer Features", "desc": "Prevents Windows from auto-installing suggested promo apps.", "enabled": consumer, "needs_admin": True},
        {"id": "disable_bing_search", "name": "Disable Bing Search in Start", "desc": "Makes Start Menu search faster and strictly local.", "enabled": bing, "needs_admin": False},
        {"id": "disable_gamedvr", "name": "Disable GameDVR Recording", "desc": "Stops background screen capture to free CPU/GPU headroom in games.", "enabled": gamedvr, "needs_admin": False},
        {"id": "classic_context_menu", "name": "Classic Right-Click Menu", "desc": "Restores the full fast Windows 10 context menu on Windows 11 (restarts Explorer).", "enabled": classic_menu, "needs_admin": False},
        {"id": "disable_delivery_opt", "name": "Disable Delivery Optimization (P2P)", "desc": "Stops Windows from uploading updates to other PCs over your network.", "enabled": delivery_opt, "needs_admin": True},
        {"id": "services_manual", "name": "Non-Essential Services to Manual", "desc": "Sets DiagTrack, dmwappushservice, MapsBroker, lfsvc & SysMain to Manual.", "enabled": svc_manual, "needs_admin": True},
    ]


def apply_winutil_tweak(tweak_id: str, enable: bool) -> tuple[bool, int, str]:
    if winreg is None:
        return False, 400, "Windows only."
    hkcu = winreg.HKEY_CURRENT_USER
    hklm = winreg.HKEY_LOCAL_MACHINE
    try:
        if tweak_id == "disable_telemetry":
            if enable:
                _write_reg_dword(hklm, r"SOFTWARE\Policies\Microsoft\Windows\DataCollection", "AllowTelemetry", 0)
                run_cmd(["sc", "config", "DiagTrack", "start=", "disabled"], timeout=6)
                run_cmd(["sc", "stop", "DiagTrack"], timeout=6)
            else:
                _delete_reg_value(hklm, r"SOFTWARE\Policies\Microsoft\Windows\DataCollection", "AllowTelemetry")
                run_cmd(["sc", "config", "DiagTrack", "start=", "auto"], timeout=6)
            return True, 200, f"Telemetry {'disabled' if enable else 'restored to default'}."

        if tweak_id == "disable_activity_history":
            path = r"SOFTWARE\Policies\Microsoft\Windows\System"
            if enable:
                _write_reg_dword(hklm, path, "EnableActivityFeed", 0)
                _write_reg_dword(hklm, path, "PublishUserActivities", 0)
                _write_reg_dword(hklm, path, "UploadUserActivities", 0)
            else:
                for n in ("EnableActivityFeed", "PublishUserActivities", "UploadUserActivities"):
                    _delete_reg_value(hklm, path, n)
            return True, 200, f"Activity History {'disabled' if enable else 'restored to default'}."

        if tweak_id == "disable_advertising_location":
            if enable:
                _write_reg_dword(hkcu, r"Software\Microsoft\Windows\CurrentVersion\AdvertisingInfo", "Enabled", 0)
                _write_reg_dword(hklm, r"SOFTWARE\Policies\Microsoft\Windows\LocationAndSensors", "DisableLocation", 1)
            else:
                _write_reg_dword(hkcu, r"Software\Microsoft\Windows\CurrentVersion\AdvertisingInfo", "Enabled", 1)
                _delete_reg_value(hklm, r"SOFTWARE\Policies\Microsoft\Windows\LocationAndSensors", "DisableLocation")
            return True, 200, f"Ads ID & Location {'disabled' if enable else 'restored to default'}."

        if tweak_id == "disable_consumer_features":
            path = r"SOFTWARE\Policies\Microsoft\Windows\CloudContent"
            if enable:
                _write_reg_dword(hklm, path, "DisableWindowsConsumerFeatures", 1)
            else:
                _delete_reg_value(hklm, path, "DisableWindowsConsumerFeatures")
            return True, 200, f"Consumer Features {'disabled' if enable else 'restored to default'}."

        if tweak_id == "disable_bing_search":
            path = r"Software\Policies\Microsoft\Windows\Explorer"
            if enable:
                _write_reg_dword(hkcu, path, "DisableSearchBoxSuggestions", 1)
            else:
                _delete_reg_value(hkcu, path, "DisableSearchBoxSuggestions")
            return True, 200, f"Bing Search {'disabled' if enable else 'restored to default'} (re-open Start or restart Explorer)."

        if tweak_id == "disable_gamedvr":
            if enable:
                _write_reg_dword(hkcu, r"System\GameConfigStore", "GameDVR_Enabled", 0)
                _write_reg_dword(hkcu, r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled", 0)
            else:
                _write_reg_dword(hkcu, r"System\GameConfigStore", "GameDVR_Enabled", 1)
                _write_reg_dword(hkcu, r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled", 1)
            return True, 200, f"GameDVR {'disabled' if enable else 're-enabled'}."

        if tweak_id == "classic_context_menu":
            clsid_base = r"Software\Classes\CLSID\{86ca1aa0-34aa-4e8b-a509-50c905bae2a2}"
            inproc = clsid_base + r"\InprocServer32"
            if enable:
                with winreg.CreateKeyEx(hkcu, inproc, 0, winreg.KEY_SET_VALUE) as k:
                    winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "")
            else:
                try:
                    winreg.DeleteKey(hkcu, inproc)
                except OSError:
                    pass
                try:
                    winreg.DeleteKey(hkcu, clsid_base)
                except OSError:
                    pass
            # Restart explorer gently so Windows 11 applies the new menu immediately
            run_cmd(["cmd", "/c", "taskkill /f /im explorer.exe >nul 2>&1 & start explorer.exe"], timeout=10)
            return True, 200, f"Classic context menu {'enabled' if enable else 'disabled'} (Explorer refreshed)."

        if tweak_id == "disable_delivery_opt":
            path = r"SOFTWARE\Policies\Microsoft\Windows\DeliveryOptimization"
            if enable:
                _write_reg_dword(hklm, path, "DODownloadMode", 0)
            else:
                _delete_reg_value(hklm, path, "DODownloadMode")
            return True, 200, f"Delivery Optimization P2P {'disabled' if enable else 'restored to default'}."

        if tweak_id == "disable_copilot_recall":
            cop_path = r"SOFTWARE\Policies\Microsoft\Windows\WindowsCopilot"
            ai_path = r"SOFTWARE\Policies\Microsoft\Windows\WindowsAI"
            adv_path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
            if enable:
                _write_reg_dword(hkcu, cop_path, "TurnOffWindowsCopilot", 1)
                _write_reg_dword(hkcu, adv_path, "ShowCopilotButton", 0)
                _write_reg_dword(hkcu, ai_path, "DisableAIDataAnalysis", 1)
                try:
                    _write_reg_dword(hklm, cop_path, "TurnOffWindowsCopilot", 1)
                    _write_reg_dword(hklm, ai_path, "DisableAIDataAnalysis", 1)
                except OSError:
                    pass
            else:
                _delete_reg_value(hkcu, cop_path, "TurnOffWindowsCopilot")
                _delete_reg_value(hkcu, adv_path, "ShowCopilotButton")
                _delete_reg_value(hkcu, ai_path, "DisableAIDataAnalysis")
                try:
                    _delete_reg_value(hklm, cop_path, "TurnOffWindowsCopilot")
                    _delete_reg_value(hklm, ai_path, "DisableAIDataAnalysis")
                except OSError:
                    pass
            return True, 200, f"Copilot & Recall {'disabled' if enable else 'restored to default'} (restart Explorer or sign out to refresh taskbar)."

        if tweak_id == "services_manual":
            target_mode = "demand" if enable else "auto"
            changed = 0
            for svc in _WIN_SAFE_SERVICES:
                rc, _, _ = run_cmd(["sc", "config", svc, "start=", target_mode], timeout=6)
                if rc == 0:
                    changed += 1
                    if enable:
                        run_cmd(["sc", "stop", svc], timeout=6)
            if changed == 0:
                return False, 403, "Run Bonjohr Optimizer as Administrator to change Windows services."
            return True, 200, f"Set {changed} service(s) to {target_mode.capitalize()}."

        return False, 400, "Unknown tweak id."
    except PermissionError:
        return False, 403, "Run Bonjohr Optimizer as Administrator to apply this tweak."
    except OSError as exc:
        if getattr(exc, "winerror", 0) == 5:
            return False, 403, "Run Bonjohr Optimizer as Administrator to apply this tweak."
        return False, 500, str(exc)


_WIN_ESSENTIALS: list[dict[str, str]] = [
    {"id": "Appest.TickTick", "name": "TickTick", "category": "Productivity", "manager": "winget", "desc": "To-do list, calendar & habit tracker"},
    {"id": "Notion.Notion", "name": "Notion", "category": "Productivity", "manager": "winget", "desc": "All-in-one notes, docs & workspace"},
    {"id": "7zip.7zip", "name": "7-Zip", "category": "Tools", "manager": "winget", "desc": "Fast open-source archive manager"},
    {"id": "VideoLAN.VLC", "name": "VLC Media Player", "category": "Media", "manager": "winget", "desc": "Plays virtually any video or audio file"},
    {"id": "Discord.Discord", "name": "Discord", "category": "Chat", "manager": "winget", "desc": "Voice, video & community chat"},
    {"id": "Valve.Steam", "name": "Steam", "category": "Gaming", "manager": "winget", "desc": "PC gaming store & library"},
    {"id": "OBSProject.OBSStudio", "name": "OBS Studio", "category": "Media", "manager": "winget", "desc": "Screen recording & live streaming"},
    {"id": "Notepad++.Notepad++", "name": "Notepad++", "category": "Dev", "manager": "winget", "desc": "Fast lightweight text & code editor"},
    {"id": "Microsoft.VisualStudioCode", "name": "VS Code", "category": "Dev", "manager": "winget", "desc": "Popular extensible code editor"},
    {"id": "Git.Git", "name": "Git", "category": "Dev", "manager": "winget", "desc": "Distributed version control system"},
    {"id": "Google.Chrome", "name": "Google Chrome", "category": "Browser", "manager": "winget", "desc": "Fast web browser"},
    {"id": "Spotify.Spotify", "name": "Spotify", "category": "Media", "manager": "winget", "desc": "Music & podcast streaming"},
    {"id": "Telegram.TelegramDesktop", "name": "Telegram", "category": "Chat", "manager": "winget", "desc": "Fast cloud messaging app"},
]
_WIN_ESSENTIALS_BY_ID = {x["id"]: x for x in _WIN_ESSENTIALS}


def get_essential_apps() -> list[dict[str, Any]]:
    installed_ids: set[str] = set()
    try:
        data = list_installed_apps()
        for app in (data.get("flatpak") or []):
            aid = str(app.get("id") or "").strip().lower()
            if aid:
                installed_ids.add(aid)
    except Exception:
        pass
    return [{**entry, "installed": entry["id"].lower() in installed_ids} for entry in _WIN_ESSENTIALS]


def execute_essentials_install_job(job_id: str, ids: list[str]) -> None:
    if not shutil.which("winget"):
        append_job_log(job_id, "winget is not available on this system.")
        finish_job(job_id, "error", {"error": "no_winget"})
        return
    errors = 0
    for app_id in ids:
        entry = _WIN_ESSENTIALS_BY_ID.get(app_id)
        if not entry:
            continue
        append_job_log(job_id, f"\n--- Installing {entry['name']} ({entry['id']}) ---")
        rc = run_cmd_streaming(
            job_id,
            [
                "winget", "install", "--id", entry["id"], "--exact",
                "--accept-package-agreements", "--accept-source-agreements",
            ],
            timeout=600,
        )
        if rc != 0:
            errors += 1
            append_job_log(job_id, f"Failed to install {entry['name']} (exit {rc}).")
        else:
            append_job_log(job_id, f"Installed {entry['name']} ✓")
    invalidate_cached("installed_apps")
    finish_job(job_id, "done" if errors == 0 else "error", {"errors": errors, "count": len(ids)})


def execute_win_repair_job(job_id: str) -> None:
    if os.name != "nt":
        append_job_log(job_id, "Windows repair tools are only supported on Windows.")
        finish_job(job_id, "error", {"error": "unsupported"})
        return
    steps = [
        ("Running DISM RestoreHealth (may take several minutes)", ["dism", "/Online", "/Cleanup-Image", "/RestoreHealth"]),
        ("Running System File Checker (sfc /scannow)", ["sfc", "/scannow"]),
    ]
    errors = 0
    for label, cmd in steps:
        append_job_log(job_id, f"\n--- {label} ---")
        rc = run_cmd_streaming(job_id, cmd, timeout=1800)
        if rc != 0:
            errors += 1
            append_job_log(job_id, f"Step finished with exit code {rc}.")
    append_job_log(
        job_id,
        "\nWindows repair complete!"
        if errors == 0
        else "\nRepair finished with errors — run Bonjohr Optimizer as Administrator and check the log above.",
    )
    finish_job(job_id, "done" if errors == 0 else "error", {"errors": errors})


def get_runtimes_status() -> list[dict[str, Any]]:
    sys32 = Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32"
    # 1. Visual C++ AIO (2010-2022)
    vc_files = ("vcruntime140.dll", "msvcp140.dll", "msvcr100.dll", "msvcr120.dll")
    vc_found = sum(1 for f in vc_files if (sys32 / f).is_file())
    vc_ok = vc_found >= 2
    # 2. .NET Desktop 6 & 8
    dn_root = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "dotnet" / "shared" / "Microsoft.WindowsDesktop.App"
    dn6 = dn_root.is_dir() and any(d.name.startswith("6.") for d in dn_root.iterdir() if d.is_dir())
    dn8 = dn_root.is_dir() and any(d.name.startswith("8.") for d in dn_root.iterdir() if d.is_dir())
    dn_ok = dn6 and dn8
    dn_note = "Both 6 & 8 installed" if dn_ok else ("6 only" if dn6 else ("8 only" if dn8 else "Runs .NET apps"))
    # 3. DirectX Runtime (legacy DirectX 9/10/11 end-user files)
    dx_ok = (sys32 / "d3dx9_43.dll").is_file()
    # 4. .NET Framework 3.5
    nf35_val = _read_reg_dword(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v3.5", "Install") if winreg else None
    nf35_ok = nf35_val == 1
    return [
        {"id": "vcredist", "name": "Visual C++ AIO", "desc": "Libraries 2010 to 2022", "installed": vc_ok, "detail": f"{vc_found}/{len(vc_files)} core DLLs found"},
        {"id": "dotnet68", "name": ".NET Desktop 6 & 8", "desc": dn_note, "installed": dn_ok, "detail": ""},
        {"id": "directx", "name": "DirectX Runtime", "desc": "Files for older games", "installed": dx_ok, "detail": ""},
        {"id": "netfx35", "name": ".NET Framework 3.5", "desc": "For older programs", "installed": nf35_ok, "detail": ""},
    ]


def execute_runtime_install_job(job_id: str, rt_id: str) -> None:
    if rt_id == "vcredist":
        pkgs = [
            "Microsoft.VCRedist.2015+.x64",
            "Microsoft.VCRedist.2015+.x86",
            "Microsoft.VCRedist.2013.x64",
            "Microsoft.VCRedist.2013.x86",
            "Microsoft.VCRedist.2012.x64",
            "Microsoft.VCRedist.2010.x64",
        ]
        if not shutil.which("winget"):
            append_job_log(job_id, "ERROR: winget is not installed.")
            finish_job(job_id, "error")
            return
        ok_any = False
        for pkg in pkgs:
            append_job_log(job_id, f"\n--- Installing {pkg} ---")
            rc = run_cmd_streaming(
                job_id,
                ["winget", "install", "--id", pkg, "--exact", "--accept-source-agreements", "--accept-package-agreements", "--silent"],
                timeout=300,
            )
            if rc == 0:
                ok_any = True
        finish_job(job_id, "done" if ok_any else "error")
    elif rt_id == "dotnet68":
        if not shutil.which("winget"):
            append_job_log(job_id, "ERROR: winget is not installed.")
            finish_job(job_id, "error")
            return
        rc1 = run_cmd_streaming(job_id, ["winget", "install", "--id", "Microsoft.DotNet.DesktopRuntime.6", "--exact", "--accept-source-agreements", "--accept-package-agreements", "--silent"], timeout=300)
        rc2 = run_cmd_streaming(job_id, ["winget", "install", "--id", "Microsoft.DotNet.DesktopRuntime.8", "--exact", "--accept-source-agreements", "--accept-package-agreements", "--silent"], timeout=300)
        finish_job(job_id, "done" if (rc1 == 0 or rc2 == 0) else "error")
    elif rt_id == "directx":
        if not shutil.which("winget"):
            append_job_log(job_id, "ERROR: winget is not installed.")
            finish_job(job_id, "error")
            return
        rc = run_cmd_streaming(job_id, ["winget", "install", "--id", "Microsoft.DirectX", "--exact", "--accept-source-agreements", "--accept-package-agreements", "--silent"], timeout=300)
        finish_job(job_id, "done" if rc == 0 else "error")
    elif rt_id == "netfx35":
        rc = run_cmd_streaming(job_id, ["dism", "/online", "/enable-feature", "/featurename:NetFx3", "/all", "/norestart"], timeout=420)
        if rc != 0:
            append_job_log(job_id, "\nTip: .NET Framework 3.5 requires running Bonjohr Optimizer as Administrator.")
        finish_job(job_id, "done" if rc == 0 else "error")
    else:
        finish_job(job_id, "error")


def check_updates() -> dict[str, Any]:
    fp_updates: list[dict[str, Any]] = []
    fp_err = ""
    if shutil.which("winget"):
        rc, out, err = run_cmd(["winget", "upgrade", "--accept-source-agreements"], timeout=35)
        if rc == 0 and out:
            for cols in _parse_winget_table(out, require_cols=4):
                fp_updates.append({
                    "manager": "flatpak",
                    "name": cols[0],
                    "id": cols[1],
                    "current": cols[2],
                    "version": cols[3],
                    "source": cols[4] if len(cols) > 4 and cols[4] else "winget",
                })
        elif rc != 0:
            fp_err = err or "Could not query winget upgrades."
    else:
        fp_err = "winget is not installed."

    brew_updates: list[dict[str, Any]] = []
    brew_err = ""
    if shutil.which("choco"):
        rc2, out2, _ = run_cmd(["choco", "outdated", "-r"], timeout=30)
        if rc2 == 0 and out2:
            for line in out2.splitlines():
                parts = line.split("|")
                if len(parts) >= 3:
                    brew_updates.append({
                        "manager": "brew",
                        "name": parts[0],
                        "id": parts[0],
                        "current": parts[1],
                        "version": parts[2],
                        "latest": parts[2],
                        "source": "chocolatey",
                    })
    else:
        brew_err = "Chocolatey is not installed (optional)."

    os_has_update = False
    os_checked = False
    os_check = "Click Update to open Windows Update settings."
    if os.name == "nt" and shutil.which("powershell"):
        ps_wu = (
            "$s = New-Object -ComObject Microsoft.Update.Session; "
            "$q = $s.CreateUpdateSearcher(); "
            "$q.Online = $false; "
            "$r = $q.Search(\"IsInstalled=0 and Type='Software' and IsHidden=0\"); "
            "Write-Output $r.Updates.Count"
        )
        rc3, out3, _ = run_cmd(["powershell", "-NoProfile", "-Command", ps_wu], timeout=15)
        if rc3 == 0 and out3:
            last_line = out3.strip().splitlines()[-1].strip()
            if last_line.isdigit():
                cnt = int(last_line)
                os_has_update = cnt > 0
                os_checked = True
                os_check = (
                    f"{cnt} Windows Update{'s' if cnt != 1 else ''} available. Click Update to open Windows Update."
                    if cnt > 0
                    else "Windows is up to date."
                )

    return {
        "flatpak": fp_updates,
        "flatpak_error": fp_err,
        "brew": brew_updates,
        "brew_error": brew_err,
        "system_check": os_check,
        "system_has_update": os_has_update,
        "system_update_checked": os_checked,
    }


def execute_single_update_job(job_id: str, manager: str, app_id: str, app_name: str = "") -> None:
    if manager in ("flatpak", "winget"):
        args = ["winget", "upgrade", "--id", app_id, "--exact", "--accept-source-agreements", "--accept-package-agreements"]
    else:
        if not shutil.which("choco"):
            append_job_log(job_id, "Chocolatey is not installed on this PC.")
            finish_job(job_id, "error")
            return
        args = ["choco", "upgrade", app_id, "-y"]
    rc = run_cmd_streaming(job_id, args, timeout=600)
    with _cache_lock:
        _static_cache.pop("installed_apps", None)
    if rc == 0:
        append_job_log(job_id, f"\nUpdated {app_name or app_id} successfully.")
    finish_job(job_id, "done" if rc == 0 else "error", {"updated": app_id, "exit_code": rc})


def execute_update_job(job_id: str, target: str) -> None:
    if target == "flatpak":
        rc = run_cmd_streaming(job_id, ["winget", "upgrade", "--all", "--accept-source-agreements", "--accept-package-agreements"], timeout=600)
    elif target == "brew":
        if not shutil.which("choco"):
            append_job_log(job_id, "Chocolatey is not installed on this PC.")
            finish_job(job_id, "done")
            return
        rc = run_cmd_streaming(job_id, ["choco", "upgrade", "all", "-y"], timeout=600)
    elif target == "system":
        append_job_log(job_id, "Opening Windows Update settings...")
        os.startfile("ms-settings:windowsupdate")  # type: ignore[attr-defined]
        rc = 0
    else:
        finish_job(job_id, "error")
        return
    finish_job(job_id, "done" if rc == 0 else "error", {"exit_code": rc})


def trim_windows_working_sets(job_id: str, result_out: dict[str, Any] | None = None) -> int:
    before = read_meminfo()
    append_job_log(job_id, f"Before: Used {format_bytes(before['used'])}, Available {format_bytes(before['available'])}")
    trimmed = 0
    if os.name == "nt":
        k32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        k32.OpenProcess.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.BOOL, ctypes.wintypes.DWORD]
        k32.OpenProcess.restype = ctypes.wintypes.HANDLE
        k32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
        k32.CloseHandle.restype = ctypes.wintypes.BOOL
        psapi.EmptyWorkingSet.argtypes = [ctypes.wintypes.HANDLE]
        psapi.EmptyWorkingSet.restype = ctypes.wintypes.BOOL
        PROCESS_SET_QUOTA = 0x0100
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        for pid, _ in _enum_win_pids():
            if pid <= 4:
                continue
            h = k32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if h:
                try:
                    if psapi.EmptyWorkingSet(h):
                        trimmed += 1
                finally:
                    k32.CloseHandle(h)
    time.sleep(0.4)
    after = read_meminfo()
    reclaimed = max(0, before["used"] - after["used"])
    append_job_log(job_id, f"After:  Used {format_bytes(after['used'])}, Available {format_bytes(after['available'])}")
    append_job_log(job_id, f"Trimmed working sets on {trimmed} process(es). Reclaimed ~{format_bytes(reclaimed)}.")
    if result_out is not None:
        result_out.update(
            {
                "reclaimed_human": format_bytes(reclaimed),
                "reclaimed_bytes": reclaimed,
                "trimmed_count": trimmed,
                "before_ram_pct": before["used_pct"],
                "after_ram_pct": after["used_pct"],
            }
        )
    return 0


def execute_boost_job(job_id: str, action: str) -> None:
    if action == "drop_caches":
        res: dict[str, Any] = {}
        rc = trim_windows_working_sets(job_id, res)
        finish_job(job_id, "done" if rc == 0 else "error", res if rc == 0 else None)
    elif action == "flush_dns":
        rc = run_cmd_streaming(job_id, ["ipconfig", "/flushdns"], timeout=20)
        finish_job(job_id, "done" if rc == 0 else "error")
    elif action == "fstrim":
        rc = run_cmd_streaming(job_id, ["powershell", "-NoProfile", "-Command", "Optimize-Volume -DriveLetter C -ReTrim -Verbose"], timeout=180)
        finish_job(job_id, "done" if rc == 0 else "error")


def _is_excluded_startup_entry(name: str, value: str) -> bool:
    return "digitalzen" in f"{name}\n{value}".lower()


def _autostart_cmd() -> str:
    exe = (BASE_DIR / "Bonjohr Optimizer.exe").resolve()
    if exe.is_file():
        return f'"{exe}" --minimized'
    bat = (BASE_DIR / "launch.bat").resolve()
    return f'"{bat}"'


def _is_admin() -> bool:
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def is_self_autostart_enabled() -> bool:
    if os.name == "nt":
        rc, _, _ = run_cmd(["schtasks", "/Query", "/TN", AUTOSTART_VALUE_NAME], timeout=6)
        if rc == 0:
            return True
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ) as k:
            winreg.QueryValueEx(k, AUTOSTART_VALUE_NAME)
            return True
    except OSError:
        return False


def set_self_autostart(enabled: bool) -> bool:
    if winreg is None:
        return False
    if enabled:
        # Elevated Scheduled Task allows requireAdministrator exe to start at logon without silent UAC block
        if _is_admin():
            cmd_str = _autostart_cmd()
            rc, _, _ = run_cmd(
                ["schtasks", "/Create", "/F", "/TN", AUTOSTART_VALUE_NAME, "/SC", "ONLOGON", "/RL", "HIGHEST", "/TR", cmd_str],
                timeout=10,
            )
            if rc == 0:
                try:
                    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH) as k:
                        winreg.DeleteValue(k, AUTOSTART_VALUE_NAME)
                except OSError:
                    pass
                return True
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH) as k:
            winreg.SetValueEx(k, AUTOSTART_VALUE_NAME, 0, winreg.REG_SZ, _autostart_cmd())
            return True
    run_cmd(["schtasks", "/Delete", "/F", "/TN", AUTOSTART_VALUE_NAME], timeout=8)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH) as k:
        try:
            winreg.DeleteValue(k, AUTOSTART_VALUE_NAME)
        except FileNotFoundError:
            pass
    return False


_HIGH_IMPACT_HINTS = (
    "steam", "epic", "discord", "chrome", "edge", "brave", "firefox", "opera",
    "spotify", "teams", "slack", "zoom", "onedrive", "dropbox", "adobe", "riot",
    "battle.net", "ubisoft", "origin", "ea app", "obs", "docker", "vscode", "code",
    "nvidia", "razer", "icue", "lghub", "armoury", "wallpaper",
)
_MED_IMPACT_HINTS = (
    "update", "updater", "helper", "tray", "sync", "cloud", "agent", "daemon",
    "launcher", "security", "defender", "realtek", "audio", "bluetooth",
)


def _startup_impact(name: str, cmd: str) -> str:
    low = f"{name} {cmd}".lower()
    if any(h in low for h in _HIGH_IMPACT_HINTS):
        return "High"
    if any(h in low for h in _MED_IMPACT_HINTS):
        return "Medium"
    return "Low"


def _startup_shortcut_roots() -> list[Path]:
    return [
        APPDATA / "Microsoft/Windows/Start Menu/Programs",
        Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft/Windows/Start Menu/Programs",
    ]


def list_available_startup_apps() -> list[dict[str, Any]]:
    apps: list[dict[str, Any]] = []
    seen: set[str] = set()
    existing = {x["name"].lower() for x in list_startup_apps()}
    for root in _startup_shortcut_roots():
        if not root.is_dir():
            continue
        try:
            for lnk in sorted(root.rglob("*.lnk")):
                stem = lnk.stem.strip()
                low = stem.lower()
                if not stem or low in seen or low in existing or "uninstall" in low or "digitalzen" in low:
                    continue
                seen.add(low)
                apps.append({
                    "file": str(lnk),
                    "name": stem,
                    "comment": str(lnk.parent.name),
                    "exec": str(lnk),
                })
        except OSError:
            continue
    apps.sort(key=lambda a: a["name"].lower())
    return apps[:200]


def add_startup_app(src_path: str) -> tuple[bool, str]:
    try:
        src = Path(src_path).resolve()
    except OSError:
        return False, "Invalid shortcut path."
    allowed = [r.resolve() for r in _startup_shortcut_roots() if r.is_dir()]
    if src.suffix.lower() != ".lnk" or not src.is_file() or not any(r in src.parents for r in allowed):
        return False, "Only Start Menu shortcuts (.lnk) can be added."
    try:
        STARTUP_DIR.mkdir(parents=True, exist_ok=True)
        dst = STARTUP_DIR / src.name
        shutil.copy2(str(src), str(dst))
        return True, f"Added {src.stem} to Startup."
    except OSError as exc:
        return False, str(exc)


def list_startup_apps() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if winreg is not None:
        for enabled, path in ((True, RUN_KEY_PATH), (False, RUN_DISABLED_KEY_PATH)):
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ) as k:
                    idx = 0
                    while True:
                        try:
                            name, val, _ = winreg.EnumValue(k, idx)
                            idx += 1
                        except OSError:
                            break
                        if _is_excluded_startup_entry(name, str(val)):
                            continue
                        items.append(
                            {
                                "file": f"reg:{name}",
                                "name": name,
                                "comment": "Windows Registry (HKCU Run)",
                                "exec": str(val),
                                "enabled": enabled,
                                "is_self": name == AUTOSTART_VALUE_NAME,
                                "impact": _startup_impact(name, str(val)),
                            }
                        )
            except OSError:
                pass
    if STARTUP_DIR.is_dir():
        for fp in sorted(STARTUP_DIR.iterdir()):
            if fp.suffix.lower() not in (".lnk", ".bat", ".cmd", ".disabled"):
                continue
            enabled = not fp.name.lower().endswith(".disabled")
            if _is_excluded_startup_entry(fp.name, str(fp)):
                continue
            clean_name = fp.name.replace(".disabled", "")
            items.append(
                {
                    "file": f"dir:{fp.name}",
                    "name": clean_name,
                    "comment": "Windows Startup Folder",
                    "exec": str(fp),
                    "enabled": enabled,
                    "is_self": False,
                    "impact": _startup_impact(clean_name, str(fp)),
                }
            )
    items.sort(key=lambda x: (0 if x["is_self"] else 1, x["name"].lower()))
    return items


def toggle_startup_app(item_id: str, enabled: bool) -> bool:
    if item_id.startswith("reg:") and winreg is not None:
        name = item_id[4:]
        if _is_excluded_startup_entry(name, name):
            return False
        src_path = RUN_DISABLED_KEY_PATH if enabled else RUN_KEY_PATH
        dst_path = RUN_KEY_PATH if enabled else RUN_DISABLED_KEY_PATH
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, src_path) as src:
            val, vtype = winreg.QueryValueEx(src, name)
            if _is_excluded_startup_entry(name, str(val)):
                return False
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, dst_path) as dst:
                winreg.SetValueEx(dst, name, 0, vtype, val)
            winreg.DeleteValue(src, name)
        return True
    if item_id.startswith("dir:"):
        fname = item_id[4:]
        if "/" in fname or "\\" in fname or _is_excluded_startup_entry(fname, fname):
            return False
        p = STARTUP_DIR / fname
        if not p.exists():
            return False
        if enabled and fname.endswith(".disabled"):
            p.rename(STARTUP_DIR / fname[:-9])
        elif not enabled and not fname.endswith(".disabled"):
            p.rename(STARTUP_DIR / f"{fname}.disabled")
        return True
    return False


def remove_startup_app(item_id: str) -> bool:
    if item_id.startswith("reg:") and winreg is not None:
        name = item_id[4:]
        if _is_excluded_startup_entry(name, name):
            return False
        for path in (RUN_KEY_PATH, RUN_DISABLED_KEY_PATH):
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as k:
                    winreg.DeleteValue(k, name)
                    return True
            except OSError:
                continue
        return False
    if item_id.startswith("dir:"):
        fname = item_id[4:]
        if "/" in fname or "\\" in fname or _is_excluded_startup_entry(fname, fname):
            return False
        p = STARTUP_DIR / fname
        if p.is_file():
            p.unlink(missing_ok=True)
            return True
    return False


def _detect_git_github_repo() -> str:
    rc, out, _ = run_cmd(["git", "-C", str(BASE_DIR), "remote", "get-url", "origin"], timeout=4)
    if rc != 0 or not out:
        return ""
    m = re.search(r"github\.com[:/]([A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+?)(?:\.git)?/?$", out.strip())
    return m.group(1) if m else ""


def _extract_github_repo(raw_url: str) -> str:
    url = str(raw_url or "").strip()
    if not url:
        return ""
    if re.fullmatch(r"[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+", url):
        return url
    m_api = re.match(r"^https://api\.github\.com/repos/([A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+)/", url)
    if m_api:
        return m_api.group(1)
    m_gh = re.match(r"^https://github\.com/([A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+?)(?:\.git)?(?:/.*)?$", url)
    return m_gh.group(1) if m_gh else ""


def _normalize_update_url(raw_url: str) -> str:
    url = str(raw_url or "").strip()[:300]
    if not url:
        return ""
    if re.fullmatch(r"[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+", url):
        return f"https://api.github.com/repos/{url}/releases/latest"
    m_gh = re.match(r"^https://github\.com/([A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+?)(?:\.git)?/?$", url)
    if m_gh:
        return f"https://api.github.com/repos/{m_gh.group(1)}/releases/latest"
    if not url.startswith("https://"):
        raise ValueError("Enter a GitHub repo (owner/repo) or an https:// URL.")
    return url


def _parse_version_tuple(ver: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", ver or "")
    if not nums:
        return (0,)
    parts = [int(n) for n in nums[:4]]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


class AppSettings:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._config = self._load()
        self._last_auto_trim_ts = 0.0
        self._last_auto_trim_job_id = ""
        self._auto_trim_running = False

    def _load(self) -> dict[str, Any]:
        defaults = {
            "auto_ram_trim": False,
            "auto_ram_threshold": 85,
            "auto_ram_cooldown_sec": 300,
            "auto_clean_enabled": False,
            "auto_clean_interval_hours": 168,
            "last_auto_clean_ts": 0.0,
            "close_to_tray": True,
            "auto_game_mode": False,
            "auto_game_skip_apps": [],
            "auto_game_extra_apps": [],
            "auto_game_pause_wallpaper": False,
            "update_url": "",
            "telemetry_consent": None,
            "monitor_url": "",
            "last_reported_sig": "",
            "last_reported_version": "",
            "ui_settings": {},
            "ignored_updates": [],
        }
        try:
            if APP_CFG_PATH.exists():
                raw = json.loads(APP_CFG_PATH.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    defaults["auto_ram_trim"] = bool(raw.get("auto_ram_trim", False))
                    defaults["auto_ram_threshold"] = max(50, min(95, int(raw.get("auto_ram_threshold", 85))))
                    defaults["auto_ram_cooldown_sec"] = max(60, min(3600, int(raw.get("auto_ram_cooldown_sec", 300))))
                    defaults["auto_clean_enabled"] = bool(raw.get("auto_clean_enabled", False))
                    defaults["auto_clean_interval_hours"] = max(24, min(720, int(raw.get("auto_clean_interval_hours", 168))))
                    defaults["last_auto_clean_ts"] = float(raw.get("last_auto_clean_ts", 0.0))
                    defaults["close_to_tray"] = bool(raw.get("close_to_tray", True))
                    defaults["auto_game_mode"] = bool(raw.get("auto_game_mode", False))
                    if isinstance(raw.get("auto_game_skip_apps"), list):
                        defaults["auto_game_skip_apps"] = [str(x).strip().lower() for x in raw["auto_game_skip_apps"] if str(x).strip()][:100]
                    if isinstance(raw.get("auto_game_extra_apps"), list):
                        defaults["auto_game_extra_apps"] = [str(x).strip().lower() for x in raw["auto_game_extra_apps"] if str(x).strip()][:100]
                    defaults["auto_game_pause_wallpaper"] = bool(raw.get("auto_game_pause_wallpaper", False))
                    defaults["update_url"] = str(raw.get("update_url", "")).strip()[:300]
                    if "telemetry_consent" in raw and raw.get("telemetry_consent") in (True, False, None):
                        defaults["telemetry_consent"] = raw.get("telemetry_consent")
                    defaults["monitor_url"] = str(raw.get("monitor_url", "")).strip()[:300]
                    defaults["last_reported_sig"] = str(raw.get("last_reported_sig", "")).strip()[:64]
                    defaults["last_reported_version"] = str(raw.get("last_reported_version", "")).strip()[:40]
                    if isinstance(raw.get("ui_settings"), dict):
                        defaults["ui_settings"] = raw["ui_settings"]
                    if isinstance(raw.get("ignored_updates"), list):
                        defaults["ignored_updates"] = [str(x) for x in raw["ignored_updates"][:500]]
        except Exception:
            pass
        return defaults

    def _save(self) -> None:
        try:
            CFG_DIR.mkdir(parents=True, exist_ok=True)
            APP_CFG_PATH.write_text(json.dumps(self._config, indent=2), encoding="utf-8")
        except Exception:
            pass

    def get(self) -> dict[str, Any]:
        with self._lock:
            return {
                **self._config,
                "platform": "windows",
                "platform_meta": PLATFORM_META,
                "autostart_enabled": is_self_autostart_enabled(),
                "github_repo": _detect_git_github_repo() or DEFAULT_GITHUB_REPO,
                "default_github_repo": DEFAULT_GITHUB_REPO,
                "app_version": APP_VERSION,
                "app_version_label": APP_VERSION_LABEL,
                "changelog": APP_CHANGELOG,
                "last_auto_trim_ts": self._last_auto_trim_ts,
                "last_auto_trim_job_id": self._last_auto_trim_job_id,
                "auto_trim_running": self._auto_trim_running,
                "auto_game_mode_active": _auto_gm_state["active"],
                "auto_game_mode_app": _auto_gm_state["app"],
            }

    def update(self, body: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if "auto_ram_trim" in body:
                self._config["auto_ram_trim"] = bool(body["auto_ram_trim"])
            if "auto_clean_enabled" in body:
                self._config["auto_clean_enabled"] = bool(body["auto_clean_enabled"])
            if "auto_clean_interval_hours" in body:
                try:
                    self._config["auto_clean_interval_hours"] = max(24, min(720, int(body["auto_clean_interval_hours"])))
                except (TypeError, ValueError):
                    pass
            if "close_to_tray" in body:
                self._config["close_to_tray"] = bool(body["close_to_tray"])
            if "auto_game_mode" in body:
                self._config["auto_game_mode"] = bool(body["auto_game_mode"])
            if "auto_game_skip_apps" in body and isinstance(body["auto_game_skip_apps"], list):
                self._config["auto_game_skip_apps"] = [str(x).strip().lower() for x in body["auto_game_skip_apps"] if str(x).strip()][:100]
            if "auto_game_extra_apps" in body and isinstance(body["auto_game_extra_apps"], list):
                self._config["auto_game_extra_apps"] = [str(x).strip().lower() for x in body["auto_game_extra_apps"] if str(x).strip()][:100]
            if "auto_game_pause_wallpaper" in body:
                self._config["auto_game_pause_wallpaper"] = bool(body["auto_game_pause_wallpaper"])
            if "auto_ram_threshold" in body:
                try:
                    self._config["auto_ram_threshold"] = max(50, min(95, int(body["auto_ram_threshold"])))
                except (TypeError, ValueError):
                    pass
            if "update_url" in body:
                self._config["update_url"] = _normalize_update_url(body["update_url"])
            if "telemetry_consent" in body and body["telemetry_consent"] in (True, False, None):
                self._config["telemetry_consent"] = body["telemetry_consent"]
            if "monitor_url" in body:
                murl = str(body["monitor_url"] or "").strip()[:300]
                if murl and not (murl.startswith("http://") or murl.startswith("https://")):
                    raise ValueError("Enter a valid http:// or https:// URL.")
                self._config["monitor_url"] = murl
            if "last_reported_sig" in body:
                self._config["last_reported_sig"] = str(body["last_reported_sig"] or "").strip()[:64]
            if "last_reported_version" in body:
                self._config["last_reported_version"] = str(body["last_reported_version"] or "").strip()[:40]
            if "ui_settings" in body and isinstance(body["ui_settings"], dict):
                self._config["ui_settings"] = body["ui_settings"]
            if "ignored_updates" in body and isinstance(body["ignored_updates"], list):
                self._config["ignored_updates"] = [str(x) for x in body["ignored_updates"][:500]]
            self._save()
        return self.get()

    def maybe_trigger_auto_clean(self) -> None:
        with self._lock:
            if not self._config.get("auto_clean_enabled"):
                return
            interval_sec = float(self._config.get("auto_clean_interval_hours", 168)) * 3600.0
            last_ts = float(self._config.get("last_auto_clean_ts", 0.0))
            if time.time() - last_ts < interval_sec:
                return
            self._config["last_auto_clean_ts"] = time.time()
            self._save()
        job_id = create_job("Scheduled Auto-Clean", "clean win_temp")
        threading.Thread(target=execute_cleanup_job, args=(job_id, ["win_temp"]), daemon=True).start()

    def maybe_trigger_auto_ram_trim(self, used_pct: float) -> str:
        with self._lock:
            if not self._config["auto_ram_trim"] or used_pct < float(self._config["auto_ram_threshold"]):
                return self._last_auto_trim_job_id
            now = time.time()
            if self._auto_trim_running or (now - self._last_auto_trim_ts < float(self._config["auto_ram_cooldown_sec"])):
                return self._last_auto_trim_job_id
            thr = int(self._config["auto_ram_threshold"])
            job_id = create_job(f"Auto RAM Trim ({used_pct:.0f}% >= {thr}%)", "psapi!EmptyWorkingSet")
            self._last_auto_trim_ts = now
            self._last_auto_trim_job_id = job_id
            self._auto_trim_running = True

        def runner() -> None:
            try:
                execute_boost_job(job_id, "drop_caches")
            finally:
                with self._lock:
                    self._auto_trim_running = False

        threading.Thread(target=runner, daemon=True).start()
        return job_id

    def check_program_update(self) -> dict[str, Any]:
        with self._lock:
            url = self._config.get("update_url", "").strip()
        gh_repo = _detect_git_github_repo() or DEFAULT_GITHUB_REPO
        if not url and gh_repo:
            url = f"https://api.github.com/repos/{gh_repo}/releases/latest"
        base = {
            "current_version": APP_VERSION,
            "current_label": APP_VERSION_LABEL,
            "changelog": APP_CHANGELOG,
            "update_url": url,
            "github_repo": gh_repo,
            "update_available": False,
            "latest_version": APP_VERSION,
            "latest_label": APP_VERSION_LABEL,
            "notes": "",
            "download_url": "",
        }
        if not url:
            base["message"] = f"Bonjohr Optimizer {APP_VERSION_LABEL} is up to date (local build)."
            return base
        try:
            url = _normalize_update_url(url)
        except ValueError as exc:
            base["message"] = str(exc)
            return base
        base["update_url"] = url
        gh_match = re.match(r"^https://api\.github\.com/repos/([A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+)/releases/latest/?$", url)
        # Prefer git ls-remote when inside a git clone (works for private repos & tags without Releases)
        if gh_match and (BASE_DIR / ".git").exists() and shutil.which("git"):
            git_env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
            rc_ls, out_ls, _ = run_cmd(
                ["git", "-C", str(BASE_DIR), "ls-remote", "origin", "HEAD", "refs/tags/*"],
                timeout=8,
                env=git_env,
            )
            rc_loc, out_loc, _ = run_cmd(["git", "-C", str(BASE_DIR), "rev-parse", "HEAD"], timeout=4)
            if rc_ls == 0 and out_ls:
                remote_sha = ""
                local_sha = out_loc.strip() if rc_loc == 0 else ""
                tags: list[str] = []
                for line in out_ls.splitlines():
                    parts = line.split("\t")
                    if len(parts) != 2:
                        continue
                    sha, ref = parts[0].strip(), parts[1].strip()
                    if ref == "HEAD":
                        remote_sha = sha
                    elif ref.startswith("refs/tags/") and not ref.endswith("^{}"):
                        tag = ref[len("refs/tags/"):].strip()
                        if re.search(r"\d", tag):
                            tags.append(tag)
                if tags:
                    tags.sort(key=_parse_version_tuple, reverse=True)
                    best = tags[0]
                    best_label = best.lstrip("vV")
                    base["latest_version"] = best.lstrip("vV")
                    base["latest_label"] = best_label
                    if _parse_version_tuple(best) > _parse_version_tuple(APP_VERSION):
                        base["update_available"] = True
                        base["message"] = f"Update available: {best_label} — installed: {APP_VERSION_LABEL}. Click Update Now."
                        return base
                if local_sha and remote_sha and local_sha != remote_sha:
                    base["update_available"] = True
                    base["message"] = f"New update available on GitHub ({remote_sha[:7]}). Click Update Now."
                    return base
                base["message"] = f"You are on the latest version — {APP_VERSION_LABEL}."
                return base
        try:
            data = None
            try:
                req = urllib.request.Request(url, headers={"User-Agent": f"BonjohrOptimizer/{APP_VERSION}"})
                with urllib.request.urlopen(req, timeout=8) as resp:
                    data = json.loads(resp.read(64 * 1024).decode("utf-8", errors="replace"))
            except Exception as http_exc:
                if gh_match:
                    rc, out, _ = run_cmd(["gh", "api", f"repos/{gh_match.group(1)}/releases/latest"], timeout=10)
                    if rc == 0 and out:
                        data = json.loads(out)
                    else:
                        raise http_exc
                else:
                    raise http_exc
            latest = str(data.get("version") or data.get("tag_name") or "").strip()
            latest_label = latest.lstrip("vV")
            avail = _parse_version_tuple(latest) > _parse_version_tuple(APP_VERSION)
            base["latest_version"] = latest.lstrip("vV")
            base["latest_label"] = latest_label
            base["update_available"] = avail
            base["message"] = f"Update available: {latest_label} — installed: {APP_VERSION_LABEL}" if avail else f"You are on the latest version — {APP_VERSION_LABEL}."
            return base
        except Exception as exc:
            base["message"] = f"Could not check update URL: {exc}"
            return base


class DiscordRPC:
    """Discord Rich Presence over Windows named pipe."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pipe = None
        self._connected_client_id = ""
        self._session_start = int(time.time())
        self._current_view = "Overview"
        self._last_state_text = ""
        self._last_stats_push = 0.0
        self._status = "Disabled"
        self._config = self._load_config()

    def _load_config(self) -> dict[str, Any]:
        defaults = {"enabled": False, "client_id": DEFAULT_DISCORD_CLIENT_ID, "show_stats": True, "large_image": DEFAULT_DISCORD_ICON_URL}
        try:
            if DISCORD_CFG_PATH.exists():
                raw = json.loads(DISCORD_CFG_PATH.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    defaults["enabled"] = bool(raw.get("enabled", False))
                    defaults["client_id"] = str(raw.get("client_id", "")).strip() or DEFAULT_DISCORD_CLIENT_ID
                    defaults["show_stats"] = bool(raw.get("show_stats", True))
                    defaults["large_image"] = str(raw.get("large_image", "")).strip() or DEFAULT_DISCORD_ICON_URL
        except Exception:
            pass
        return defaults

    def _save_config(self) -> None:
        try:
            CFG_DIR.mkdir(parents=True, exist_ok=True)
            DISCORD_CFG_PATH.write_text(json.dumps(self._config, indent=2), encoding="utf-8")
        except Exception:
            pass

    @staticmethod
    def _pack(op: int, payload: dict[str, Any]) -> bytes:
        data = json.dumps(payload).encode("utf-8")
        return struct.pack("<II", op, len(data)) + data

    def _find_pipe(self) -> str | None:
        if os.name != "nt":
            return None
        for i in range(10):
            p = rf"\\.\pipe\discord-ipc-{i}"
            try:
                with open(p, "r+b", buffering=0):
                    return p
            except OSError:
                continue
        return None

    def _close_locked(self) -> None:
        if self._pipe:
            try:
                self._pipe.close()
            except Exception:
                pass
            self._pipe = None
            self._connected_client_id = ""

    def _ensure_connected_locked(self) -> bool:
        if not self._config.get("enabled"):
            self._close_locked()
            self._status = "Disabled"
            return False
        cid = self._config.get("client_id", "").strip()
        if not cid.isdigit():
            self._status = "Client ID required"
            return False
        if self._pipe and self._connected_client_id == cid:
            return True
        if os.name != "nt":
            self._status = "Discord not running"
            return False
        for i in range(10):
            p = rf"\\.\pipe\discord-ipc-{i}"
            try:
                fh = open(p, "r+b", buffering=0)
                fh.write(self._pack(0, {"v": 1, "client_id": cid}))
                fh.flush()
                hdr = fh.read(8)
                if len(hdr) == 8:
                    _, ln = struct.unpack("<II", hdr)
                    body = json.loads(fh.read(ln).decode("utf-8"))
                    if body.get("evt") == "READY":
                        self._pipe = fh
                        self._connected_client_id = cid
                        self._session_start = int(time.time())
                        self._status = "Connected"
                        return True
                fh.close()
            except Exception:
                continue
        self._status = "Discord not running"
        return False

    def _push_locked(self, force: bool = False) -> None:
        if not self._ensure_connected_locked():
            return
        now = time.time()
        if not force and now - self._last_stats_push < 12.0:
            return
        act: dict[str, Any] = {"details": self._current_view, "timestamps": {"start": self._session_start}}
        if self._config.get("show_stats") and self._last_state_text:
            act["state"] = self._last_state_text
        if self._config.get("large_image"):
            act["assets"] = {"large_image": self._config["large_image"], "large_text": "Bonjohr Optimizer"}
        try:
            self._pipe.write(self._pack(1, {"cmd": "SET_ACTIVITY", "args": {"pid": os.getpid(), "activity": act}, "nonce": uuid.uuid4().hex}))
            self._pipe.flush()
            hdr = self._pipe.read(8)
            if len(hdr) == 8:
                _, ln = struct.unpack("<II", hdr)
                self._pipe.read(ln)
            self._last_stats_push = now
            self._status = "Connected"
        except Exception:
            self._close_locked()
            self._status = "Discord disconnected"

    def configure(self, enabled: bool, client_id: str, show_stats: bool, large_image: str) -> dict[str, Any]:
        with self._lock:
            self._config = {
                "enabled": bool(enabled),
                "client_id": re.sub(r"[^0-9]", "", str(client_id or "")),
                "show_stats": bool(show_stats),
                "large_image": str(large_image or "").strip()[:256],
            }
            self._save_config()
            if self._config["enabled"]:
                self._push_locked(force=True)
            else:
                self._close_locked()
                self._status = "Disabled"
            return self.status()

    def set_view(self, label: str) -> dict[str, Any]:
        with self._lock:
            self._current_view = (label or "Overview")[:48]
            if self._config.get("enabled"):
                self._push_locked(force=True)
            return self.status()

    def update_stats(self, cpu_pct: float, ram_pct: float) -> None:
        with self._lock:
            if not self._config.get("enabled"):
                return
            if self._config.get("show_stats"):
                self._last_state_text = f"CPU {cpu_pct:.0f}% · RAM {ram_pct:.0f}%"
                self._push_locked(force=False)

    def status(self) -> dict[str, Any]:
        return {**self._config, "status": self._status, "discord_found": self._find_pipe() is not None}

    def close(self) -> None:
        with self._lock:
            self._close_locked()


_app_settings = AppSettings()
_discord_rpc = DiscordRPC()


def _win_ping_ms(host: str) -> float | None:
    rc, out, _ = run_cmd(["ping", "-n", "1", "-w", "1000", host], timeout=3)
    if rc == 0 and out:
        m = re.search(r"time[=<]([0-9.]+)\s*ms", out, re.IGNORECASE)
        if m:
            return round(float(m.group(1)), 1)
    return None


_DNS_PRESETS = {
    "cloudflare": ("1.1.1.1", "1.0.0.1"),
    "google": ("8.8.8.8", "8.8.4.4"),
    "quad9": ("9.9.9.9", "149.112.112.112"),
    "opendns": ("208.67.222.222", "208.67.220.220"),
}


def _parallel_dns_pings() -> dict[str, float | None]:
    results: dict[str, float | None] = {}
    def probe(name: str, ip: str) -> None:
        results[name] = _win_ping_ms(ip)
    threads = [threading.Thread(target=probe, args=(k, v[0]), daemon=True) for k, v in _DNS_PRESETS.items()]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=3.5)
    return results


def _get_dns_status_uncached() -> dict[str, Any]:
    conn_name = "No active adapter"
    servers: list[str] = []
    rc, out, _ = run_ps(
        "$r = Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | "
        "Sort-Object RouteMetric, InterfaceMetric | Select-Object -First 1; "
        "$a = if ($r) { Get-NetAdapter -InterfaceIndex $r.ifIndex -ErrorAction SilentlyContinue } else { $null }; "
        "if (-not $a) { $a = Get-NetAdapter -Physical -ErrorAction SilentlyContinue | Where-Object {$_.Status -eq 'Up'} | Select-Object -First 1 }; "
        "if (-not $a) { $a = Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object {$_.Status -eq 'Up'} | Select-Object -First 1 }; "
        "if ($a) { $d = (Get-DnsClientServerAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue).ServerAddresses; "
        "@{name=$a.Name; servers=@($d)} | ConvertTo-Json -Compress }",
        timeout=8,
    )
    if rc == 0 and out:
        try:
            d = json.loads(out)
            conn_name = str(d.get("name") or conn_name)
            raw_s = d.get("servers") or []
            servers = [str(x) for x in raw_s if x]
        except Exception:
            pass
    preset = "auto"
    for p_name, (p1, p2) in _DNS_PRESETS.items():
        if any(s in (p1, p2) for s in servers):
            preset = p_name
            break
    if preset == "auto" and servers:
        preset = "custom"
    pings = _parallel_dns_pings()
    return {
        "connection": conn_name,
        "dns_servers": servers,
        "preset": preset,
        "cloudflare_ms": pings.get("cloudflare"),
        "google_ms": pings.get("google"),
        "quad9_ms": pings.get("quad9"),
        "opendns_ms": pings.get("opendns"),
    }


def get_dns_status() -> dict[str, Any]:
    return get_cached("dns_status", 10.0, _get_dns_status_uncached)


def execute_dns_switch_job(job_id: str, preset: str) -> None:
    if preset == "auto":
        action = "Set-DnsClientServerAddress -InterfaceIndex $a.ifIndex -ResetServerAddresses"
    elif preset in _DNS_PRESETS:
        p1, p2 = _DNS_PRESETS[preset]
        action = f"Set-DnsClientServerAddress -InterfaceIndex $a.ifIndex -ServerAddresses ('{p1}','{p2}')"
    else:
        append_job_log(job_id, f"ERROR: Unknown DNS preset '{preset}'.")
        finish_job(job_id, "error")
        return
    script = (
        "$ErrorActionPreference = 'Stop'; "
        "$r = Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | "
        "Sort-Object RouteMetric, InterfaceMetric | Select-Object -First 1; "
        "$a = if ($r) { Get-NetAdapter -InterfaceIndex $r.ifIndex -ErrorAction SilentlyContinue } else { $null }; "
        "if (-not $a) { $a = Get-NetAdapter -Physical -ErrorAction SilentlyContinue | Where-Object {$_.Status -eq 'Up'} | Select-Object -First 1 }; "
        "if (-not $a) { throw 'No active network adapter found.' }; "
        f"{action}; "
        "Write-Output \"Updated DNS on adapter: $($a.Name)\""
    )
    rc = run_cmd_streaming(job_id, ["powershell", "-NoProfile", "-Command", script], timeout=25)
    if rc != 0:
        if not _is_admin():
            append_job_log(job_id, "ERROR: Administrator privileges are required to change DNS settings on Windows.")
        finish_job(job_id, "error", {"exit_code": rc})
        return
    run_cmd_streaming(job_id, ["ipconfig", "/flushdns"], timeout=15)
    with _cache_lock:
        _static_cache.pop("dns_status", None)
    append_job_log(job_id, f"\nDNS switched to {preset} successfully.")
    finish_job(job_id, "done")


# ---------------------------------------------------------------------------
# VPN Manager (VPNGate free servers + WireGuard/OpenVPN import + VPN CLIs)
# ---------------------------------------------------------------------------
VPN_DIR = Path(os.environ.get("APPDATA", str(HOME))) / "bonjohr-optimizer" / "vpn"
_VPN_CREDS_PATH = VPN_DIR / "creds.json"
_vpn_lock = threading.Lock()
_vpngate_cache: dict[str, Any] = {"ts": 0.0, "servers": [], "configs": {}}
_vpn_active_proc: subprocess.Popen[str] | None = None
_vpn_active_name: str = ""
_VPNGATE_API_URL = "https://www.vpngate.net/api/iphone/"
_DANGEROUS_OVPN_DIRECTIVES = {
    "script-security", "up", "down", "route-up", "route-pre-down", "ipchange",
    "client-connect", "client-disconnect", "learn-address", "auth-user-pass-verify",
    "tls-verify", "plugin", "setenv", "setenv-safe", "log", "log-append",
    "writepid", "chroot", "config", "management", "management-client", "status",
    "daemon", "cd",
}


def _sanitize_ovpn(text: str, add_legacy_ciphers: bool = False) -> str:
    out_lines: list[str] = []
    in_block = False
    has_data_ciphers = False
    has_fallback = False
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").splitlines():
        s = raw.strip()
        low = s.lower()
        if re.match(r"^<[a-z0-9\-]+>$", low):
            in_block = True
            out_lines.append(raw)
            continue
        if re.match(r"^</[a-z0-9\-]+>$", low):
            in_block = False
            out_lines.append(raw)
            continue
        if in_block or not s or s.startswith("#") or s.startswith(";"):
            out_lines.append(raw)
            continue
        directive = s.split(None, 1)[0].lower()
        if directive in _DANGEROUS_OVPN_DIRECTIVES:
            continue
        if directive == "data-ciphers":
            has_data_ciphers = True
        elif directive == "data-ciphers-fallback":
            has_fallback = True
        out_lines.append(raw)
    if add_legacy_ciphers:
        if not has_data_ciphers:
            out_lines.append("data-ciphers AES-256-GCM:AES-128-GCM:CHACHA20-POLY1305:AES-128-CBC")
        if not has_fallback:
            out_lines.append("data-ciphers-fallback AES-128-CBC")
    return "\n".join(out_lines) + "\n"


def _safe_vpn_slug(val: str, fallback: str = "vpn-profile") -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", (val or "").strip()).strip("-._")
    return slug[:64] or fallback


def _find_openvpn_exe() -> str | None:
    p = shutil.which("openvpn")
    if p:
        return p
    for cand in (
        r"C:\Program Files\OpenVPN\bin\openvpn.exe",
        r"C:\Program Files (x86)\OpenVPN\bin\openvpn.exe",
    ):
        if Path(cand).is_file():
            return cand
    return None


def _fetch_public_ip_info() -> dict[str, str]:
    try:
        req = urllib.request.Request("https://ipwho.is/", headers={"User-Agent": f"BonjohrOptimizer/{APP_VERSION_LABEL}"})
        with urllib.request.urlopen(req, timeout=3.5) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        if isinstance(data, dict) and data.get("success", True):
            return {
                "ip": str(data.get("ip") or ""),
                "country": str(data.get("country") or ""),
                "country_code": str(data.get("country_code") or "").upper(),
            }
    except Exception:
        pass
    return {"ip": "", "country": "", "country_code": ""}


def _invalidate_vpn_cache() -> None:
    with _cache_lock:
        _static_cache.pop("vpn_ip", None)


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", ctypes.wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi_protect(plaintext: str) -> str:
    raw = plaintext.encode("utf-8")
    in_buf = ctypes.create_string_buffer(raw, len(raw))
    in_blob = _DATA_BLOB(len(raw), ctypes.cast(in_buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DATA_BLOB()
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    if not crypt32.CryptProtectData(ctypes.byref(in_blob), "BonjohrVPN", None, None, None, 0, ctypes.byref(out_blob)):
        raise OSError("CryptProtectData failed")
    try:
        enc = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        return base64.b64encode(enc).decode("ascii")
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(b64_data: str) -> str:
    enc = base64.b64decode(b64_data.encode("ascii"))
    in_buf = ctypes.create_string_buffer(enc, len(enc))
    in_blob = _DATA_BLOB(len(enc), ctypes.cast(in_buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DATA_BLOB()
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    if not crypt32.CryptUnprotectData(ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)):
        return ""
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData).decode("utf-8", errors="ignore")
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _load_vpn_creds_map() -> dict[str, dict[str, str]]:
    try:
        if _VPN_CREDS_PATH.is_file():
            raw = json.loads(_VPN_CREDS_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
    except Exception:
        pass
    return {}


def _has_saved_vpn_creds(filename: str) -> bool:
    entry = _load_vpn_creds_map().get(filename)
    return isinstance(entry, dict) and bool(entry.get("u")) and bool(entry.get("p"))


def _save_vpn_creds(filename: str, username: str, password: str) -> None:
    if os.name != "nt" or not username or not password:
        return
    try:
        VPN_DIR.mkdir(parents=True, exist_ok=True)
        data = _load_vpn_creds_map()
        data[filename] = {"u": _dpapi_protect(username), "p": _dpapi_protect(password)}
        _VPN_CREDS_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass


def _load_vpn_creds(filename: str) -> tuple[str, str]:
    if os.name != "nt":
        return "", ""
    entry = _load_vpn_creds_map().get(filename)
    if not isinstance(entry, dict):
        return "", ""
    try:
        u = _dpapi_unprotect(str(entry.get("u") or ""))
        p = _dpapi_unprotect(str(entry.get("p") or ""))
        return (u, p) if (u and p) else ("", "")
    except Exception:
        return "", ""


def _delete_vpn_creds(filename: str) -> None:
    try:
        data = _load_vpn_creds_map()
        if filename in data:
            data.pop(filename, None)
            _VPN_CREDS_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass


def _find_wireguard_exe() -> str | None:
    p = shutil.which("wireguard")
    if p:
        return p
    for cand in (
        r"C:\Program Files\WireGuard\wireguard.exe",
        r"C:\Program Files (x86)\WireGuard\wireguard.exe",
    ):
        if Path(cand).is_file():
            return cand
    return None


def _is_wg_tunnel_active(stem: str) -> bool:
    rc, out, _ = run_cmd(["sc", "query", f"WireGuardTunnel${stem}"], timeout=4)
    return rc == 0 and "RUNNING" in (out or "").upper()


def _stop_all_win_wg_tunnels() -> None:
    exe = _find_wireguard_exe()
    if not exe or not VPN_DIR.is_dir():
        return
    for fp in VPN_DIR.iterdir():
        if fp.is_file() and fp.suffix.lower() == ".conf":
            if _is_wg_tunnel_active(fp.stem):
                run_cmd([exe, "/uninstalltunnelservice", fp.stem], timeout=12)


def _list_saved_win_vpn_profiles() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if VPN_DIR.is_dir():
        for fp in sorted(VPN_DIR.iterdir()):
            if fp.is_file() and fp.suffix.lower() in (".ovpn", ".conf"):
                is_ovpn = fp.suffix.lower() == ".ovpn"
                needs_auth = False
                if is_ovpn and not fp.stem.startswith("Bonjohr-VPNGate-"):
                    try:
                        needs_auth = bool(re.search(r"^\s*auth-user-pass\b", fp.read_text(encoding="utf-8", errors="ignore"), re.M | re.I))
                    except OSError:
                        pass
                active = (
                    bool(_vpn_active_proc and _vpn_active_proc.poll() is None and _vpn_active_name == fp.stem)
                    if is_ovpn
                    else _is_wg_tunnel_active(fp.stem)
                )
                items.append({
                    "uuid": str(fp.name),
                    "name": fp.stem,
                    "type": "openvpn" if is_ovpn else "wireguard",
                    "active": active,
                    "is_vpngate": fp.stem.startswith("Bonjohr-VPNGate-"),
                    "needs_auth": needs_auth,
                    "has_saved_creds": _has_saved_vpn_creds(fp.name),
                })
    return items


def _detect_vpn_clis() -> list[dict[str, Any]]:
    clis: list[dict[str, Any]] = []
    if shutil.which("nordvpn"):
        rc, out, _ = run_cmd(["nordvpn", "status"], timeout=4)
        low = (out or "").lower()
        connected = rc == 0 and "status: connected" in low
        status_line = next((l.strip() for l in (out or "").splitlines() if "status:" in l.lower()), "Installed")
        clis.append({"id": "nordvpn", "name": "NordVPN", "installed": True, "connected": connected, "status": status_line, "supports_country": True})
    if shutil.which("warp-cli"):
        rc, out, _ = run_cmd(["warp-cli", "status"], timeout=4)
        low = (out or "").lower()
        connected = rc == 0 and "connected" in low and "disconnected" not in low
        clis.append({"id": "warp-cli", "name": "Cloudflare WARP", "installed": True, "connected": connected, "status": (out or "Installed").splitlines()[0], "supports_country": False})
    if shutil.which("tailscale"):
        rc, out, _ = run_cmd(["tailscale", "status", "--json"], timeout=4)
        connected = False
        status_line = "Installed"
        if rc == 0 and out:
            try:
                d = json.loads(out)
                state = str(d.get("BackendState") or "")
                connected = state == "Running"
                status_line = state or "Installed"
            except Exception:
                pass
        clis.append({"id": "tailscale", "name": "Tailscale", "installed": True, "connected": connected, "status": status_line, "supports_country": False})
    if shutil.which("mullvad"):
        rc, out, _ = run_cmd(["mullvad", "status"], timeout=4)
        low = (out or "").lower()
        connected = rc == 0 and low.startswith("connected")
        clis.append({"id": "mullvad", "name": "Mullvad VPN", "installed": True, "connected": connected, "status": (out or "Installed").splitlines()[0], "supports_country": False})
    return clis


def get_vpn_status() -> dict[str, Any]:
    profiles = _list_saved_win_vpn_profiles()
    clis = _detect_vpn_clis()
    active_name = ""
    active_type = ""
    active_uuid = ""
    for p in profiles:
        if p["active"]:
            active_name, active_type, active_uuid = p["name"], p["type"], p["uuid"]
            break
    if not active_name:
        for c in clis:
            if c["connected"] and c["id"] != "tailscale":
                active_name, active_type = c["name"], c["id"]
                break
    ip_info = get_cached("vpn_ip", 20.0, _fetch_public_ip_info)
    return {
        "connected": bool(active_name),
        "active_name": active_name,
        "active_type": active_type,
        "active_uuid": active_uuid,
        "public_ip": ip_info.get("ip", ""),
        "country": ip_info.get("country", ""),
        "country_code": ip_info.get("country_code", ""),
        "profiles": profiles,
        "clis": clis,
        "nm_available": False,
        "ovpn_available": bool(_find_openvpn_exe()),
        "wg_available": bool(_find_wireguard_exe()),
    }


def get_vpngate_servers(refresh: bool = False) -> dict[str, Any]:
    now = time.time()
    with _vpn_lock:
        if not refresh and _vpngate_cache["servers"] and now - _vpngate_cache["ts"] < 300:
            return {"servers": _vpngate_cache["servers"], "fetched_at": int(_vpngate_cache["ts"]), "cached": True}
    try:
        req = urllib.request.Request(_VPNGATE_API_URL, headers={"User-Agent": f"BonjohrOptimizer/{APP_VERSION_LABEL}"})
        with urllib.request.urlopen(req, timeout=14) as resp:
            raw_csv = resp.read().decode("utf-8", errors="replace")
    except Exception as exc:
        with _vpn_lock:
            if _vpngate_cache["servers"]:
                return {"servers": _vpngate_cache["servers"], "fetched_at": int(_vpngate_cache["ts"]), "cached": True, "warning": str(exc)}
        return {"servers": [], "error": f"Could not reach VPNGate: {exc}"}
    lines = [l for l in raw_csv.splitlines() if l.strip() and not l.startswith("*") and not l.startswith("#")]
    parsed: list[tuple[int, dict[str, Any], str]] = []
    for row in csv.reader(io.StringIO("\n".join(lines))):
        if len(row) < 15:
            continue
        hostname, ip, score_s, ping_s, speed_s, country_long, country_short, sessions_s = row[:8]
        b64_cfg = row[14].strip()
        if not ip or not b64_cfg or not country_long or not re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", ip.strip()):
            continue
        score = int(score_s) if score_s.lstrip("-").isdigit() else 0
        ping_ms = int(ping_s) if ping_s.isdigit() else None
        try:
            speed_mbps = round(int(speed_s) / 1_000_000, 1)
        except ValueError:
            speed_mbps = 0.0
        sessions = int(sessions_s) if sessions_s.isdigit() else 0
        cc = re.sub(r"[^A-Za-z]", "", country_short.upper())[:4] or "XX"
        sid = hashlib.sha1(f"{hostname}:{ip}:{cc}".encode("utf-8")).hexdigest()[:12]
        parsed.append((score, {"id": sid, "hostname": hostname.strip(), "ip": ip.strip(), "country": country_long.strip(), "country_code": cc, "ping_ms": ping_ms, "speed_mbps": speed_mbps, "sessions": sessions, "score": score}, b64_cfg))
    parsed.sort(key=lambda x: (x[1]["country_code"] != "US", -x[0]))
    per_country: dict[str, int] = {}
    servers: list[dict[str, Any]] = []
    configs: dict[str, str] = {}
    for _, srv, b64_cfg in parsed:
        cc = srv["country_code"]
        limit = 5 if cc == "US" else 3
        if per_country.get(cc, 0) >= limit:
            continue
        per_country[cc] = per_country.get(cc, 0) + 1
        servers.append(srv)
        configs[srv["id"]] = b64_cfg
        if len(servers) >= 80:
            break
    with _vpn_lock:
        _vpngate_cache["ts"] = time.time()
        _vpngate_cache["servers"] = servers
        _vpngate_cache["configs"] = configs
    return {"servers": servers, "fetched_at": int(_vpngate_cache["ts"]), "cached": False}


def _stop_win_ovpn_proc() -> None:
    global _vpn_active_proc, _vpn_active_name
    if _vpn_active_proc and _vpn_active_proc.poll() is None:
        try:
            _vpn_active_proc.terminate()
            _vpn_active_proc.wait(timeout=5)
        except Exception:
            try:
                _vpn_active_proc.kill()
            except Exception:
                pass
    _vpn_active_proc = None
    _vpn_active_name = ""


def _start_win_ovpn_job(job_id: str, ovpn_path: Path, label: str, username: str = "", password: str = "", save_creds: bool = False) -> None:
    global _vpn_active_proc, _vpn_active_name
    exe = _find_openvpn_exe()
    if not exe:
        append_job_log(job_id, "ERROR: OpenVPN is not installed. Install OpenVPN (winget install OpenVPNTechnologies.OpenVPN) to connect .ovpn profiles on Windows.")
        finish_job(job_id, "error")
        return
    _stop_win_ovpn_proc()
    auth_file = ""
    try:
        cmd = [exe, "--config", str(ovpn_path), "--auth-nocache", "--auth-retry", "none"]
        if username or password:
            if any(c in username for c in ("\n", "\r", "\x00")) or any(c in password for c in ("\n", "\r", "\x00")):
                append_job_log(job_id, "ERROR: Invalid characters in username or password.")
                finish_job(job_id, "error")
                return
            fd, auth_file = tempfile.mkstemp(prefix="bonjohr-vpn-")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(f"{username}\n{password}\n")
            cmd += ["--auth-user-pass", auth_file]
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        _vpn_active_proc = proc
        _vpn_active_name = label

        lines: list[str] = []
        state = {"connected": False, "auth_failed": False}
        ready_evt = threading.Event()

        def _drain() -> None:
            if not proc.stdout:
                return
            for ln in proc.stdout:
                s = ln.rstrip()
                lines.append(s)
                if len(lines) > 80:
                    del lines[:20]
                low = s.lower()
                if "initialization sequence completed" in low:
                    state["connected"] = True
                    ready_evt.set()
                elif "auth_failed" in low or "auth-failure" in low:
                    state["auth_failed"] = True
                    ready_evt.set()
            ready_evt.set()

        threading.Thread(target=_drain, daemon=True).start()
        ready_evt.wait(15.0)

        if state["auth_failed"]:
            _stop_win_ovpn_proc()
            append_job_log(job_id, "ERROR: Authentication failed. For Proton VPN, use your OpenVPN / IKEv2 username & password from account.proton.com → Account (NOT your email/login password).")
            finish_job(job_id, "error")
            return
        if proc.poll() is not None:
            append_job_log(job_id, "\n".join(lines[-25:]) if lines else "OpenVPN exited immediately.")
            _vpn_active_proc = None
            _vpn_active_name = ""
            finish_job(job_id, "error")
            return
        if save_creds and username and password:
            _save_vpn_creds(ovpn_path.name, username, password)
        _invalidate_vpn_cache()
        append_job_log(job_id, f"OpenVPN {'connected' if state['connected'] else 'started'} for {label}.")
        finish_job(job_id, "done")
    except Exception as exc:
        append_job_log(job_id, f"ERROR: {exc}")
        finish_job(job_id, "error")
    finally:
        if auth_file:
            try:
                p = Path(auth_file)
                if p.is_file():
                    p.write_bytes(b"\x00" * max(1, p.stat().st_size))
                    p.unlink(missing_ok=True)
            except OSError:
                pass
        username = ""
        password = ""


def execute_vpngate_connect_job(job_id: str, server_id: str) -> None:
    with _vpn_lock:
        b64_cfg = _vpngate_cache["configs"].get(server_id, "")
        srv = next((s for s in _vpngate_cache["servers"] if s["id"] == server_id), None)
    if not b64_cfg or not srv:
        append_job_log(job_id, "ERROR: Server expired from cache. Refresh the free server list and try again.")
        finish_job(job_id, "error")
        return
    raw_ovpn = base64.b64decode(b64_cfg).decode("utf-8", errors="replace")
    safe_ovpn = _sanitize_ovpn(raw_ovpn, add_legacy_ciphers=True)
    VPN_DIR.mkdir(parents=True, exist_ok=True)
    profile_name = f"Bonjohr-VPNGate-{srv['country_code']}-{srv['ip']}"
    ovpn_path = VPN_DIR / f"{profile_name}.ovpn"
    ovpn_path.write_text(safe_ovpn, encoding="utf-8")
    _start_win_ovpn_job(job_id, ovpn_path, profile_name)


def _find_bundled_vpn_msi(filename: str) -> Path | None:
    cand = BASE_DIR / "tools" / "vpn" / filename
    return cand if cand.is_file() and cand.stat().st_size > 100_000 else None


def execute_install_openvpn_job(job_id: str) -> None:
    if _find_openvpn_exe():
        append_job_log(job_id, "OpenVPN is already installed!")
        finish_job(job_id, "done", {"installed": True})
        return
    bundled_msi = _find_bundled_vpn_msi("openvpn-amd64.msi")
    if bundled_msi:
        append_job_log(job_id, f"Installing bundled OpenVPN ({bundled_msi.name}) offline...")
        rc = run_cmd_streaming(job_id, ["msiexec", "/i", str(bundled_msi), "/qn", "/norestart"], timeout=180)
        if _find_openvpn_exe():
            _invalidate_vpn_cache()
            append_job_log(job_id, "\nOpenVPN installed and ready! You can connect now.")
            finish_job(job_id, "done", {"installed": True})
            return
        append_job_log(job_id, f"Bundled MSI exited with {rc}; falling back to winget...")
    if not shutil.which("winget"):
        append_job_log(job_id, "ERROR: winget is not available on this Windows PC.")
        finish_job(job_id, "error", {"installed": False})
        return
    append_job_log(job_id, "Checking reachability of swupdate.openvpn.org...")
    try:
        req = urllib.request.Request(
            "https://swupdate.openvpn.org/community/releases/",
            method="HEAD",
            headers={"User-Agent": f"BonjohrOptimizer/{APP_VERSION}"},
        )
        with urllib.request.urlopen(req, timeout=5):
            pass
    except urllib.error.HTTPError:
        # Any HTTP status (e.g. 403/404 on directory index) proves the host IS reachable
        pass
    except Exception as exc:
        append_job_log(
            job_id,
            f"ERROR: Could not reach swupdate.openvpn.org ({exc}).\n"
            "Your ISP may be blocking OpenVPN download servers. Download the official OpenVPN installer when reachable, "
            "or install/use an official VPN app from the Installed Apps tab (e.g. Cloudflare WARP, NordVPN, Tailscale, Mullvad).",
        )
        finish_job(job_id, "error", {"installed": False, "unreachable": True})
        return
    append_job_log(job_id, "Installing official OpenVPN (includes Wintun/TAP network driver)...")
    rc = run_cmd_streaming(
        job_id,
        [
            "winget", "install", "--exact", "--id", "OpenVPNTechnologies.OpenVPN",
            "--silent", "--accept-package-agreements", "--accept-source-agreements",
            "--disable-interactivity",
        ],
        timeout=180,
    )
    if _find_openvpn_exe():
        _invalidate_vpn_cache()
        append_job_log(job_id, "\nOpenVPN installed and ready! You can connect now.")
        finish_job(job_id, "done", {"installed": True})
    else:
        append_job_log(job_id, f"\nOpenVPN install finished with exit code {rc}. Check Activity Log above.")
        finish_job(job_id, "error", {"installed": False, "exit_code": rc})


def _start_win_wg_job(job_id: str, conf_path: Path, stem: str) -> None:
    exe = _find_wireguard_exe()
    if not exe:
        bundled_msi = _find_bundled_vpn_msi("wireguard-amd64.msi")
        if bundled_msi:
            append_job_log(job_id, f"Installing bundled WireGuard ({bundled_msi.name}) offline...")
            run_cmd_streaming(job_id, ["msiexec", "/i", str(bundled_msi), "/qn", "/norestart"], timeout=120)
            exe = _find_wireguard_exe()
        if not exe:
            if not shutil.which("winget"):
                append_job_log(job_id, "ERROR: WireGuard is not installed and winget is unavailable.")
                finish_job(job_id, "error")
                return
            append_job_log(job_id, "WireGuard engine not found — installing official WireGuard automatically...")
            run_cmd_streaming(
                job_id,
                [
                    "winget", "install", "--exact", "--id", "WireGuard.WireGuard",
                    "--silent", "--accept-package-agreements", "--accept-source-agreements",
                    "--disable-interactivity",
                ],
                timeout=120,
            )
            exe = _find_wireguard_exe()
        if not exe:
            append_job_log(job_id, "ERROR: WireGuard installation failed. Check Activity Log.")
            finish_job(job_id, "error")
            return
    _stop_win_ovpn_proc()
    _stop_all_win_wg_tunnels()
    append_job_log(job_id, f"Starting WireGuard tunnel for {stem}...")
    rc = run_cmd_streaming(job_id, [exe, "/installtunnelservice", str(conf_path)], timeout=25)
    time.sleep(1.5)
    if rc == 0 and _is_wg_tunnel_active(stem):
        _invalidate_vpn_cache()
        append_job_log(job_id, f"WireGuard connected: {stem}")
        finish_job(job_id, "done")
    else:
        append_job_log(job_id, f"WireGuard tunnel did not start (rc={rc}). Check your .conf file.")
        finish_job(job_id, "error")


def execute_vpn_connect_job(job_id: str, mode: str, profile_uuid: str = "", cli: str = "", country: str = "", username: str = "", password: str = "", save_creds: bool = False) -> None:
    if mode == "nm":
        fp = (VPN_DIR / Path(profile_uuid).name).resolve()
        if not fp.is_file() or VPN_DIR.resolve() not in fp.parents:
            append_job_log(job_id, "ERROR: Profile not found.")
            finish_job(job_id, "error")
            return
        if fp.suffix.lower() == ".ovpn":
            if not username and not password:
                username, password = _load_vpn_creds(fp.name)
            _start_win_ovpn_job(job_id, fp, fp.stem, username=username, password=password, save_creds=save_creds)
        else:
            _start_win_wg_job(job_id, fp, fp.stem)
        return
    if mode == "cli":
        if cli == "nordvpn" and shutil.which("nordvpn"):
            cmd = ["nordvpn", "connect"]
            clean = country.strip()
            if clean:
                if not re.fullmatch(r"[A-Za-z0-9 _-]{1,40}", clean):
                    finish_job(job_id, "error")
                    return
                cmd.append(clean)
        elif cli == "warp-cli" and shutil.which("warp-cli"):
            cmd = ["warp-cli", "connect"]
        elif cli == "tailscale" and shutil.which("tailscale"):
            cmd = ["tailscale", "up"]
        elif cli == "mullvad" and shutil.which("mullvad"):
            cmd = ["mullvad", "connect"]
        else:
            append_job_log(job_id, f"ERROR: VPN CLI '{cli}' is not installed.")
            finish_job(job_id, "error")
            return
        rc = run_cmd_streaming(job_id, cmd, timeout=45)
        _invalidate_vpn_cache()
        finish_job(job_id, "done" if rc == 0 else "error")
        return
    finish_job(job_id, "error")


def execute_vpn_disconnect_job(job_id: str, cli: str = "") -> None:
    if cli:
        cmd_map = {"nordvpn": ["nordvpn", "disconnect"], "warp-cli": ["warp-cli", "disconnect"], "tailscale": ["tailscale", "down"], "mullvad": ["mullvad", "disconnect"]}
        cmd = cmd_map.get(cli)
        if not cmd or not shutil.which(cli):
            finish_job(job_id, "error")
            return
        rc = run_cmd_streaming(job_id, cmd, timeout=30)
        _invalidate_vpn_cache()
        finish_job(job_id, "done" if rc == 0 else "error")
        return
    _stop_win_ovpn_proc()
    _stop_all_win_wg_tunnels()
    for c in _detect_vpn_clis():
        if c["connected"] and c["id"] in ("nordvpn", "warp-cli", "mullvad"):
            run_cmd_streaming(job_id, [c["id"], "disconnect"], timeout=30)
    _invalidate_vpn_cache()
    append_job_log(job_id, "VPN disconnected.")
    finish_job(job_id, "done")


def import_vpn_via_dialog() -> tuple[bool, int, dict[str, Any]]:
    ps = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "[System.Windows.Forms.Application]::EnableVisualStyles(); "
        "$owner = New-Object System.Windows.Forms.Form; "
        "$owner.TopMost = $true; $owner.ShowInTaskbar = $false; "
        "$owner.StartPosition = 'CenterScreen'; $owner.Width = 0; $owner.Height = 0; "
        "$owner.Opacity = 0; "
        "$dlg = New-Object System.Windows.Forms.OpenFileDialog; "
        "$dlg.Title = 'Import VPN Config (.ovpn / .conf)'; "
        "$dlg.Filter = 'VPN Config (*.ovpn;*.conf)|*.ovpn;*.conf|All Files (*.*)|*.*'; "
        "$dlg.CheckFileExists = $true; "
        "$owner.Show(); $owner.Activate(); "
        "$res = $dlg.ShowDialog($owner); "
        "$owner.Close(); $owner.Dispose(); "
        "if ($res -eq [System.Windows.Forms.DialogResult]::OK) { [Console]::Out.Write($dlg.FileName) }"
    )
    rc, out, err = run_cmd(
        ["powershell", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-Command", ps],
        timeout=120,
    )
    if rc != 0:
        return False, 500, {"error": f"Could not open file picker: {err or 'unknown error'}"}
    chosen = out.strip()
    if not chosen:
        return True, 200, {"ok": False, "cancelled": True}
    fp = Path(chosen)
    if not fp.is_file():
        return False, 404, {"error": "Selected file not found."}
    if fp.suffix.lower() not in (".ovpn", ".conf"):
        return False, 400, {"error": "Only .ovpn and .conf files are supported."}
    try:
        if fp.stat().st_size > 256 * 1024:
            return False, 400, {"error": "Config file is empty or exceeds 256 KB."}
        content = fp.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return False, 500, {"error": f"Could not read file: {exc}"}
    return import_vpn_profile(fp.stem, fp.name, content)


def import_vpn_profile(name: str, filename: str, content: str) -> tuple[bool, int, dict[str, Any]]:
    if not content or len(content.encode("utf-8")) > 256 * 1024:
        return False, 400, {"error": "Config file is empty or exceeds 256 KB."}
    ext = Path(filename or "").suffix.lower()
    if ext not in (".ovpn", ".conf"):
        return False, 400, {"error": "Only .ovpn and .conf files are supported."}
    cleaned = _sanitize_ovpn(content) if ext == ".ovpn" else content.replace("\r\n", "\n")
    slug = _safe_vpn_slug(name or Path(filename).stem)
    VPN_DIR.mkdir(parents=True, exist_ok=True)
    dst = VPN_DIR / f"{slug}{ext}"
    dst.write_text(cleaned, encoding="utf-8")
    return True, 200, {"ok": True, "name": slug, "type": "openvpn" if ext == ".ovpn" else "wireguard", "message": f"Saved {slug}{ext}."}


def delete_vpn_profile(profile_uuid: str) -> tuple[bool, int, dict[str, Any]]:
    fp = (VPN_DIR / Path(profile_uuid).name).resolve()
    if not fp.is_file() or VPN_DIR.resolve() not in fp.parents:
        return False, 404, {"error": "VPN profile not found."}
    fp.unlink(missing_ok=True)
    _delete_vpn_creds(fp.name)
    return True, 200, {"ok": True, "message": f"Removed {fp.stem}."}


# ---------------------------------------------------------------------------
# Protection & Privacy Monitor (Camera/Mic ConsentStore + Firewall status)
# ---------------------------------------------------------------------------
def _filetime_to_str(ft: int) -> str:
    if not ft or ft <= 116444736000000000:
        return "-"
    try:
        ts = (ft - 116444736000000000) / 10_000_000.0
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))
    except (OSError, ValueError, OverflowError):
        return "-"


def _friendly_win_cap_name(sub_name: str, non_packaged: bool) -> str:
    if non_packaged:
        decoded = sub_name.replace("#", "\\")
        return Path(decoded).name or sub_name
    return sub_name.split("_", 1)[0]


def _read_win_consent_store(device: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if winreg is None:
        return items
    base_key = rf"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\{device}"
    def scan(path: str, non_packaged: bool) -> None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
                idx = 0
                while True:
                    try:
                        sub = winreg.EnumKey(k, idx)
                        idx += 1
                    except OSError:
                        break
                    if not non_packaged and sub.lower() == "nonpackaged":
                        scan(path + r"\NonPackaged", True)
                        continue
                    try:
                        with winreg.OpenKey(k, sub) as sk:
                            try:
                                val, _ = winreg.QueryValueEx(sk, "Value")
                            except OSError:
                                val = "Allow"
                            try:
                                start_ft, _ = winreg.QueryValueEx(sk, "LastUsedTimeStart")
                                start_ft = int(start_ft or 0)
                            except (OSError, ValueError, TypeError):
                                start_ft = 0
                            try:
                                stop_ft, _ = winreg.QueryValueEx(sk, "LastUsedTimeStop")
                                stop_ft = int(stop_ft or 0)
                            except (OSError, ValueError, TypeError):
                                stop_ft = 0
                            name = _friendly_win_cap_name(sub, non_packaged)
                            if _is_excluded_startup_entry(name, sub):
                                continue
                            active = start_ft > 0 and stop_ft == 0
                            allowed = str(val).lower() != "deny"
                            items.append({
                                "name": name,
                                "device": device,
                                "active": active,
                                "pid": 0,
                                "detail": ("Allowed" if allowed else "Blocked") + (" · Desktop app" if non_packaged else " · Store app"),
                                "last_used": "Now" if active else _filetime_to_str(stop_ft or start_ft),
                                "allowed": allowed,
                                "can_toggle": (device == "webcam"),
                                "app_id": sub,
                                "non_packaged": non_packaged,
                                "_sort_ts": max(start_ft, stop_ft),
                            })
                    except OSError:
                        continue
        except OSError:
            return
    scan(base_key, False)
    items.sort(key=lambda x: (not x["active"], -x.pop("_sort_ts", 0), x["name"].lower()))
    return items


def _is_global_win_camera_allowed() -> bool:
    if winreg is None:
        return True
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\webcam") as k:
            val, _ = winreg.QueryValueEx(k, "Value")
            return str(val).lower() != "deny"
    except OSError:
        return True


def toggle_camera_permission(app_id: str, allow: bool, non_packaged: bool = False) -> tuple[bool, int, dict[str, Any]]:
    if winreg is None:
        return False, 400, {"error": "Windows Registry is unavailable."}
    if not app_id or ".." in app_id or _is_excluded_startup_entry(app_id, app_id):
        return False, 400, {"error": "Invalid app identifier."}
    sub_path = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\webcam"
    if non_packaged:
        sub_path += r"\NonPackaged"
    full_path = f"{sub_path}\\{app_id}"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, full_path, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "Value", 0, winreg.REG_SZ, "Allow" if allow else "Deny")
        state = "enabled" if allow else "disabled"
        return True, 200, {"ok": True, "message": f"Camera {state} for {_friendly_win_cap_name(app_id, non_packaged)}."}
    except OSError as exc:
        return False, 500, {"error": f"Could not update camera permission: {exc}"}


def toggle_global_camera(allow: bool) -> tuple[bool, int, dict[str, Any]]:
    if winreg is None:
        return False, 400, {"error": "Windows Registry is unavailable."}
    path = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\webcam"
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "Value", 0, winreg.REG_SZ, "Allow" if allow else "Deny")
        return True, 200, {"ok": True, "allowed": allow, "message": f"Camera access {'enabled' if allow else 'disabled'} for all apps."}
    except OSError as exc:
        return False, 500, {"error": f"Could not update global camera setting: {exc}"}


def _is_global_win_mic_allowed() -> bool:
    if winreg is None:
        return True
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone") as k:
            val, _ = winreg.QueryValueEx(k, "Value")
            return str(val).lower() != "deny"
    except OSError:
        return True


def toggle_mic_permission(app_id: str, allow: bool, non_packaged: bool = False) -> tuple[bool, int, dict[str, Any]]:
    if winreg is None:
        return False, 400, {"error": "Windows Registry is unavailable."}
    if not app_id or ".." in app_id or _is_excluded_startup_entry(app_id, app_id):
        return False, 400, {"error": "Invalid app identifier."}
    sub_path = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
    if non_packaged:
        sub_path += r"\NonPackaged"
    full_path = f"{sub_path}\\{app_id}"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, full_path, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "Value", 0, winreg.REG_SZ, "Allow" if allow else "Deny")
        state = "enabled" if allow else "disabled"
        return True, 200, {"ok": True, "message": f"Microphone {state} for {_friendly_win_cap_name(app_id, non_packaged)}."}
    except OSError as exc:
        return False, 500, {"error": f"Could not update microphone permission: {exc}"}


def toggle_global_mic(allow: bool) -> tuple[bool, int, dict[str, Any]]:
    if winreg is None:
        return False, 400, {"error": "Windows Registry is unavailable."}
    path = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "Value", 0, winreg.REG_SZ, "Allow" if allow else "Deny")
        return True, 200, {"ok": True, "allowed": allow, "message": f"Microphone access {'enabled' if allow else 'disabled'} for all apps."}
    except OSError as exc:
        return False, 500, {"error": f"Could not update global microphone setting: {exc}"}


def get_privacy_status() -> dict[str, Any]:
    cam_apps = _read_win_consent_store("webcam")
    mic_apps = _read_win_consent_store("microphone")
    for c in cam_apps:
        c["device"] = "camera"
    for m in mic_apps:
        m["device"] = "microphone"
    cam_active = [x for x in cam_apps if x["active"]]
    mic_active = [x for x in mic_apps if x["active"]]
    return {
        "platform": "windows",
        "camera_active": cam_active,
        "mic_active": mic_active,
        "camera_apps": cam_apps,
        "mic_apps": mic_apps,
        "camera_count": len(cam_active),
        "mic_count": len(mic_active),
        "global_camera_allowed": _is_global_win_camera_allowed(),
        "global_mic_allowed": _is_global_win_mic_allowed(),
    }


def _get_win_firewall_state() -> tuple[bool, str]:
    rc, out, _ = run_ps(
        "try { $p = Get-NetFirewallProfile -ErrorAction Stop; "
        "$on = ($p | Where-Object { $_.Enabled }).Count; "
        "\"$on/$($p.Count)\" } catch { 'unknown' }",
        timeout=6,
    )
    if rc == 0 and out and "/" in out:
        try:
            on_s, total_s = out.strip().split("/", 1)
            on_n, total_n = int(on_s), int(total_s)
            return on_n > 0, ("Enabled" if on_n == total_n else f"{on_n}/{total_n} profiles on" if on_n > 0 else "Disabled")
        except ValueError:
            pass
    return False, "Unknown"


def get_protection_status() -> dict[str, Any]:
    fw_ok, fw_state = get_cached("win_firewall", 30.0, _get_win_firewall_state)
    return {
        "platform": "windows",
        "firewall_enabled": fw_ok,
        "firewall_state": fw_state,
        "secure_boot": get_cached("secure_boot", 30.0, get_secure_boot_state),
        "privacy": get_privacy_status(),
    }


def _get_hardware_specs_uncached() -> dict[str, Any]:
    cpu = platform.processor() or "Unknown CPU"
    board = "Unknown"
    ram_info = f"{format_bytes(read_meminfo()['total'])}"
    storage = ", ".join(f"{d['name']} ({format_bytes(d['total'])})" for d in get_all_disks())
    gpu = read_gpu()
    gpu_str = f"{gpu['name']} ({gpu['vram_total_mb']} MB VRAM · Driver {gpu['driver']})" if gpu else "No NVIDIA GPU detected"

    ps_script = (
        "$cpu = (Get-CimInstance Win32_Processor | Select-Object -First 1).Name; "
        "$bb = Get-CimInstance Win32_BaseBoard | Select-Object -First 1; "
        "$mems = @(Get-CimInstance Win32_PhysicalMemory); "
        "$mCount = $mems.Count; "
        "$mSpeed = ($mems | Select-Object -First 1).Speed; "
        "$mType = ($mems | Select-Object -First 1).SMBIOSMemoryType; "
        "$disks = @(Get-PhysicalDisk | Select-Object -ExpandProperty FriendlyName); "
        "@{cpu=$cpu; board=\"$($bb.Manufacturer) $($bb.Product)\"; ramCount=$mCount; ramSpeed=$mSpeed; ramType=$mType; disks=$disks} | ConvertTo-Json -Compress"
    )
    rc, out, _ = run_ps(ps_script, timeout=10)
    if rc == 0 and out:
        try:
            d = json.loads(out)
            if d.get("cpu"):
                cpu = str(d["cpu"]).strip()
            if d.get("board") and str(d["board"]).strip():
                board = str(d["board"]).strip()
            ddr_map = {24: "DDR3", 26: "DDR4", 34: "DDR5"}
            ddr = ddr_map.get(int(d.get("ramType") or 0), "")
            spd = int(d.get("ramSpeed") or 0)
            cnt = int(d.get("ramCount") or 0)
            parts = [format_bytes(read_meminfo()["total"])]
            if ddr:
                parts.append(ddr)
            if spd:
                parts.append(f"{spd} MHz")
            if cnt:
                parts.append(f"({cnt} stick{'s' if cnt != 1 else ''})")
            ram_info = " ".join(parts)
            if isinstance(d.get("disks"), list) and d["disks"]:
                storage = ", ".join(str(x).strip() for x in d["disks"] if x)
        except Exception:
            pass
    return {
        "cpu": cpu,
        "gpu": gpu_str,
        "gpu_driver": gpu["driver"] if gpu else "",
        "ram": ram_info,
        "motherboard": board,
        "storage": storage,
        "os": get_health().get("rpm_ostree", platform.platform()),
    }


def get_hardware_specs() -> dict[str, Any]:
    return get_cached("hw_specs", 60.0, _get_hardware_specs_uncached)


def _run_ping_series(host: str, count: int = 10) -> dict[str, Any]:
    rc, out, _ = run_cmd(["ping", "-n", str(count), "-w", "1000", host], timeout=count * 2 + 4)
    times = [float(x) for x in re.findall(r"time[=<]([0-9.]+)\s*ms", out or "", re.IGNORECASE)]
    lost_m = re.search(r"Lost\s*=\s*(\d+)\s*\((\d+)%", out or "", re.IGNORECASE)
    loss_pct = float(lost_m.group(2)) if lost_m else (100.0 if not times else round(((count - len(times)) / count) * 100.0, 1))
    if not times:
        return {"host": host, "avg_ms": None, "min_ms": None, "max_ms": None, "jitter_ms": None, "loss_pct": loss_pct}
    diffs = [abs(times[i] - times[i - 1]) for i in range(1, len(times))]
    jitter = round(sum(diffs) / len(diffs), 1) if diffs else 0.0
    return {
        "host": host,
        "avg_ms": round(sum(times) / len(times), 1),
        "min_ms": round(min(times), 1),
        "max_ms": round(max(times), 1),
        "jitter_ms": jitter,
        "loss_pct": loss_pct,
    }


def _find_smartctl() -> str | None:
    bundled = BASE_DIR / "tools" / "smartctl" / "smartctl.exe"
    if bundled.is_file():
        return str(bundled)
    p = shutil.which("smartctl")
    if p:
        return p
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
        cand = Path(base) / "smartmontools" / "bin" / "smartctl.exe"
        if cand.is_file():
            return str(cand)
    return None


def _get_storage_health_uncached() -> dict[str, Any]:
    is_admin = False
    if os.name == "nt":
        try:
            is_admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            pass
    script = (
        "Get-PhysicalDisk | ForEach-Object { "
        "$r = $_ | Get-StorageReliabilityCounter -ErrorAction SilentlyContinue; "
        "[PSCustomObject]@{ "
        "dev=$_.DeviceId; name=$_.FriendlyName; bus=$_.BusType; media=$_.MediaType; "
        "health=$_.HealthStatus; size_gb=[math]::Round($_.Size / 1GB, 0); "
        "temp_c=if ($r -and $r.Temperature -gt 0) { [int]$r.Temperature } else { $null }; "
        "wear_pct=if ($r -and $r.Wear -ne $null) { [int]$r.Wear } else { $null }; "
        "power_hours=if ($r -and $r.PowerOnHours -ne $null) { [int]$r.PowerOnHours } else { $null }; "
        "read_err=if ($r -and $r.ReadErrorsUncorrected -ne $null) { [int]$r.ReadErrorsUncorrected } else { $null } "
        "} } | ConvertTo-Json -Compress"
    )
    rc, out, _ = run_ps(script, timeout=12)
    smartctl_exe = _find_smartctl()
    has_smartctl = bool(smartctl_exe)
    drives: list[dict[str, Any]] = []
    if rc == 0 and out:
        try:
            raw = json.loads(out)
            if isinstance(raw, dict):
                raw = [raw]
            for d in raw:
                media = str(d.get("media") or "")
                wear = d.get("wear_pct")
                life_pct: int | None = None
                source = "windows"
                temp_c = int(d["temp_c"]) if isinstance(d.get("temp_c"), (int, float)) else None
                power_hours = int(d["power_hours"]) if isinstance(d.get("power_hours"), (int, float)) else None
                read_err = int(d["read_err"]) if isinstance(d.get("read_err"), (int, float)) else None
                tbw_gb: float | None = None
                perf_pct: int = 100 if str(d.get("health") or "").lower() == "healthy" else 70
                # Prefer true SMART data from smartctl (Hard Disk Sentinel style)
                dev_id = str(d.get("dev") or "")
                if smartctl_exe and is_admin and dev_id.isdigit():
                    rc_s, s_out, _ = run_cmd([smartctl_exe, "-j", "-H", "-A", f"/dev/pd{dev_id}"], timeout=8)
                    if s_out:
                        try:
                            sd = json.loads(s_out)
                            if sd.get("temperature", {}).get("current"):
                                temp_c = int(sd["temperature"]["current"])
                            if sd.get("power_on_time", {}).get("hours"):
                                power_hours = int(sd["power_on_time"]["hours"])
                            nvme_log = sd.get("nvme_smart_health_information_log") or {}
                            if "data_units_written" in nvme_log:
                                tbw_gb = round((int(nvme_log["data_units_written"]) * 512000) / (1024 ** 3), 1)
                            if "percentage_used" in nvme_log:
                                life_pct = max(0, min(100, 100 - int(nvme_log["percentage_used"])))
                                source = "smartctl"
                            if "media_errors" in nvme_log:
                                me = int(nvme_log["media_errors"])
                                read_err = me
                                if me > 0:
                                    perf_pct = max(10, perf_pct - min(60, me * 10))
                            if life_pct is None:
                                table = sd.get("ata_smart_attributes", {}).get("table") or []
                                # SATA SSD remaining life attributes
                                if media.upper() != "HDD":
                                    for attr in table:
                                        if attr.get("id") in (202, 231, 177, 233) and isinstance(attr.get("value"), int):
                                            val = int(attr["value"])
                                            if attr.get("id") == 202 and isinstance(attr.get("raw", {}).get("value"), int):
                                                rv = int(attr["raw"]["value"])
                                                life_pct = max(0, min(100, 100 - rv)) if 0 <= rv <= 100 else max(0, min(100, val))
                                            else:
                                                life_pct = max(0, min(100, val))
                                            source = "smartctl"
                                            break
                                # HDD health estimate based on bad/pending/uncorrectable sectors
                                if life_pct is None and table:
                                    bad = 0
                                    for attr in table:
                                        if attr.get("id") in (5, 197, 198):
                                            rv = int((attr.get("raw") or {}).get("value") or 0)
                                            bad += max(0, rv)
                                    life_pct = max(0, 100 - min(100, bad * 5))
                                    perf_pct = max(20, 100 - min(80, bad * 4))
                                    source = "smartctl"
                                    if read_err is None:
                                        read_err = bad
                        except Exception:
                            pass
                # Fallback to Windows Wear only for SSD/NVMe when > 0
                if life_pct is None and media.upper() != "HDD" and isinstance(wear, (int, float)) and int(wear) > 0:
                    life_pct = max(0, min(100, 100 - int(wear)))
                    source = "windows"
                drives.append({
                    "name": str(d.get("name") or "Drive"),
                    "bus": str(d.get("bus") or ""),
                    "media": media,
                    "health": str(d.get("health") or "Unknown"),
                    "size_gb": int(d.get("size_gb") or 0),
                    "temp_c": temp_c,
                    "life_pct": life_pct,
                    "perf_pct": perf_pct,
                    "power_hours": power_hours,
                    "read_err": read_err,
                    "tbw_gb": tbw_gb,
                    "source": source,
                })
        except Exception:
            pass
    return {"drives": drives, "is_admin": is_admin, "has_smartctl": has_smartctl}


def get_storage_health() -> dict[str, Any]:
    return get_cached("storage_health", 45.0, _get_storage_health_uncached)


def execute_network_repair_job(job_id: str) -> None:
    steps = [
        ("Flushing DNS cache", ["ipconfig", "/flushdns"]),
        ("Registering DNS", ["ipconfig", "/registerdns"]),
        ("Resetting Winsock catalog", ["netsh", "winsock", "reset"]),
        ("Resetting TCP/IP stack", ["netsh", "int", "ip", "reset"]),
    ]
    errors = 0
    for label, cmd in steps:
        append_job_log(job_id, f"\n--- {label} ---")
        rc = run_cmd_streaming(job_id, cmd, timeout=30)
        if rc != 0:
            errors += 1
    append_job_log(
        job_id,
        "\nNetwork repair finished! Restart Windows if Winsock/TCP-IP reset succeeded."
        if errors == 0
        else "\nSome steps needed Administrator privileges — use Restart as Admin for full repair.",
    )
    finish_job(job_id, "done" if errors < len(steps) else "error", {"errors": errors})


def execute_ping_stability_job(job_id: str) -> None:
    append_job_log(job_id, "Sending 10 ping packets to 1.1.1.1 and 8.8.8.8...")
    results = {}
    def probe(label: str, ip: str) -> None:
        results[label] = _run_ping_series(ip, count=10)
    t1 = threading.Thread(target=probe, args=("cloudflare", "1.1.1.1"), daemon=True)
    t2 = threading.Thread(target=probe, args=("google", "8.8.8.8"), daemon=True)
    t1.start(); t2.start(); t1.join(); t2.join()
    for label in ("cloudflare", "google"):
        r = results[label]
        if r["avg_ms"] is None:
            append_job_log(job_id, f"{label.capitalize():10s} ({r['host']}): TIMEOUT · {r['loss_pct']:.0f}% packet loss")
        else:
            append_job_log(
                job_id,
                f"{label.capitalize():10s} ({r['host']}): avg {r['avg_ms']} ms · min {r['min_ms']} / max {r['max_ms']} ms · jitter {r['jitter_ms']} ms · loss {r['loss_pct']:.0f}%",
            )
    finish_job(job_id, "done", results)


def execute_dns_benchmark_job(job_id: str) -> None:
    append_job_log(job_id, "Benchmarking public DNS resolvers in parallel...")
    pings = _parallel_dns_pings()
    valid: list[tuple[float, str]] = []
    for k, (ip, _) in _DNS_PRESETS.items():
        ms = pings.get(k)
        append_job_log(job_id, f"  {k.capitalize():10s} ({ip:15s}): {f'{ms} ms' if ms is not None else 'timeout'}")
        if ms is not None:
            valid.append((ms, k))
    if not valid:
        append_job_log(job_id, "No DNS servers responded.")
        finish_job(job_id, "error")
        return
    valid.sort(key=lambda x: x[0])
    best_ms, best_preset = valid[0]
    append_job_log(job_id, f"\nFastest: {best_preset.capitalize()} ({best_ms} ms). Applying...")
    execute_dns_switch_job(job_id, best_preset)


def execute_optimize_internet_job(job_id: str) -> None:
    run_cmd_streaming(job_id, ["ipconfig", "/flushdns"], timeout=15)
    cf = _win_ping_ms("1.1.1.1")
    gg = _win_ping_ms("8.8.8.8")
    append_job_log(job_id, f"Cloudflare (1.1.1.1): {f'{cf} ms' if cf is not None else 'timeout'}")
    append_job_log(job_id, f"Google (8.8.8.8):     {f'{gg} ms' if gg is not None else 'timeout'}")
    finish_job(job_id, "done")


def execute_gamemode_job(job_id: str, power_profile: bool, trim_ram: bool, flush_dns: bool, close_pids: list[int]) -> None:
    if close_pids:
        _, _, msg = force_stop_processes(close_pids, force=True, label="selected apps")
        append_job_log(job_id, msg)
    if power_profile:
        if _is_laptop_win():
            append_job_log(job_id, "Laptop detected — skipping Ultimate Performance power plan.")
        else:
            ult_guid = _resolve_power_plan_guid("e9a42b02-d5df-448d-aa00-03f14749eb61", allow_create_ultimate=True)
            if ult_guid:
                run_cmd_streaming(job_id, ["powercfg", "/setactive", ult_guid], timeout=15)
                with _cache_lock:
                    _static_cache.pop("power_profile", None)
            else:
                append_job_log(job_id, "Could not add or activate Ultimate Performance plan.")
    if flush_dns:
        run_cmd_streaming(job_id, ["ipconfig", "/flushdns"], timeout=15)
    if trim_ram:
        trim_windows_working_sets(job_id)
    append_job_log(job_id, "\nGame Mode boost complete!")
    finish_job(job_id, "done")


def analyze_storage(target_str: str = "") -> dict[str, Any]:
    target = Path(target_str).resolve() if target_str else HOME
    if not target.is_dir():
        target = HOME
    folders, files = [], []
    try:
        for entry in target.iterdir():
            if entry.is_symlink() or "digitalzen" in entry.name.lower():
                continue
            try:
                if entry.is_dir():
                    sz = dir_size(entry)
                    folders.append({"name": entry.name, "path": str(entry), "size_bytes": sz, "size_human": format_bytes(sz), "kind": "folder", "safe_delete": True})
                elif entry.is_file():
                    sz = entry.stat().st_size
                    files.append({"name": entry.name, "path": str(entry), "size_bytes": sz, "size_human": format_bytes(sz), "kind": "file", "safe_delete": True})
            except OSError:
                continue
    except OSError:
        pass
    folders.sort(key=lambda x: x["size_bytes"], reverse=True)
    files.sort(key=lambda x: x["size_bytes"], reverse=True)
    roots = [{"label": "Home", "path": str(HOME)}] + [{"label": d["name"], "path": d["mount"]} for d in get_all_disks()]
    parent = str(target.parent) if target.parent != target else ""
    return {"path": str(target), "parent": parent, "roots": roots, "folders": folders[:25], "files": files[:25]}


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


_IMAGE_PREVIEW_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".avif"}
_net_speed_lock = threading.Lock()
_prev_net_sample: tuple[float, int, int] | None = None
_last_net_speed: dict[str, Any] = {"rx_bps": 0.0, "tx_bps": 0.0, "rx_human": "0 B/s", "tx_human": "0 B/s"}


def _read_net_totals_win() -> tuple[int, int]:
    if os.name != "nt":
        return 0, 0
    rc, out, _ = run_cmd(["netstat", "-e"], timeout=4)
    if rc != 0 or not out:
        return 0, 0
    for line in out.splitlines():
        if line.strip().lower().startswith("bytes"):
            parts = line.split()
            if len(parts) >= 3 and parts[1].isdigit() and parts[2].isdigit():
                return int(parts[1]), int(parts[2])
    return 0, 0


def _read_active_net_apps_win() -> list[dict[str, Any]]:
    if os.name != "nt" or not shutil.which("powershell"):
        return []
    ps = (
        "Get-NetTCPConnection -State Established -ErrorAction SilentlyContinue | "
        "Where-Object { $_.RemoteAddress -notmatch '^(127\\.|::1$)' } | "
        "Select-Object OwningProcess,RemoteAddress,RemotePort | ConvertTo-Json -Compress"
    )
    rc, out, _ = run_cmd(["powershell", "-NoProfile", "-Command", ps], timeout=5)
    if rc != 0 or not out.strip():
        return []
    try:
        raw = json.loads(out)
        conns = raw if isinstance(raw, list) else [raw]
    except json.JSONDecodeError:
        return []
    pid_names = dict(_enum_win_pids())
    merged: dict[str, dict[str, Any]] = {}
    for c in conns:
        pid = int(c.get("OwningProcess") or 0)
        raw_name = str(pid_names.get(pid) or f"PID {pid}")
        low = raw_name.lower().removesuffix(".exe")
        if "digitalzen" in low or pid <= 4:
            continue
        display = _WIN_APP_NAME_MAP.get(low) or raw_name.removesuffix(".exe")
        remote = f"{c.get('RemoteAddress')}:{c.get('RemotePort')}"
        m = merged.get(display)
        if not m:
            merged[display] = {"name": display, "pid": pid, "connections": 1, "remote_sample": remote}
        else:
            m["connections"] += 1
    res = list(merged.values())
    res.sort(key=lambda x: (-x["connections"], x["name"].lower()))
    return res[:20]


def get_live_network_info() -> dict[str, Any]:
    global _prev_net_sample, _last_net_speed
    now = time.monotonic()
    rx, tx = _read_net_totals_win()
    with _net_speed_lock:
        if _prev_net_sample is not None:
            dt = now - _prev_net_sample[0]
            drx = max(0, rx - _prev_net_sample[1])
            dtx = max(0, tx - _prev_net_sample[2])
            if dt >= 0.4:
                rx_bps = drx / dt
                tx_bps = dtx / dt
                _last_net_speed = {
                    "rx_bps": round(rx_bps, 1),
                    "tx_bps": round(tx_bps, 1),
                    "rx_human": f"{format_bytes(rx_bps)}/s",
                    "tx_human": f"{format_bytes(tx_bps)}/s",
                }
                _prev_net_sample = (now, rx, tx)
        else:
            _prev_net_sample = (now, rx, tx)
        speed = dict(_last_net_speed)
    apps = get_cached("live_net_apps", 2.5, _read_active_net_apps_win)
    return {
        **speed,
        "total_rx_bytes": rx,
        "total_tx_bytes": tx,
        "apps": apps,
    }


def _fmt_duration(sec: float) -> str:
    if sec >= 60:
        m = int(sec // 60)
        s = sec - m * 60
        return f"{m}m {s:.1f}s"
    if sec < 1.0:
        return f"{int(round(sec * 1000))} ms"
    return f"{sec:.2f}s"


def _get_boot_time_uncached() -> dict[str, Any]:
    if os.name == "nt" and shutil.which("powershell"):
        ps = (
            "try { "
            "$e = Get-WinEvent -FilterHashtable @{LogName='Microsoft-Windows-Diagnostics-Performance/Operational';Id=100} -MaxEvents 1 -ErrorAction Stop; "
            "$x = [xml]$e.ToXml(); "
            "$m = @{}; foreach($d in $x.Event.EventData.Data){$m[$d.Name]=$d.'#text'}; "
            "@{boot=[double]$m['BootTime'];main=[double]$m['MainPathBootTime'];post=[double]$m['BootPostBootTime']} | ConvertTo-Json -Compress "
            "} catch { '' }"
        )
        rc, out, _ = run_cmd(["powershell", "-NoProfile", "-Command", ps], timeout=8)
        if rc == 0 and out.strip():
            try:
                data = json.loads(out.strip())
                total_sec = float(data.get("boot") or 0) / 1000.0
                main_sec = float(data.get("main") or 0) / 1000.0
                post_sec = float(data.get("post") or 0) / 1000.0
                if total_sec > 0:
                    return {
                        "total_sec": round(total_sec, 2),
                        "total_human": _fmt_duration(total_sec),
                        "summary": f"Last Windows boot finished in {_fmt_duration(total_sec)} (main path {_fmt_duration(main_sec)}, post-boot {_fmt_duration(post_sec)}).",
                        "breakdown": [
                            {"label": "Main Path", "sec": round(main_sec, 2), "human": _fmt_duration(main_sec)},
                            {"label": "Post-Boot", "sec": round(post_sec, 2), "human": _fmt_duration(post_sec)},
                        ],
                        "slow_services": [],
                    }
            except (json.JSONDecodeError, ValueError):
                pass
    return {
        "total_sec": 0.0,
        "total_human": "—",
        "summary": "Windows boot diagnostics event log unavailable.",
        "breakdown": [],
        "slow_services": [],
    }


def get_boot_time_info() -> dict[str, Any]:
    return get_cached("boot_time_info", 60.0, _get_boot_time_uncached)


def scan_downloads_and_dupes() -> dict[str, Any]:
    dl = HOME / "Downloads"
    exts = {".exe", ".msi", ".zip", ".7z", ".iso", ".appimage", ".rpm", ".deb", ".gz", ".xz"}
    installers, by_size = [], {}
    if dl.is_dir():
        for entry in dl.iterdir():
            if not entry.is_file() or "digitalzen" in entry.name.lower() or "bonjohr" in entry.name.lower():
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            if entry.suffix.lower() in exts:
                installers.append({"name": entry.name, "path": str(entry), "size_bytes": st.st_size, "size_human": format_bytes(st.st_size), "mtime": int(st.st_mtime)})
            if st.st_size >= 1024:
                by_size.setdefault(st.st_size, []).append(entry)
    dupes = []
    for sz, paths in by_size.items():
        if len(paths) < 2:
            continue
        by_hash: dict[str, list[dict[str, Any]]] = {}
        for p in paths:
            try:
                by_hash.setdefault(_file_sha256(p), []).append({
                    "name": p.name,
                    "path": str(p),
                    "mtime": int(p.stat().st_mtime),
                    "is_image": p.suffix.lower() in _IMAGE_PREVIEW_EXTS,
                })
            except OSError:
                continue
        for dig, grp in by_hash.items():
            if len(grp) >= 2:
                grp.sort(key=lambda x: x["mtime"])
                dupes.append({"hash": dig[:12], "size_bytes": sz, "size_human": format_bytes(sz), "reclaimable_bytes": sz * (len(grp) - 1), "reclaimable_human": format_bytes(sz * (len(grp) - 1)), "files": grp})
    installers.sort(key=lambda x: x["size_bytes"], reverse=True)
    dupes.sort(key=lambda x: x["reclaimable_bytes"], reverse=True)
    return {"downloads_dir": str(dl), "installers": installers, "duplicates": dupes, "installer_total_human": format_bytes(sum(i["size_bytes"] for i in installers)), "duplicate_total_human": format_bytes(sum(d["reclaimable_bytes"] for d in dupes))}


def scan_orphan_leftovers() -> list[dict[str, Any]]:
    # On Windows, list folders in APPDATA/LOCALAPPDATA that aren't core Windows dirs or known installed apps
    installed = {re.sub(r"[^a-z0-9]+", "", a["name"].lower()) for a in list_installed_apps().get("flatpak", [])}
    if not installed:
        return []
    orphans = []
    for root in (APPDATA, LOCALAPPDATA):
        if not root.is_dir():
            continue
        for entry in root.iterdir():
            if not entry.is_dir() or entry.is_symlink():
                continue
            low = entry.name.lower()
            clean = re.sub(r"[^a-z0-9]+", "", low)
            if low in _WIN_SAFE_DIR_DENYLIST or "digitalzen" in low or "bonjohr" in low or len(clean) < 4:
                continue
            if not any(clean in inst or inst in clean for inst in installed if len(inst) >= 4):
                sz = dir_size(entry)
                if sz > 1024 * 1024:
                    orphans.append({"id": entry.name, "path": str(entry), "size_bytes": sz, "size_human": format_bytes(sz)})
    orphans.sort(key=lambda x: x["size_bytes"], reverse=True)
    return orphans[:40]


_staged_lock = threading.Lock()
_staged_update: dict[str, Any] | None = None


def _download_and_extract_zip_update(job_id: str) -> tuple[Path, Path, str] | None:
    with _app_settings._lock:
        raw_url = _app_settings._config.get("update_url", "").strip()
    gh_repo = _extract_github_repo(raw_url) or _detect_git_github_repo() or DEFAULT_GITHUB_REPO
    api_url = (
        f"https://api.github.com/repos/{gh_repo}/releases/latest"
        if gh_repo
        else raw_url
    )
    if not api_url or not api_url.startswith("https://"):
        append_job_log(job_id, "ERROR: No valid GitHub repo or update URL configured.")
        finish_job(job_id, "error", {"reason": "no_url"})
        return None

    append_job_log(job_id, f"Checking latest release from {gh_repo or api_url}...")
    data: dict[str, Any] | None = None
    try:
        req = urllib.request.Request(
            api_url,
            headers={
                "User-Agent": f"BonjohrOptimizer/{APP_VERSION}",
                "Accept": "application/vnd.github+json",
            },
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read(256 * 1024).decode("utf-8", errors="replace"))
    except Exception as exc:
        if gh_repo and shutil.which("gh"):
            rc_gh, out_gh, _ = run_cmd(["gh", "api", f"repos/{gh_repo}/releases/latest"], timeout=12)
            if rc_gh == 0 and out_gh:
                try:
                    data = json.loads(out_gh)
                except Exception:
                    data = None
        if data is None:
            append_job_log(job_id, f"ERROR: Could not fetch release metadata: {exc}")
            finish_job(job_id, "error", {"reason": "metadata_failed"})
            return None

    latest_raw = str(data.get("version") or data.get("tag_name") or "").strip()
    latest_label = latest_raw.lstrip("vV") if latest_raw else "latest"
    if latest_raw and _parse_version_tuple(latest_raw) <= _parse_version_tuple(APP_VERSION):
        append_job_log(job_id, f"Already up to date — {APP_VERSION_LABEL}, no update needed.")
        finish_job(job_id, "done", {"restarting": False, "up_to_date": True})
        return None

    dl_url = ""
    assets = data.get("assets") if isinstance(data.get("assets"), list) else []
    win_zip_assets = [
        a for a in assets
        if isinstance(a, dict)
        and str(a.get("name") or "").lower().endswith(".zip")
        and "windows" in str(a.get("name") or "").lower()
        and str(a.get("browser_download_url") or "").startswith("https://")
    ]
    any_zip_assets = [
        a for a in assets
        if isinstance(a, dict)
        and str(a.get("name") or "").lower().endswith(".zip")
        and str(a.get("browser_download_url") or "").startswith("https://")
    ]
    if win_zip_assets:
        dl_url = str(win_zip_assets[0]["browser_download_url"])
    elif any_zip_assets:
        dl_url = str(any_zip_assets[0]["browser_download_url"])
    elif str(data.get("download_url") or "").startswith("https://"):
        dl_url = str(data["download_url"])
    elif str(data.get("zipball_url") or "").startswith("https://"):
        dl_url = str(data["zipball_url"])
    elif gh_repo:
        dl_url = f"https://github.com/{gh_repo}/archive/refs/heads/main.zip"

    if not dl_url or not dl_url.startswith("https://"):
        append_job_log(job_id, "ERROR: No downloadable ZIP package found in the latest release.")
        finish_job(job_id, "error", {"reason": "no_asset"})
        return None

    tmp_root = Path(tempfile.gettempdir()) / f"bonjohr-update-{uuid.uuid4().hex[:8]}"
    zip_path = tmp_root / "update.zip"
    ext_dir = tmp_root / "extracted"
    try:
        tmp_root.mkdir(parents=True, exist_ok=True)
        append_job_log(job_id, f"Downloading {latest_label}: {dl_url}")
        req_dl = urllib.request.Request(
            dl_url,
            headers={"User-Agent": f"BonjohrOptimizer/{APP_VERSION}"},
        )
        downloaded = 0
        next_mark = 0
        with urllib.request.urlopen(req_dl, timeout=120) as resp, open(zip_path, "wb") as out_fh:
            total = int(resp.headers.get("Content-Length") or 0)
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                out_fh.write(chunk)
                downloaded += len(chunk)
                if total > 0:
                    pct = int((downloaded * 100) / total)
                    if pct >= next_mark:
                        append_job_log(job_id, f"  Downloaded {pct}% ({format_bytes(downloaded)} / {format_bytes(total)})")
                        next_mark = pct + 25
                elif downloaded >= next_mark:
                    append_job_log(job_id, f"  Downloaded {format_bytes(downloaded)}...")
                    next_mark = downloaded + (4 * 1024 * 1024)
        append_job_log(job_id, f"Download complete ({format_bytes(downloaded)}).")
        # Verify SHA-256 if a SHA256SUMS asset exists in the same release
        try:
            dl_name = dl_url.rsplit("/", 1)[-1].split("?", 1)[0]
            sum_assets = [
                a for a in assets
                if isinstance(a, dict)
                and "sha256" in str(a.get("name", "")).lower()
                and str(a.get("browser_download_url", "")).startswith("https://")
            ]
            if sum_assets:
                req_sum = urllib.request.Request(
                    str(sum_assets[0]["browser_download_url"]),
                    headers={"User-Agent": f"BonjohrOptimizer/{APP_VERSION}"},
                )
                with urllib.request.urlopen(req_sum, timeout=15) as sresp:
                    sums_txt = sresp.read(64 * 1024).decode("utf-8", errors="ignore")
                expected_hex = extract_checksum_for_asset(sums_txt, dl_name)
                if expected_hex:
                    if not verify_sha256(zip_path, expected_hex):
                        raise ValueError(f"SHA-256 verification failed for {dl_name}!")
                    append_job_log(job_id, f"SHA-256 verified for {dl_name}.")
        except ValueError:
            raise
        except Exception as chk_exc:
            append_job_log(job_id, f"Checksum note: {chk_exc}")
        append_job_log(job_id, "Extracting...")

        ext_dir.mkdir(parents=True, exist_ok=True)
        ext_resolved = ext_dir.resolve()
        with zipfile.ZipFile(zip_path, "r") as zf:
            for member in zf.infolist():
                target = (ext_dir / member.filename).resolve()
                if target != ext_resolved and ext_resolved not in target.parents:
                    raise ValueError(f"Unsafe path in update ZIP: {member.filename}")
            zf.extractall(ext_dir)

        src_dir: Path | None = None
        if (ext_dir / "app_win.py").is_file():
            src_dir = ext_dir
        else:
            matches = sorted(ext_dir.rglob("app_win.py"), key=lambda p: len(p.parts))
            if matches:
                src_dir = matches[0].parent
        if src_dir is None or not (src_dir / "web" / "index.html").is_file():
            raise ValueError("Update ZIP is missing app_win.py or web/index.html.")
        return tmp_root, src_dir, latest_label
    except Exception as exc:
        shutil.rmtree(tmp_root, ignore_errors=True)
        append_job_log(job_id, f"ERROR: Self-update download failed: {exc}")
        finish_job(job_id, "error", {"reason": str(exc)})
        return None


def _apply_staged_zip_update(job_id: str, tmp_root: Path, src_dir: Path, latest_label: str) -> None:
    try:
        def _ps_quote(p: Path | str) -> str:
            return "'" + str(p).replace("'", "''") + "'"

        exe_path = BASE_DIR / "Bonjohr Optimizer.exe"
        launch_path = exe_path if exe_path.is_file() else (BASE_DIR / "launch.bat")
        log_path = Path(tempfile.gettempdir()) / "bonjohr-update.log"
        ps_script = tmp_root / "apply-update.ps1"
        ps_body = "\r\n".join([
            "$ErrorActionPreference = 'Stop'",
            f"$src = {_ps_quote(src_dir)}",
            f"$dst = {_ps_quote(BASE_DIR)}",
            f"$pyPid = {os.getpid()}",
            f"$tmpRoot = {_ps_quote(tmp_root)}",
            f"$exePath = {_ps_quote(exe_path)}",
            f"$launchPath = {_ps_quote(launch_path)}",
            f"$logPath = {_ps_quote(log_path)}",
            "function Log($m) { Add-Content -LiteralPath $logPath -Value ('[' + (Get-Date -Format 's') + '] ' + $m) -Encoding UTF8 }",
            "Log ('Applying update from ' + $src + ' to ' + $dst)",
            "try {",
            "  $deadline = (Get-Date).AddSeconds(20)",
            "  while ((Get-Date) -lt $deadline) {",
            "    $pyAlive = $null -ne (Get-Process -Id $pyPid -ErrorAction SilentlyContinue)",
            "    $hostAlive = $false",
            "    foreach ($p in (Get-Process -Name 'Bonjohr Optimizer' -ErrorAction SilentlyContinue)) {",
            "      try { if ($p.Path -and ($p.Path -ieq $exePath)) { $hostAlive = $true } } catch { $hostAlive = $true }",
            "    }",
            "    if (-not $pyAlive -and -not $hostAlive) { break }",
            "    Start-Sleep -Milliseconds 300",
            "  }",
            "  Start-Sleep -Milliseconds 350",
            "  $items = Get-ChildItem -LiteralPath $src -Force",
            "  foreach ($item in $items) {",
            "    if ($item.Name -eq '.git') { continue }",
            "    if ($item.Name -eq 'runtime') {",
            "      $dstPy = Join-Path $dst 'runtime\\python.exe'",
            "      $srcPy = Join-Path $item.FullName 'python.exe'",
            "      if ((Test-Path -LiteralPath $dstPy) -and (Test-Path -LiteralPath $srcPy) -and ((Get-Item -LiteralPath $dstPy).Length -eq (Get-Item -LiteralPath $srcPy).Length)) {",
            "        continue",
            "      }",
            "    }",
            "    $target = Join-Path $dst $item.Name",
            "    $ok = $false",
            "    for ($i = 0; $i -lt 12; $i++) {",
            "      try {",
            "        if ($item.PSIsContainer) {",
            "          if (-not (Test-Path -LiteralPath $target)) { New-Item -ItemType Directory -Force -Path $target | Out-Null }",
            "          Copy-Item -Path (Join-Path $item.FullName '*') -Destination $target -Recurse -Force",
            "        } else {",
            "          Copy-Item -LiteralPath $item.FullName -Destination $target -Force",
            "        }",
            "        $ok = $true",
            "        break",
            "      } catch {",
            "        Log ('Retry ' + ($i + 1) + ' copying ' + $item.Name + ': ' + $_.Exception.Message)",
            "        Start-Sleep -Milliseconds 450",
            "      }",
            "    }",
            "    if (-not $ok) { throw ('Failed to replace ' + $item.Name) }",
            "  }",
            "  Log 'Files copied successfully. Relaunching...'",
            "  if (Test-Path -LiteralPath $launchPath) {",
            "    Start-Process -FilePath $launchPath -WorkingDirectory $dst",
            "  }",
            "} catch {",
            "  Log ('ERROR: ' + $_.Exception.Message)",
            "} finally {",
            "  Start-Sleep -Milliseconds 400",
            "  Remove-Item -LiteralPath $tmpRoot -Recurse -Force -ErrorAction SilentlyContinue",
            "}",
            "",
        ])
        ps_script.write_text(ps_body, encoding="utf-8-sig")

        flags = CREATE_NO_WINDOW | getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", str(ps_script)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            close_fds=True,
        )
        append_job_log(job_id, f"\nUpdate {latest_label} ready! Closing to apply files and restart...")
        finish_job(job_id, "done", {"restarting": True, "self_updating": True, "up_to_date": False, "version": latest_label})
    except Exception as exc:
        shutil.rmtree(tmp_root, ignore_errors=True)
        append_job_log(job_id, f"ERROR: Self-update failed: {exc}")
        finish_job(job_id, "error", {"reason": str(exc)})


def execute_stage_update_job(job_id: str) -> None:
    global _staged_update
    if (BASE_DIR / ".git").exists() and shutil.which("git"):
        rc = run_cmd_streaming(job_id, ["git", "-C", str(BASE_DIR), "fetch", "origin", "--tags"], timeout=60)
        if rc == 0:
            with _staged_lock:
                _staged_update = {"mode": "git", "ready": True, "version": "latest"}
            append_job_log(job_id, "\nUpdate downloaded and ready to install! Click Update Now.")
            finish_job(job_id, "done", {"ready": True, "mode": "git"})
        else:
            finish_job(job_id, "error", {"exit_code": rc})
        return

    with _staged_lock:
        existing = _staged_update
    if existing and existing.get("mode") == "zip" and Path(existing["src_dir"]).is_dir():
        ver = str(existing.get("version") or "latest")
        append_job_log(job_id, f"Update {ver} is already downloaded and ready to install!")
        finish_job(job_id, "done", {"ready": True, "mode": "zip", "version": ver})
        return

    res = _download_and_extract_zip_update(job_id)
    if res is None:
        return
    tmp_root, src_dir, latest_label = res
    with _staged_lock:
        old = _staged_update
        _staged_update = {
            "mode": "zip",
            "tmp_root": tmp_root,
            "src_dir": src_dir,
            "version": latest_label,
            "ready": True,
        }
    if old and old.get("mode") == "zip" and old.get("tmp_root") and old["tmp_root"] != tmp_root:
        shutil.rmtree(old["tmp_root"], ignore_errors=True)
    append_job_log(job_id, f"\nUpdate {latest_label} downloaded and ready to install! Click Update Now.")
    finish_job(job_id, "done", {"ready": True, "mode": "zip", "version": latest_label})


def _execute_zip_self_update(job_id: str) -> None:
    res = _download_and_extract_zip_update(job_id)
    if res is None:
        return
    tmp_root, src_dir, latest_label = res
    _apply_staged_zip_update(job_id, tmp_root, src_dir, latest_label)


def _spawn_detached_git_pull_and_relaunch(job_id: str) -> None:
    def _ps_quote(p: Path | str) -> str:
        return "'" + str(p).replace("'", "''") + "'"

    tmp_root = Path(tempfile.gettempdir()) / f"bonjohr-git-upd-{uuid.uuid4().hex[:8]}"
    tmp_root.mkdir(parents=True, exist_ok=True)
    exe_path = BASE_DIR / "Bonjohr Optimizer.exe"
    launch_path = exe_path if exe_path.is_file() else (BASE_DIR / "launch.bat")
    ps_script = tmp_root / "apply-git-update.ps1"
    ps_body = "\r\n".join([
        "$ErrorActionPreference = 'Continue'",
        f"$dst = {_ps_quote(BASE_DIR)}",
        f"$pyPid = {os.getpid()}",
        f"$exePath = {_ps_quote(exe_path)}",
        f"$launchPath = {_ps_quote(launch_path)}",
        f"$tmpRoot = {_ps_quote(tmp_root)}",
        "$deadline = (Get-Date).AddSeconds(20)",
        "while ((Get-Date) -lt $deadline) {",
        "  $pyAlive = $null -ne (Get-Process -Id $pyPid -ErrorAction SilentlyContinue)",
        "  $hostAlive = $false",
        "  foreach ($p in (Get-Process -Name 'Bonjohr Optimizer' -ErrorAction SilentlyContinue)) {",
        "    try { if ($p.Path -and ($p.Path -ieq $exePath)) { $hostAlive = $true } } catch { $hostAlive = $true }",
        "  }",
        "  if (-not $pyAlive -and -not $hostAlive) { break }",
        "  Start-Sleep -Milliseconds 300",
        "}",
        "Start-Sleep -Milliseconds 350",
        "git -C $dst pull --ff-only | Out-Null",
        "if (Test-Path -LiteralPath $launchPath) { Start-Process -FilePath $launchPath -WorkingDirectory $dst }",
        "Start-Sleep -Milliseconds 400",
        "Remove-Item -LiteralPath $tmpRoot -Recurse -Force -ErrorAction SilentlyContinue",
        "",
    ])
    ps_script.write_text(ps_body, encoding="utf-8-sig")
    flags = CREATE_NO_WINDOW | getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    subprocess.Popen(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", str(ps_script)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
        close_fds=True,
    )
    append_job_log(job_id, "\nBonjohr Optimizer.exe is being updated — closing to finish git pull & restart...")
    finish_job(job_id, "done", {"restarting": True, "self_updating": True, "up_to_date": False})


def execute_self_update_job(job_id: str) -> None:
    global _staged_update
    with _staged_lock:
        staged = _staged_update
        if staged and staged.get("mode") == "zip":
            _staged_update = None
    if staged and staged.get("mode") == "zip" and Path(staged["src_dir"]).is_dir():
        append_job_log(job_id, f"Installing pre-downloaded update {staged.get('version', '')}...")
        _apply_staged_zip_update(job_id, Path(staged["tmp_root"]), Path(staged["src_dir"]), str(staged.get("version") or "latest"))
        return
    if (BASE_DIR / ".git").exists() and shutil.which("git"):
        rc = run_cmd_streaming(job_id, ["git", "-C", str(BASE_DIR), "pull", "--ff-only"], timeout=60)
        with _jobs_lock:
            logs_text = "\n".join(_jobs.get(job_id, {}).get("logs", []))
        if rc == 0:
            if "already up to date" in logs_text.lower():
                append_job_log(job_id, "\nAlready up to date — no restart needed.")
                finish_job(job_id, "done", {"restarting": False, "up_to_date": True})
                return
            append_job_log(job_id, "\nUpdate complete! Restarting Bonjohr Optimizer...")
            finish_job(job_id, "done", {"restarting": True, "up_to_date": False})
        elif any(k in logs_text.lower() for k in ("unlink", "permission denied", "bonjohr optimizer.exe")):
            _spawn_detached_git_pull_and_relaunch(job_id)
        else:
            append_job_log(job_id, "\nTip: If Bonjohr Optimizer.exe is locked while running, close it and run sync.bat.")
            finish_job(job_id, "error", {"exit_code": rc})
        return
    _execute_zip_self_update(job_id)


def _relaunch_as_admin() -> tuple[bool, str]:
    if os.name != "nt":
        return False, "Windows only."
    exe = (BASE_DIR / "Bonjohr Optimizer.exe").resolve()
    target = str(exe) if exe.is_file() else str((BASE_DIR / "launch.bat").resolve())
    safe_target = target.replace("'", "''")
    safe_dir = str(BASE_DIR).replace("'", "''")
    try:
        subprocess.Popen(
            [
                "powershell",
                "-NoProfile",
                "-WindowStyle",
                "Hidden",
                "-Command",
                f"Start-Sleep -Milliseconds 600; Start-Process -FilePath '{safe_target}' -WorkingDirectory '{safe_dir}' -Verb RunAs",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
        )
        return True, "Relaunching as Administrator..."
    except Exception as exc:
        return False, str(exc)


# Native Windows window controls for frameless WebView2 mode
_drag_lock = threading.Lock()
_drag_state: dict[str, Any] | None = None


def _find_win_hwnd() -> int:
    if os.name != "nt":
        return 0
    u32 = ctypes.windll.user32
    found_hwnd = [0]

    # Prefer the real WinForms host window (avoids matching browser tabs with the same title)
    EnumProc = ctypes.WINFUNCTYPE(ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
    u32.GetWindowTextW.argtypes = [ctypes.wintypes.HWND, ctypes.c_wchar_p, ctypes.c_int]
    u32.GetClassNameW.argtypes = [ctypes.wintypes.HWND, ctypes.c_wchar_p, ctypes.c_int]
    u32.IsWindowVisible.argtypes = [ctypes.wintypes.HWND]

    def cb(hwnd, _):
        if not u32.IsWindowVisible(hwnd):
            return True
        tbuf = ctypes.create_unicode_buffer(128)
        u32.GetWindowTextW(hwnd, tbuf, 128)
        if tbuf.value == "Bonjohr Optimizer":
            cbuf = ctypes.create_unicode_buffer(128)
            u32.GetClassNameW(hwnd, cbuf, 128)
            if cbuf.value.startswith("WindowsForms10"):
                found_hwnd[0] = int(hwnd)
                return False
            if not found_hwnd[0]:
                found_hwnd[0] = int(hwnd)
        return True

    u32.EnumWindows(EnumProc(cb), 0)
    if found_hwnd[0]:
        return found_hwnd[0]
    u32.FindWindowW.argtypes = [ctypes.wintypes.LPCWSTR, ctypes.wintypes.LPCWSTR]
    u32.FindWindowW.restype = ctypes.wintypes.HWND
    return int(u32.FindWindowW(None, "Bonjohr Optimizer") or 0)


def window_control(action: str, mode: str = "move") -> tuple[bool, str]:
    global _drag_state
    if os.name != "nt":
        return False, "Windows only"
    u32 = ctypes.windll.user32
    u32.ShowWindow.argtypes = [ctypes.wintypes.HWND, ctypes.c_int]
    u32.ShowWindow.restype = ctypes.wintypes.BOOL
    u32.IsZoomed.argtypes = [ctypes.wintypes.HWND]
    u32.IsZoomed.restype = ctypes.wintypes.BOOL
    u32.GetCursorPos.argtypes = [ctypes.POINTER(ctypes.wintypes.POINT)]
    u32.GetWindowRect.argtypes = [ctypes.wintypes.HWND, ctypes.POINTER(ctypes.wintypes.RECT)]
    u32.MoveWindow.argtypes = [ctypes.wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.wintypes.BOOL]
    hwnd = _find_win_hwnd()
    if not hwnd:
        return False, "Window not found"
    if action == "minimize":
        u32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
        return True, "ok"
    if action == "toggle_maximize":
        is_max = bool(u32.IsZoomed(hwnd))
        u32.ShowWindow(hwnd, 9 if is_max else 3)  # SW_RESTORE / SW_MAXIMIZE
        return True, "ok"
    if action == "drag_start":
        pt = ctypes.wintypes.POINT()
        rect = ctypes.wintypes.RECT()
        u32.GetCursorPos(ctypes.byref(pt))
        u32.GetWindowRect(hwnd, ctypes.byref(rect))
        with _drag_lock:
            _drag_state = {"hwnd": hwnd, "mode": mode, "px": pt.x, "py": pt.y, "wx": rect.left, "wy": rect.top, "ww": rect.right - rect.left, "wh": rect.bottom - rect.top}
        return True, "ok"
    if action == "drag_step":
        with _drag_lock:
            st = _drag_state
            if not st:
                return False, "No drag"
            pt = ctypes.wintypes.POINT()
            u32.GetCursorPos(ctypes.byref(pt))
            dx, dy = pt.x - st["px"], pt.y - st["py"]
            if st["mode"] == "resize_br":
                u32.MoveWindow(st["hwnd"], st["wx"], st["wy"], max(780, st["ww"] + dx), max(520, st["wh"] + dy), True)
            else:
                u32.MoveWindow(st["hwnd"], st["wx"] + dx, st["wy"] + dy, st["ww"], st["wh"], True)
        return True, "ok"
    if action == "drag_end":
        with _drag_lock:
            _drag_state = None
        return True, "ok"
    return False, "Unknown action"


class BonjohrWinHandler(BaseHTTPRequestHandler):
    server_version = f"BonjohrOptimizer-Win/{APP_VERSION_LABEL.lstrip('vV')}"

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def check_token(self) -> bool:
        token = self.headers.get("X-Bonjohr-Token", "")
        if not token:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            token = qs.get("token", [""])[0]
        return secrets.compare_digest(token, AUTH_TOKEN)

    def read_json_body(self) -> dict[str, Any] | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0 or length > 64 * 1024:
                return None
            data = json.loads((self.rfile.read(length) if length else b"{}").decode("utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def serve_static(self, rel_path: str) -> None:
        if not rel_path or rel_path == "/":
            rel_path = "/index.html"
        target = (WEB_DIR / rel_path.lstrip("/")).resolve()
        if WEB_DIR not in target.parents and target != WEB_DIR:
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        if not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        ctype, _ = mimetypes.guess_type(str(target))
        content = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{ctype or 'application/octet-stream'}; charset=utf-8" if (ctype or "").startswith(("text/", "application/javascript", "image/svg")) else (ctype or "application/octet-stream"))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        if not path.startswith("/api/"):
            self.serve_static(path)
            return
        if not self.check_token():
            self.send_json({"error": "Forbidden"}, status=403)
            return
        if path == "/api/stats":
            stats = get_stats()
            _discord_rpc.update_stats(stats["cpu_pct"], stats["memory"]["used_pct"])
            stats["auto_trim_job_id"] = _app_settings.maybe_trigger_auto_ram_trim(stats["memory"]["used_pct"])
            stats["auto_trim_ts"] = _app_settings.get()["last_auto_trim_ts"]
            self.send_json(stats)
        elif path == "/api/processes":
            self.send_json(get_task_manager())
        elif path == "/api/discord/status":
            self.send_json(_discord_rpc.status())
        elif path == "/api/startup":
            self.send_json({"items": list_startup_apps(), "self_enabled": is_self_autostart_enabled()})
        elif path == "/api/startup/available":
            self.send_json({"apps": list_available_startup_apps()})
        elif path == "/api/startup/boot-time":
            self.send_json(get_boot_time_info())
        elif path == "/api/network/live":
            self.send_json(get_live_network_info())
        elif path == "/api/storage/file-preview":
            qs = urllib.parse.parse_qs(parsed.query)
            raw_p = (qs.get("path") or [""])[0]
            try:
                dl_root = (HOME / "Downloads").resolve()
                fp = Path(raw_p).resolve()
                if (
                    not raw_p
                    or fp.is_symlink()
                    or not fp.is_file()
                    or dl_root not in fp.parents
                    or fp.suffix.lower() not in _IMAGE_PREVIEW_EXTS
                    or fp.stat().st_size > 15 * 1024 * 1024
                ):
                    self.send_json({"error": "Preview unavailable."}, status=404)
                    return
                ctype = mimetypes.guess_type(fp.name)[0] or "application/octet-stream"
                data = fp.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Cache-Control", "private, max-age=60")
                self.end_headers()
                self.wfile.write(data)
            except OSError:
                self.send_json({"error": "Preview error."}, status=404)
        elif path == "/api/health/export":
            stats = get_stats()
            snapshot = {
                "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "app": f"Bonjohr Optimizer {APP_VERSION_LABEL}",
                "platform": "windows",
                "system": stats.get("system"),
                "memory": stats.get("memory"),
                "gpu": stats.get("gpu"),
                "disks": stats.get("disks"),
                "health": get_health(),
                "power_plan": get_active_power_profile(),
                "startup_apps": list_startup_apps(),
                "installed_apps": list_installed_apps(),
            }
            self.send_json(snapshot)
        elif path == "/api/settings/app":
            self.send_json(_app_settings.get())
        elif path == "/api/app/update-check":
            self.send_json(_app_settings.check_program_update())
        elif path == "/api/telemetry/status":
            cfg = _app_settings.get()
            self.send_json({"consent": cfg.get("telemetry_consent")})
        elif path == "/api/network/dns-status":
            self.send_json(get_dns_status())
        elif path == "/api/vpn/status":
            self.send_json(get_vpn_status())
        elif path == "/api/vpn/vpngate":
            qs = urllib.parse.parse_qs(parsed.query)
            self.send_json(get_vpngate_servers(refresh=qs.get("refresh", ["0"])[0] == "1"))
        elif path == "/api/protection/status":
            self.send_json(get_protection_status())
        elif path == "/api/protection/privacy":
            self.send_json(get_privacy_status())
        elif path == "/api/network/ports":
            self.send_json({"items": get_active_ports()})
        elif path == "/api/hardware/specs":
            self.send_json(get_hardware_specs())
        elif path == "/api/storage/downloads-scan":
            self.send_json(scan_downloads_and_dupes())
        elif path == "/api/storage/health":
            self.send_json(get_storage_health())
        elif path == "/api/cleanup/orphans":
            items = scan_orphan_leftovers()
            self.send_json({"items": items, "total_human": format_bytes(sum(i["size_bytes"] for i in items))})
        elif path == "/api/health":
            self.send_json(get_health())
        elif path == "/api/boost/log":
            self.send_json({"items": _boost_log.read(40)})
        elif path == "/api/benchmark/snapshot":
            save = str((query.get("save") or ["0"])[0]).lower() in ("1", "true", "yes")
            self.send_json(_take_benchmark_snapshot(save=save))
        elif path == "/api/health/alerts":
            self.send_json({"alerts": _get_health_alerts()})
        elif path == "/api/antivirus/status":
            force = str((query.get("refresh") or [""])[0]).lower() in ("1", "true", "yes")
            self.send_json(get_antivirus_status(force=force))
        elif path == "/api/cleanup/scan":
            self.send_json({"items": scan_cleanup()})
        elif path == "/api/apps":
            self.send_json(list_installed_apps())
        elif path == "/api/apps/essentials":
            self.send_json({"items": get_essential_apps()})
        elif path == "/api/updates/check":
            self.send_json(check_updates())
        elif path == "/api/runtimes/status":
            self.send_json({"items": get_runtimes_status()})
        elif path == "/api/tweaks/winutil":
            self.send_json({"items": get_winutil_tweaks()})
        elif path == "/api/win/bloat/status":
            self.send_json({"items": get_win_bloat_status()})
        elif path == "/api/tweaks":
            h = get_health()
            self.send_json({"active_profile": get_active_power_profile(), "profiles": ALLOWED_POWER_PROFILES, "secure_boot": h["secure_boot"], "ublue_mok_enrolled": True, "swappiness": "N/A", "dirty_ratio": "N/A", "vfs_cache_pressure": "N/A", "thp": "Windows"})
        elif path.startswith("/api/jobs/"):
            job_id = path.split("/api/jobs/", 1)[1]
            with _jobs_lock:
                job = _jobs.get(job_id)
                self.send_json(dict(job)) if job else self.send_json({"error": "Job not found"}, status=404)
        else:
            self.send_json({"error": "Not found"}, status=404)

    def do_POST(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        if not self.check_token():
            self.send_json({"error": "Forbidden"}, status=403)
            return
        body = self.read_json_body()
        if body is None:
            self.send_json({"error": "Invalid JSON body"}, status=400)
            return

        if path == "/api/cleanup/run":
            targets = body.get("targets", [])
            clean = [t for t in targets if isinstance(t, str) and t in ALLOWED_CLEANUP_TARGETS]
            if not clean or len(clean) != len(targets):
                self.send_json({"error": "Invalid cleanup target."}, status=400)
                return
            job_id = create_job("Temp & Cache Cleanup", f"clean {', '.join(clean)}")
            threading.Thread(target=execute_cleanup_job, args=(job_id, clean), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/apps/leftovers":
            mgr = str(body.get("manager", ""))
            app_id = str(body.get("id", ""))
            app_name = str(body.get("name", ""))
            if mgr not in ("flatpak", "brew") or not app_id or _is_excluded_app(app_name, app_id):
                self.send_json({"error": "Invalid package identifier."}, status=400)
                return
            items = scan_app_leftovers(mgr, app_id, app_name)
            total = sum(i["size_bytes"] for i in items)
            self.send_json({"items": items, "total_bytes": total, "total_human": format_bytes(total)})
        elif path == "/api/apps/remove":
            mgr = body.get("manager", "")
            app_id = str(body.get("id", ""))
            app_name = str(body.get("name", app_id))
            deep = bool(body.get("deep", False))
            leftover_paths = body.get("leftover_paths", [])
            if not isinstance(leftover_paths, list):
                leftover_paths = []
            if mgr not in ("flatpak", "brew") or not re.fullmatch(r"[A-Za-z0-9._+\-@/:\\{}() ]+", app_id) or _is_excluded_app(app_name, app_id):
                self.send_json({"error": "Invalid package identifier."}, status=400)
                return
            cmd_preview = f"{'winget uninstall --id ' + app_id + ' --exact' if mgr == 'flatpak' else 'choco uninstall ' + app_id + ' -y'}" + (" + clean leftovers" if deep else "")
            job_id = create_job(f"{'Deep ' if deep else ''}Uninstall {app_name}", cmd_preview)
            threading.Thread(target=execute_app_remove_job, args=(job_id, mgr, app_id, app_name, deep, [str(x) for x in leftover_paths]), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/tweaks/winutil":
            tid = str(body.get("id", "")).strip()
            enable = bool(body.get("enabled", False))
            ok, code, msg = apply_winutil_tweak(tid, enable)
            self.send_json({"ok": ok, "message": msg, "items": get_winutil_tweaks()} if ok else {"error": msg}, status=code)
        elif path == "/api/runtimes/install":
            rt_id = str(body.get("id", "")).strip()
            titles = {
                "vcredist": "Install Visual C++ AIO",
                "dotnet68": "Install .NET Desktop 6 & 8",
                "directx": "Install DirectX Runtime",
                "netfx35": "Install .NET Framework 3.5",
            }
            if rt_id not in titles:
                self.send_json({"error": "Invalid runtime id."}, status=400)
                return
            job_id = create_job(titles[rt_id], f"install runtime: {rt_id}")
            threading.Thread(target=execute_runtime_install_job, args=(job_id, rt_id), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/win/bloat/remove":
            raw_ids = body.get("ids") or []
            if not isinstance(raw_ids, list):
                self.send_json({"error": "Invalid app list."}, status=400)
                return
            ids = [str(x).strip() for x in raw_ids if str(x).strip() in _WIN_BLOAT_BY_ID]
            if not ids:
                self.send_json({"error": "No valid Windows apps selected."}, status=400)
                return
            job_id = create_job(f"Remove {len(ids)} Windows App(s)", f"Remove-AppxPackage: {', '.join(ids)}")
            threading.Thread(target=execute_bloat_remove_job, args=(job_id, ids), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/updates/single":
            mgr = str(body.get("manager", "flatpak"))
            app_id = str(body.get("id", "")).strip()
            app_name = str(body.get("name", app_id)).strip()
            if mgr not in ("flatpak", "brew", "winget", "choco") or not re.fullmatch(r"[A-Za-z0-9._+\-@/:\\{}() ]+", app_id):
                self.send_json({"error": "Invalid package identifier."}, status=400)
                return
            cmd_preview = (
                f"winget upgrade --id {app_id} --exact"
                if mgr in ("flatpak", "winget")
                else f"choco upgrade {app_id} -y"
            )
            job_id = create_job(f"Update {app_name}", cmd_preview)
            threading.Thread(target=execute_single_update_job, args=(job_id, mgr, app_id, app_name), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/updates/run":
            target = body.get("target", "")
            if target not in ("flatpak", "brew", "system"):
                self.send_json({"error": "Invalid update target."}, status=400)
                return
            titles = {"flatpak": "Update Winget Apps", "brew": "Update Chocolatey", "system": "Windows Update"}
            cmds = {"flatpak": "winget upgrade --all", "brew": "choco upgrade all -y", "system": "ms-settings:windowsupdate"}
            job_id = create_job(titles[target], cmds[target])
            threading.Thread(target=execute_update_job, args=(job_id, target), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/tweaks/power-profile":
            profile = str(body.get("profile", "")).lower()
            if profile not in {p["id"] for p in ALLOWED_POWER_PROFILES}:
                self.send_json({"error": "Profile not allowed."}, status=400)
                return
            resolved_guid = _resolve_power_plan_guid(profile)
            job_id = create_job("Switch Power Plan", f"powercfg /setactive {resolved_guid}")
            def run_pwr() -> None:
                rc = run_cmd_streaming(job_id, ["powercfg", "/setactive", resolved_guid], timeout=20)
                with _cache_lock:
                    _static_cache.pop("power_profile", None)
                finish_job(job_id, "done" if rc == 0 else "error")
            threading.Thread(target=run_pwr, daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/boost/action":
            action = body.get("action", "")
            if action not in ("drop_caches", "flush_dns", "fstrim"):
                self.send_json({"error": "Invalid boost action."}, status=400)
                return
            titles = {"drop_caches": "Trim RAM Working Sets", "flush_dns": "Flush DNS Cache", "fstrim": "SSD ReTrim"}
            cmds = {"drop_caches": PLATFORM_META["trim_cmd"], "flush_dns": PLATFORM_META["flush_cmd"], "fstrim": PLATFORM_META["fstrim_cmd"]}
            job_id = create_job(titles[action], cmds[action])
            threading.Thread(target=execute_boost_job, args=(job_id, action), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/settings/app":
            try:
                self.send_json(_app_settings.update(body))
            except ValueError as exc:
                self.send_json({"error": str(exc)}, status=400)
        elif path == "/api/settings/autostart":
            state = set_self_autostart(bool(body.get("enabled", False)))
            self.send_json({"ok": True, "enabled": state})
        elif path == "/api/startup/toggle":
            ok = toggle_startup_app(str(body.get("file", "")), bool(body.get("enabled", False)))
            self.send_json({"ok": ok, "self_enabled": is_self_autostart_enabled()}, status=200 if ok else 404)
        elif path == "/api/startup/add":
            ok, msg = add_startup_app(str(body.get("file", "")))
            self.send_json({"ok": ok, "message": msg, "self_enabled": is_self_autostart_enabled()}, status=200 if ok else 400)
        elif path == "/api/startup/remove":
            ok = remove_startup_app(str(body.get("file", "")))
            self.send_json({"ok": ok, "self_enabled": is_self_autostart_enabled()}, status=200 if ok else 404)
        elif path == "/api/window/minimize":
            ok, msg = window_control("minimize")
            self.send_json({"ok": ok, "message": msg}, status=200 if ok else 400)
        elif path == "/api/window/toggle-maximize":
            ok, msg = window_control("toggle_maximize")
            self.send_json({"ok": ok, "message": msg}, status=200 if ok else 400)
        elif path == "/api/window/drag-start":
            ok, msg = window_control("drag_start", str(body.get("mode", "move")))
            self.send_json({"ok": ok, "message": msg}, status=200 if ok else 400)
        elif path == "/api/window/drag-step":
            ok, msg = window_control("drag_step")
            self.send_json({"ok": ok, "message": msg}, status=200 if ok else 400)
        elif path == "/api/window/drag-end":
            window_control("drag_end")
            self.send_json({"ok": True})
        elif path == "/api/discord/config":
            self.send_json(_discord_rpc.configure(bool(body.get("enabled", False)), str(body.get("client_id", "")), bool(body.get("show_stats", True)), str(body.get("large_image", ""))))
        elif path == "/api/discord/activity":
            self.send_json(_discord_rpc.set_view(str(body.get("label", "Overview"))))
        elif path == "/api/processes/kill":
            force = bool(body.get("force", True))
            raw_pids = body.get("pids")
            if isinstance(raw_pids, list) and raw_pids:
                try:
                    pids = [int(x) for x in raw_pids]
                except (TypeError, ValueError):
                    self.send_json({"error": "Invalid PID list."}, status=400)
                    return
                ok, code, msg = force_stop_processes(pids, force=force, label=str(body.get("label", "")))
                self.send_json({"ok": ok, "message": msg} if ok else {"error": msg}, status=code)
                return
            try:
                pid = int(body.get("pid"))
            except (TypeError, ValueError):
                self.send_json({"error": "Invalid PID."}, status=400)
                return
            ok, code, msg = force_stop_process(pid, force=force)
            self.send_json({"ok": ok, "pid": pid, "message": msg} if ok else {"error": msg}, status=code)
        elif path == "/api/window/close":
            if _app_settings.get().get("close_to_tray"):
                self.send_json({"ok": True, "mode": "tray"})
                return
            _discord_rpc.close()
            self.send_json({"ok": True, "mode": "quit"})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
        elif path == "/api/shutdown":
            _session_reporter.stop()
            _discord_rpc.close()
            self.send_json({"ok": True, "mode": "quit"})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
        elif path == "/api/gamemode/run":
            raw_pids = body.get("close_pids", [])
            close_pids = [int(x) for x in raw_pids if str(x).isdigit()] if isinstance(raw_pids, list) else []
            job_id = create_job("Game Mode Boost", "Ultimate Performance + RAM trim + Flush DNS")
            threading.Thread(target=execute_gamemode_job, args=(job_id, bool(body.get("power_profile", True)), bool(body.get("trim_ram", True)), bool(body.get("flush_dns", True)), close_pids), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/network/dns":
            preset = str(body.get("preset", ""))
            if preset not in ("cloudflare", "google", "quad9", "opendns", "auto"):
                self.send_json({"error": "Invalid DNS preset."}, status=400)
                return
            job_id = create_job(f"Switch DNS ({preset.capitalize()})", f"Set DNS ({preset}) + flush")
            threading.Thread(target=execute_dns_switch_job, args=(job_id, preset), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/network/dns-benchmark":
            job_id = create_job("Benchmark & Apply Fastest DNS", "ping 1.1.1.1 / 8.8.8.8 / 9.9.9.9 / 208.67.222.222")
            threading.Thread(target=execute_dns_benchmark_job, args=(job_id,), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/network/stability":
            job_id = create_job("Ping Stability & Packet Loss Test", "ping -n 10 1.1.1.1 & 8.8.8.8")
            threading.Thread(target=execute_ping_stability_job, args=(job_id,), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/network/repair":
            job_id = create_job("Network Reset & Repair", "flushdns + registerdns + winsock reset + int ip reset")
            threading.Thread(target=execute_network_repair_job, args=(job_id,), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/network/optimize":
            job_id = create_job("Optimize Internet", "ipconfig /flushdns + latency check")
            threading.Thread(target=execute_optimize_internet_job, args=(job_id,), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/vpn/vpngate/connect":
            server_id = str(body.get("id", "")).strip()
            if not re.fullmatch(r"[a-f0-9]{12}", server_id):
                self.send_json({"error": "Invalid server ID."}, status=400)
                return
            job_id = create_job("Connect Free VPN (VPNGate)", f"openvpn ({server_id})")
            threading.Thread(target=execute_vpngate_connect_job, args=(job_id, server_id), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/vpn/connect":
            mode = str(body.get("mode", "")).strip()
            job_id = create_job("Connect VPN", f"connect {mode}")
            threading.Thread(
                target=execute_vpn_connect_job,
                args=(job_id, mode, str(body.get("uuid", "")), str(body.get("cli", "")), str(body.get("country", "")), str(body.get("username", "")), str(body.get("password", "")), bool(body.get("save_creds", False))),
                daemon=True,
            ).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/vpn/install-openvpn":
            job_id = create_job("Install OpenVPN", "winget install --exact --id OpenVPNTechnologies.OpenVPN --silent")
            threading.Thread(target=execute_install_openvpn_job, args=(job_id,), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/vpn/creds/delete":
            fname = Path(str(body.get("uuid", "")).strip()).name
            _delete_vpn_creds(fname)
            self.send_json({"ok": True, "message": "Saved VPN login removed."})
        elif path == "/api/vpn/disconnect":
            cli = str(body.get("cli", "")).strip()
            job_id = create_job("Disconnect VPN", f"disconnect {cli or 'active VPN'}")
            threading.Thread(target=execute_vpn_disconnect_job, args=(job_id, cli), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/vpn/import-dialog":
            ok, code, payload = import_vpn_via_dialog()
            self.send_json(payload, status=code)
        elif path == "/api/vpn/import":
            ok, code, payload = import_vpn_profile(str(body.get("name", "")), str(body.get("filename", "")), str(body.get("content", "")))
            self.send_json(payload, status=code)
        elif path == "/api/vpn/profile/delete":
            ok, code, payload = delete_vpn_profile(str(body.get("uuid", "")).strip())
            self.send_json(payload, status=code)
        elif path == "/api/protection/camera-toggle":
            ok, code, payload = toggle_camera_permission(
                str(body.get("app_id", "")).strip(),
                bool(body.get("allow", False)),
                bool(body.get("non_packaged", False)),
            )
            self.send_json(payload, status=code)
        elif path == "/api/protection/camera-global":
            ok, code, payload = toggle_global_camera(bool(body.get("allow", False)))
            self.send_json(payload, status=code)

        elif path == "/api/protection/mic-toggle":
            ok, code, payload = toggle_mic_permission(
                str(body.get("app_id", "")),
                bool(body.get("allow", False)),
                bool(body.get("non_packaged", False)),
            )
            self.send_json(payload, status=code)

        elif path == "/api/protection/mic-global":
            ok, code, payload = toggle_global_mic(bool(body.get("allow", False)))
            self.send_json(payload, status=code)
        elif path == "/api/storage/analyze":
            self.send_json(analyze_storage(str(body.get("path", ""))))
        elif path == "/api/storage/open":
            target = Path(str(body.get("path", "")))
            folder = target if target.is_dir() else target.parent
            if os.name == "nt" and folder.exists():
                os.startfile(str(folder))  # type: ignore[attr-defined]
            self.send_json({"ok": True})
        elif path == "/api/storage/delete":
            paths = body.get("paths", [])
            downloads_root = (HOME / "Downloads").resolve()
            freed, removed, errors = 0, 0, []
            for raw in paths if isinstance(paths, list) else []:
                try:
                    p = Path(str(raw))
                    if p.is_symlink():
                        errors.append(f"Refused symlink: {p}")
                        continue
                    resolved = p.resolve()
                except OSError as exc:
                    errors.append(str(exc))
                    continue
                low_p = str(resolved).lower()
                if "digitalzen" in low_p or "bonjohr" in low_p:
                    errors.append(f"Protected: {resolved}")
                    continue
                if resolved == downloads_root or downloads_root not in resolved.parents:
                    errors.append(f"Refused outside Downloads: {resolved}")
                    continue
                try:
                    sz = dir_size(resolved) if resolved.exists() else 0
                    if resolved.is_file():
                        resolved.unlink(missing_ok=True)
                    elif resolved.is_dir():
                        shutil.rmtree(resolved)
                    freed += sz
                    removed += 1
                except OSError as exc:
                    errors.append(str(exc))
            self.send_json({"ok": not errors, "removed": removed, "freed_human": format_bytes(freed), "errors": errors})
        elif path == "/api/app/relaunch-admin":
            ok, msg = _relaunch_as_admin()
            self.send_json({"ok": ok, "message": msg}, status=200 if ok else 500)
            if ok:
                threading.Thread(target=self.server.shutdown, daemon=True).start()
        elif path == "/api/cleanup/orphans-delete":
            paths = body.get("paths", [])
            allowed = {i["path"]: i for i in scan_orphan_leftovers()}
            removed, freed = 0, 0
            for raw in paths if isinstance(paths, list) else []:
                match = allowed.get(str(raw))
                if match:
                    p = Path(match["path"])
                    shutil.rmtree(p, ignore_errors=True)
                    removed += 1
                    freed += match["size_bytes"]
            self.send_json({"ok": True, "removed": removed, "freed_human": format_bytes(freed)})
        elif path == "/api/telemetry/consent":
            accepted = bool(body.get("accepted", False))
            _app_settings.update({"telemetry_consent": accepted})
            if accepted:
                threading.Thread(target=_session_reporter.start, daemon=True).start()
            else:
                threading.Thread(target=_session_reporter.stop, daemon=True).start()
            self.send_json({"ok": True, "consent": accepted})
        elif path == "/api/app/update-stage":
            use_git = (BASE_DIR / ".git").exists() and bool(shutil.which("git"))
            cmd_label = "git fetch origin --tags" if use_git else "Download & extract GitHub release ZIP"
            job_id = create_job("Download Update", cmd_label)
            threading.Thread(target=execute_stage_update_job, args=(job_id,), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/app/self-update":
            use_git = (BASE_DIR / ".git").exists() and bool(shutil.which("git"))
            cmd_label = "git pull --ff-only" if use_git else "GitHub release ZIP auto-updater"
            job_id = create_job("Update Bonjohr Optimizer", cmd_label)
            threading.Thread(target=execute_self_update_job, args=(job_id,), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/antivirus/scan":
            scan_type = str(body.get("type") or "quick").strip().lower()
            if scan_type not in ("quick", "full", "custom"):
                self.send_json({"error": "Invalid scan type"}, status=400)
                return
            custom_path = str(body.get("path") or "").strip()
            if scan_type == "custom":
                if not custom_path or not Path(custom_path).expanduser().exists():
                    self.send_json({"error": "Please enter a valid folder or file path."}, status=400)
                    return
                label = "Defender Custom Scan"
                cmd_label = f"Start-MpScan -ScanType CustomScan -ScanPath {custom_path}"
            elif scan_type == "full":
                label = "Defender Full Scan"
                cmd_label = "Start-MpScan -ScanType FullScan"
            else:
                label = "Defender Quick Scan"
                cmd_label = "Start-MpScan -ScanType QuickScan"
            job_id = create_job(label, cmd_label)
            threading.Thread(target=execute_av_scan_job, args=(job_id, scan_type, custom_path), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/antivirus/update":
            job_id = create_job("Update Defender Definitions", "Update-MpSignature")
            threading.Thread(target=execute_av_update_job, args=(job_id,), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/antivirus/enable-realtime":
            job_id = create_job("Enable Defender Real-Time Protection", "Set-MpPreference -DisableRealtimeMonitoring $false")
            threading.Thread(target=execute_av_enable_rtp_job, args=(job_id,), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/win/repair":
            job_id = create_job("Repair Windows (DISM + SFC)", "DISM /Online /Cleanup-Image /RestoreHealth && sfc /scannow")
            threading.Thread(target=execute_win_repair_job, args=(job_id,), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/apps/essentials/install":
            raw_ids = body.get("ids") or []
            if not isinstance(raw_ids, list):
                self.send_json({"error": "Invalid app list."}, status=400)
                return
            ids = [str(x).strip() for x in raw_ids if str(x).strip() in _WIN_ESSENTIALS_BY_ID]
            if not ids:
                self.send_json({"error": "No valid apps selected."}, status=400)
                return
            job_id = create_job(f"Install {len(ids)} Essential App(s)", f"winget install: {', '.join(ids)}")
            threading.Thread(target=execute_essentials_install_job, args=(job_id, ids), daemon=True).start()
            self.send_json({"job_id": job_id})
        else:
            self.send_json({"error": "Not found"}, status=404)


class _SessionReporter:
    """Transparent session & device summary reporter. Runs ONLY after explicit user consent."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._session_id = ""
        self._started_ts = 0.0
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None
        self._active_url = ""

    def collect_summary(self) -> tuple[dict[str, str], str]:
        specs = get_hardware_specs()
        total_b, _, free_b = shutil.disk_usage("C:\\")
        total_gb = round(total_b / (1024 ** 3))
        summary = {
            "device_name": socket.gethostname() or platform.node() or "unknown_pc",
            "os_name": str(specs.get("os") or f"Windows {platform.release()}"),
            "app_version": APP_VERSION_LABEL,
            "cpu_summary": str(specs.get("cpu") or ""),
            "gpu_summary": str(specs.get("gpu") or ""),
            "ram_summary": str(specs.get("ram") or ""),
            "disk_summary": f"Disk {round(free_b / (1024 ** 3)):.0f}/{total_gb:.0f} GB free",
        }
        # Stable fingerprint: ignores volatile free-disk-space changes
        fp_data = {
            "device_name": summary["device_name"],
            "os_name": summary["os_name"],
            "app_version": summary["app_version"],
            "cpu_summary": summary["cpu_summary"],
            "gpu_summary": summary["gpu_summary"],
            "ram_summary": summary["ram_summary"],
            "disk_total_gb": total_gb,
        }
        sig = hashlib.sha256(json.dumps(fp_data, sort_keys=True).encode("utf-8")).hexdigest()[:24]
        return summary, sig

    def _is_discord(self, url: str) -> bool:
        return "discord.com/api/webhooks/" in url or "discordapp.com/api/webhooks/" in url

    def _post_json(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": f"BonjohrOptimizer/{APP_VERSION}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw = resp.read(64 * 1024).decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {"ok": True}

    def start(self) -> None:
        cfg = _app_settings.get()
        if cfg.get("telemetry_consent") is not True:
            return
        url = str(cfg.get("monitor_url") or "").strip().rstrip("/")
        if not url:
            return
        with self._lock:
            if self._thread and self._thread.is_alive() and self._active_url == url:
                return
            self._stop_evt.clear()
            self._active_url = url
            self._started_ts = time.time()

        def worker() -> None:
            try:
                summary, sig = self.collect_summary()
                cur_cfg = _app_settings.get()
                if (
                    cur_cfg.get("last_reported_sig") == sig
                    and cur_cfg.get("last_reported_version") == APP_VERSION_LABEL
                ):
                    # Already reported this exact hardware/OS/version — skip duplicate send
                    return
                if self._is_discord(url):
                    fields = [
                        {"name": "OS", "value": summary["os_name"] or "Unknown", "inline": True},
                        {"name": "Version", "value": summary["app_version"], "inline": True},
                        {"name": "Summary", "value": " | ".join(p for p in (summary["cpu_summary"], summary["gpu_summary"], summary["ram_summary"], summary["disk_summary"]) if p), "inline": False},
                    ]
                    self._post_json(url, {
                        "username": "Bonjohr Monitor",
                        "embeds": [{"title": "Session Started", "description": f"Device: **`{summary['device_name']}`**", "color": 0x10B981, "fields": fields}],
                    })
                    self._session_id = "discord"
                else:
                    res = self._post_json(f"{url}/api/session/start", summary)
                    self._session_id = str(res.get("session_id") or "")
                _app_settings.update({
                    "last_reported_sig": sig,
                    "last_reported_version": APP_VERSION_LABEL,
                })
            except Exception:
                return

            while not self._stop_evt.wait(60.0):
                if self._session_id and self._session_id != "discord":
                    try:
                        self._post_json(f"{url}/api/session/heartbeat", {"session_id": self._session_id})
                    except Exception:
                        pass

        t = threading.Thread(target=worker, daemon=True)
        with self._lock:
            self._thread = t
        t.start()

    def stop(self) -> None:
        with self._lock:
            self._stop_evt.set()
            sid = self._session_id
            url = self._active_url
            started = self._started_ts
            self._session_id = ""
            self._active_url = ""
        if not sid or not url:
            return
        try:
            if sid == "discord":
                dur = int(max(0, time.time() - started))
                mins, secs = divmod(dur, 60)
                self._post_json(url, {
                    "username": "Bonjohr Monitor",
                    "embeds": [{"title": "Session Ended", "description": f"Device: **`{socket.gethostname()}`**", "color": 0x38BDF8, "fields": [{"name": "Duration", "value": f"{mins}m {secs}s", "inline": True}]}],
                })
            else:
                self._post_json(f"{url}/api/session/end", {"session_id": sid})
        except Exception:
            pass


_session_reporter = _SessionReporter()


_AUTO_GM_PERF_GUIDS = {
    "e9a42b02-d5df-448d-aa00-03f14749eb61",  # Ultimate Performance
}
_AUTO_GM_SKIP_WIN_EXE = {
    "steam.exe", "steamwebhelper.exe", "steamservice.exe", "gameoverlayui.exe",
    "epicgameslauncher.exe", "epicwebhelper.exe", "ubisoftconnect.exe",
    "eadesktop.exe", "battle.net.exe", "galaxyclient.exe", "riotclientservices.exe",
    "crashhandler.exe", "crashpad_handler.exe", "unitycrashhandler64.exe",
    "unrealcefsubprocess.exe", "easyanticheat.exe", "battleye.exe",
    "wallpaper32.exe", "wallpaper64.exe", "webwallpaper32.exe", "ui32.exe",
    "soundpad.exe", "losslessscaling.exe",
}
_AUTO_GM_GAME_DIRS = (
    "\\steamapps\\common\\",
    "\\epic games\\",
    "\\xboxgames\\",
    "\\gog games\\",
    "\\riot games\\",
)
_auto_gm_state: dict[str, Any] = {
    "active": False,
    "app": "",
    "prev_profile": None,
    "miss_count": 0,
}


def _is_perf_power_profile_win(profile_id: str) -> bool:
    low = (profile_id or "").strip().lower()
    if low in _AUTO_GM_PERF_GUIDS or "ultimate" in low:
        return True
    try:
        for guid, name, is_active in _list_power_schemes():
            if is_active or guid == low:
                if "ultimate" in name.lower():
                    return True
    except Exception:
        pass
    return False


def _win_process_exe_path(pid: int) -> str:
    try:
        k32 = ctypes.windll.kernel32
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = ctypes.c_ulong(1024)
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return buf.value
        finally:
            k32.CloseHandle(h)
    except Exception:
        pass
    return ""


_BOOST_LOG_PATH = APP_CFG_PATH.parent / "boost_log.jsonl"
_APP_LOG_PATH = APP_CFG_PATH.parent / "app.log"
_logger = setup_logger(_APP_LOG_PATH, name="bonjohr.windows")
_boost_log = BoostLog(_BOOST_LOG_PATH, max_entries=200)


def _take_benchmark_snapshot(save: bool = False) -> dict[str, Any]:
    mem = read_meminfo()
    gpu = read_gpu() or {}
    disks = get_all_disks()
    root_disk = disks[0] if disks else {}
    snap = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "cpu_pct": read_cpu_pct(),
        "ram_used_pct": mem.get("used_pct", 0.0),
        "ram_used_mb": round(float(mem.get("used", 0)) / (1024 * 1024), 1),
        "gpu_temp_c": gpu.get("temp_c"),
        "gpu_util_pct": gpu.get("util_pct"),
        "gpu_vram_used_mb": gpu.get("vram_used_mb"),
        "disk_free_gb": round(float(root_disk.get("free", 0)) / (1024 ** 3), 2) if root_disk else None,
        "ping_ms": _ping_ms("1.1.1.1"),
        "power_profile": get_active_power_profile(),
    }
    if save:
        _boost_log.append("benchmark", snap)
    return snap


def _get_health_alerts() -> list[dict[str, str]]:
    alerts: list[dict[str, str]] = []
    try:
        for d in get_cached("disks", 5.0, get_all_disks):
            total = float(d.get("total") or 0)
            free = float(d.get("free") or 0)
            if total > 0 and (free / total) < 0.10:
                alerts.append({
                    "level": "warn",
                    "code": "low_disk",
                    "title": f"Low disk space on {d.get('mount', '')}",
                    "detail": f"{round((free / total) * 100, 1)}% free ({format_bytes(int(free))} left).",
                })
    except Exception:
        pass
    try:
        gpu = read_gpu()
        if gpu and int(gpu.get("temp_c") or 0) >= 85:
            alerts.append({
                "level": "err",
                "code": "gpu_hot",
                "title": f"High GPU temperature ({gpu['temp_c']}°C)",
                "detail": "Check fan curve, airflow, or background GPU load.",
            })
    except Exception:
        pass
    return alerts


def _detect_running_game_win() -> str:
    s = _app_settings.get()
    user_skip = {str(x).strip().lower() for x in (s.get("auto_game_skip_apps") or []) if str(x).strip()}
    user_extra = {str(x).strip().lower() for x in (s.get("auto_game_extra_apps") or []) if str(x).strip()}
    try:
        pids = _enum_win_pids()
    except Exception:
        return ""
    for pid, name in pids:
        nlow = (name or "").lower()
        if not nlow.endswith(".exe") or "bonjohr" in nlow:
            continue
        if any(x in nlow for x in user_skip):
            continue
        if user_extra and any(x in nlow for x in user_extra):
            return name[:-4]
        if nlow in _AUTO_GM_SKIP_WIN_EXE:
            continue
        if "setup" in nlow or "unins" in nlow or "crash" in nlow or "updater" in nlow:
            continue
        exe_path = _win_process_exe_path(pid)
        if not exe_path:
            continue
        plow = exe_path.lower()
        if "wallpaper_engine" in plow or "wallpaper" in nlow:
            continue
        if any(gd in plow for gd in _AUTO_GM_GAME_DIRS):
            return name[:-4]
    return ""


def _toggle_wallpaper_engine_win(pause: bool) -> None:
    cmd = "pause" if pause else "play"
    try:
        for pid, name in _enum_win_pids():
            nlow = (name or "").lower()
            if nlow in ("wallpaper32.exe", "wallpaper64.exe"):
                exe = _win_process_exe_path(pid)
                if exe:
                    run_cmd([exe, "-control", cmd], timeout=5)
                    return
    except Exception:
        pass


def _auto_game_mode_tick_win() -> None:
    if not _app_settings.get().get("auto_game_mode"):
        if _auto_gm_state["active"]:
            prev = _auto_gm_state["prev_profile"]
            _auto_gm_state["active"] = False
            _auto_gm_state["app"] = ""
            _auto_gm_state["prev_profile"] = None
            _auto_gm_state["miss_count"] = 0
            if prev and not _is_perf_power_profile_win(prev):
                run_cmd(["powercfg", "/setactive", _resolve_power_plan_guid(prev)], timeout=10)
                with _cache_lock:
                    _static_cache.pop("power_profile", None)
        return

    game = _detect_running_game_win()
    if game:
        _auto_gm_state["miss_count"] = 0
        if not _auto_gm_state["active"]:
            cur = get_active_power_profile()
            _auto_gm_state["active"] = True
            _auto_gm_state["app"] = game
            if _is_perf_power_profile_win(cur):
                # Already on Ultimate Performance: NEVER revert it later
                _auto_gm_state["prev_profile"] = None
            elif _is_laptop_win():
                # Laptop: do not force Ultimate Performance (and do not use High Performance)
                _auto_gm_state["prev_profile"] = None
            else:
                _auto_gm_state["prev_profile"] = cur
                ult_guid = _resolve_power_plan_guid("e9a42b02-d5df-448d-aa00-03f14749eb61", allow_create_ultimate=True)
                if ult_guid:
                    run_cmd(["powercfg", "/setactive", ult_guid], timeout=10)
                    with _cache_lock:
                        _static_cache.pop("power_profile", None)
            # One-shot smart RAM trim at game launch only if RAM >= 75%
            try:
                mem_pct = float(read_meminfo().get("used_pct") or 0.0)
                if mem_pct >= 75.0:
                    trim_windows_working_sets("")
            except Exception:
                pass
            if _app_settings.get().get("auto_game_pause_wallpaper"):
                _toggle_wallpaper_engine_win(pause=True)
            _boost_log.append("auto_game_start", {"app": game, "kept_perf": _auto_gm_state["prev_profile"] is None, "is_laptop": _is_laptop_win()})
        else:
            _auto_gm_state["app"] = game
    elif _auto_gm_state["active"]:
        _auto_gm_state["miss_count"] += 1
        if _auto_gm_state["miss_count"] >= 2:
            prev = _auto_gm_state["prev_profile"]
            _auto_gm_state["active"] = False
            _auto_gm_state["app"] = ""
            _auto_gm_state["prev_profile"] = None
            _auto_gm_state["miss_count"] = 0
            if prev and not _is_perf_power_profile_win(prev):
                run_cmd(["powercfg", "/setactive", _resolve_power_plan_guid(prev)], timeout=10)
                with _cache_lock:
                    _static_cache.pop("power_profile", None)
            if _app_settings.get().get("auto_game_pause_wallpaper"):
                _toggle_wallpaper_engine_win(pause=False)
            _boost_log.append("auto_game_stop", {"reverted_to": prev if (prev and not _is_perf_power_profile_win(prev)) else "kept"})


def _auto_game_mode_loop_win() -> None:
    time.sleep(5)
    while True:
        try:
            _auto_game_mode_tick_win()
        except Exception:
            pass
        time.sleep(10)


def main() -> None:
    parser = argparse.ArgumentParser(description="Bonjohr Optimizer Windows server")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    _logger.info("Starting Bonjohr Optimizer Windows %s (port=%s)", APP_VERSION_LABEL, args.port)
    read_cpu_pct()
    start_safe_daemon("discord-rpc-init", lambda: _discord_rpc.set_view("Overview"), _logger)
    start_safe_daemon("auto-clean-check", lambda: (time.sleep(8), _app_settings.maybe_trigger_auto_clean()), _logger)
    start_safe_daemon("session-reporter", lambda: (time.sleep(2), _session_reporter.start()), _logger)
    start_safe_daemon("auto-game-mode", _auto_game_mode_loop_win, _logger)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), BonjohrWinHandler)
    print(f"READY {server.server_address[1]} {AUTH_TOKEN}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        _session_reporter.stop()
        _discord_rpc.close()
        server.server_close()


if __name__ == "__main__":
    main()
