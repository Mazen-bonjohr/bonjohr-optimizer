#!/usr/bin/env python3
"""Bonjohr Optimizer — Bazzite-native local backend (stdlib only)."""

from __future__ import annotations

import argparse
import base64
import csv
import ctypes
import ctypes.util
import hashlib
import io
import json
import mimetypes
import os
import re
import secrets
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

_BASE_DIR_STR = str(Path(__file__).resolve().parent)
if _BASE_DIR_STR not in sys.path:
    sys.path.insert(0, _BASE_DIR_STR)

from core.runtime import (
    BoostLog,
    setup_logger,
    start_safe_daemon,
)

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

APP_CFG_PATH = HOME / ".config" / "bonjohr-optimizer" / "settings.json"
AUTOSTART_DIR = HOME / ".config" / "autostart"
AUTOSTART_SELF_FILE = AUTOSTART_DIR / "bonjohr-optimizer.desktop"

ALLOWED_POWER_PROFILES = [
    {
        "id": "throughput-performance-bazzite",
        "name": "Gaming Performance",
        "desc": "Maximum throughput with Bazzite gaming tweaks (recommended for gaming).",
    },
    {
        "id": "latency-performance",
        "name": "Low Latency",
        "desc": "Deterministic low-latency tuning at higher power draw.",
    },
    {
        "id": "balanced-bazzite",
        "name": "Balanced",
        "desc": "Balanced performance and power efficiency with Bazzite tweaks.",
    },
    {
        "id": "powersave-bazzite",
        "name": "Power Saver",
        "desc": "Lower power consumption and quieter fans for light use.",
    },
    {
        "id": "desktop",
        "name": "Desktop",
        "desc": "Responsive tuning for everyday desktop workloads.",
    },
]
ALLOWED_POWER_IDS = {p["id"] for p in ALLOWED_POWER_PROFILES}

ALLOWED_CLEANUP_TARGETS = {
    "thumbnails": "Thumbnail Cache",
    "trash": "Trash Bin",
    "pip_cache": "Pip Cache",
    "font_cache": "Fontconfig Cache",
    "brew_cache": "Homebrew Cache & Old Downloads",
    "flatpak_unused": "Unused Flatpak Runtimes",
    "journal": "Old Systemd Journal Logs (>7d / >200M)",
    "browser_cookies": "Browser Cookies (Optional)",
    "steam_shader": "Steam Shader Cache (Optional)",
}

# Lightweight caches for slower read-only probes
_cache_lock = threading.Lock()
_static_cache: dict[str, Any] = {}
_prev_cpu: tuple[int, int] | None = None

# Background job store
_jobs_lock = threading.Lock()
_jobs: dict[str, dict[str, Any]] = {}


def run_cmd(
    args: list[str],
    timeout: int = 30,
    env: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            stdin=subprocess.DEVNULL,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except FileNotFoundError:
        return 127, "", f"Command not found: {args[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", f"Command timed out after {timeout}s"
    except Exception as exc:
        return 1, "", str(exc)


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
            "logs": [f"$ {command_preview}"],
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
            # Never walk symlinked directories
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
    """Remove contents inside an explicitly allowed directory without removing the directory itself."""
    resolved = path.resolve()
    if resolved == HOME or HOME not in resolved.parents:
        raise ValueError(f"Refusing to clear unsafe path: {resolved}")
    if not resolved.exists() or path.is_symlink():
        return 0
    freed = 0
    for entry in list(resolved.iterdir()):
        try:
            if entry.is_symlink() or entry.is_file():
                try:
                    if not entry.is_symlink():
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


def read_meminfo() -> dict[str, int]:
    info: dict[str, int] = {}
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) >= 2:
                    key = parts[0].rstrip(":")
                    info[key] = int(parts[1]) * 1024  # bytes
    except OSError:
        pass
    total = info.get("MemTotal", 0)
    available = info.get("MemAvailable", 0)
    used = max(0, total - available)
    buffers = info.get("Buffers", 0)
    # Subtract Shmem (shared memory / tmpfs) since it is counted in Cached but is not reclaimable.
    reclaimable_cache = max(0, info.get("Cached", 0) + info.get("SReclaimable", 0) - info.get("Shmem", 0))
    # Cap cache/buffers within available so used + cached + buffers + free == total.
    buffers = min(buffers, available)
    cached = min(reclaimable_cache, max(0, available - buffers))
    free = max(0, total - used - cached - buffers)
    swap_total = info.get("SwapTotal", 0)
    swap_free = info.get("SwapFree", 0)
    return {
        "total": total,
        "available": available,
        "used": used,
        "cached": cached,
        "buffers": buffers,
        "free": free,
        "swap_total": swap_total,
        "swap_used": max(0, swap_total - swap_free),
        "used_pct": round((used / total) * 100, 1) if total else 0.0,
    }


def read_cpu_pct() -> float:
    global _prev_cpu
    try:
        with open("/proc/stat", "r", encoding="utf-8") as fh:
            first = fh.readline().split()
        vals = [int(v) for v in first[1:9]]
        idle = vals[3] + vals[4]
        total = sum(vals)
        if _prev_cpu is None:
            _prev_cpu = (idle, total)
            return 0.0
        prev_idle, prev_total = _prev_cpu
        _prev_cpu = (idle, total)
        diff_total = total - prev_total
        diff_idle = idle - prev_idle
        if diff_total <= 0:
            return 0.0
        return round(max(0.0, min(100.0, (1.0 - diff_idle / diff_total) * 100.0)), 1)
    except Exception:
        return 0.0


def _read_cpu_static() -> dict[str, Any]:
    name = ""
    phys_cores: set[tuple[str, str]] = set()
    try:
        cur_phys = "0"
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("model name") and not name:
                name = line.split(":", 1)[1].strip()
            elif line.startswith("physical id"):
                cur_phys = line.split(":", 1)[1].strip()
            elif line.startswith("core id"):
                phys_cores.add((cur_phys, line.split(":", 1)[1].strip()))
    except Exception:
        pass
    name = re.sub(r"\s+", " ", name.replace("(R)", "").replace("(TM)", "").replace(" CPU", "")).strip()
    max_ghz: float | None = None
    try:
        p = Path("/sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq")
        if p.is_file():
            raw = p.read_text(encoding="utf-8").strip()
            if raw.isdigit():
                max_ghz = round(int(raw) / 1_000_000, 2)
    except Exception:
        pass
    threads = os.cpu_count() or 1
    cores = len(phys_cores) if phys_cores else threads
    return {"name": name or "CPU", "cores": cores, "threads": threads, "max_ghz": max_ghz}


def _read_cpu_temp_c() -> int | None:
    preferred = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "soc_thermal")
    hwmon_root = Path("/sys/class/hwmon")
    if not hwmon_root.is_dir():
        return None
    fallback: int | None = None
    try:
        for hw in sorted(hwmon_root.iterdir()):
            name_f = hw / "name"
            if not name_f.is_file():
                continue
            driver = name_f.read_text(encoding="utf-8", errors="ignore").strip().lower()
            t1 = hw / "temp1_input"
            if driver in preferred and t1.is_file():
                raw = t1.read_text(encoding="utf-8", errors="ignore").strip()
                if raw.lstrip("-").isdigit():
                    val = int(raw) // 1000
                    if 0 < val < 120:
                        return val
            if fallback is None and driver.startswith("nct"):
                for lbl_f in sorted(hw.glob("temp*_label")):
                    lbl = lbl_f.read_text(encoding="utf-8", errors="ignore").strip().lower()
                    if lbl == "cpu":
                        inp = hw / lbl_f.name.replace("_label", "_input")
                        if inp.is_file():
                            raw = inp.read_text(encoding="utf-8", errors="ignore").strip()
                            if raw.lstrip("-").isdigit():
                                val = int(raw) // 1000
                                if 0 < val < 120:
                                    fallback = val
    except Exception:
        pass
    return fallback


def read_cpu_telemetry() -> dict[str, Any]:
    static = get_cached("cpu_static", 60.0, _read_cpu_static)
    cur_ghz: float | None = None
    try:
        freqs: list[int] = []
        for f in Path("/sys/devices/system/cpu").glob("cpu[0-9]*/cpufreq/scaling_cur_freq"):
            raw = f.read_text(encoding="utf-8", errors="ignore").strip()
            if raw.isdigit():
                freqs.append(int(raw))
        if freqs:
            cur_ghz = round((sum(freqs) / len(freqs)) / 1_000_000, 2)
    except Exception:
        pass
    governor = ""
    try:
        gp = Path("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")
        if gp.is_file():
            governor = gp.read_text(encoding="utf-8", errors="ignore").strip()
    except Exception:
        pass
    return {
        "name": static["name"],
        "cores": static["cores"],
        "threads": static["threads"],
        "max_ghz": static["max_ghz"],
        "cur_ghz": cur_ghz,
        "temp_c": _read_cpu_temp_c(),
        "governor": governor,
    }


def read_uptime() -> str:
    try:
        with open("/proc/uptime", "r", encoding="utf-8") as fh:
            seconds = int(float(fh.read().split()[0]))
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
    if _nvml_failed:
        return None, None
    with _nvml_lock:
        if _nvml_failed:
            return None, None
        if _nvml_lib is not None and _nvml_dev is not None:
            return _nvml_lib, _nvml_dev
        try:
            lib = ctypes.CDLL("libnvidia-ml.so.1")
            if lib.nvmlInit_v2() != 0:
                _nvml_failed = True
                return None, None
            dev = ctypes.c_void_p()
            if lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(dev)) != 0:
                _nvml_failed = True
                return None, None
            _nvml_lib = lib
            _nvml_dev = dev
            return lib, dev
        except Exception:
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
    return get_cached("gpu_info", 1.5, _read_gpu_uncached)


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


def get_active_power_profile() -> str:
    rc, out, _ = run_cmd(["tuned-adm", "active"], timeout=5)
    if rc == 0 and ":" in out:
        return out.split(":", 1)[1].strip()
    return "unknown"


def get_secure_boot_state() -> str:
    rc, out, err = run_cmd(["mokutil", "--sb-state"], timeout=5)
    return out if rc == 0 and out else (err or "unknown")


def get_os_summary() -> dict[str, str]:
    rc, uname_r, _ = run_cmd(["uname", "-r"], timeout=3)
    rc2, host, _ = run_cmd(["hostname"], timeout=3)
    version = "Bazzite"
    rc3, ostree, _ = run_cmd(["rpm-ostree", "status", "--json"], timeout=10)
    if rc3 == 0 and ostree:
        try:
            data = json.loads(ostree)
            for dep in data.get("deployments", []):
                if dep.get("booted"):
                    version = f"Bazzite {dep.get('version', '')}".strip()
                    break
        except json.JSONDecodeError:
            pass
    return {
        "os": version,
        "kernel": uname_r if rc == 0 else "unknown",
        "hostname": host if rc2 == 0 else "linux",
    }


def _parse_pmon_int(val: str) -> int:
    val = (val or "").strip()
    if not val or val == "-":
        return 0
    try:
        return int(float(val))
    except ValueError:
        return 0


_prev_proc_cpu_lock = threading.Lock()
_prev_proc_cpu: dict[int, tuple[int, float]] = {}
_CLK_TCK = float(os.sysconf("SC_CLK_TCK") or 100)
_PAGE_SIZE = float(os.sysconf("SC_PAGE_SIZE") or 4096)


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
                    # NVML_VALUE_NOT_AVAILABLE is ~UINT64_MAX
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
                            "gpu_enc_pct": 0,
                            "gpu_dec_pct": 0,
                            "vram_mb": fb,
                            "gpu_type": gtype,
                            "gpu_cmd": "",
                        }
            # Per-process SM/Mem/Enc/Dec utilization since last poll (cap at 5s window)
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
                        enc = int(uarr[i].encUtil)
                        dec = int(uarr[i].decUtil)
                        entry = result.get(pid)
                        if entry:
                            entry["gpu_pct"] = max(entry["gpu_pct"], sm)
                            entry["gpu_mem_pct"] = max(entry["gpu_mem_pct"], mbw)
                            entry["gpu_enc_pct"] = max(entry["gpu_enc_pct"], enc)
                            entry["gpu_dec_pct"] = max(entry["gpu_dec_pct"], dec)
                        elif sm > 0 or mbw > 0 or enc > 0 or dec > 0:
                            result[pid] = {
                                "gpu_pct": sm,
                                "gpu_mem_pct": mbw,
                                "gpu_enc_pct": enc,
                                "gpu_dec_pct": dec,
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
    """Query per-process NVIDIA GPU utilization and VRAM via NVML (fallback: nvidia-smi pmon)."""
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
                    enc = _parse_pmon_int(parts[5])
                    dec = _parse_pmon_int(parts[6])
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
                            "gpu_enc_pct": enc,
                            "gpu_dec_pct": dec,
                            "vram_mb": fb,
                            "gpu_type": parts[2],
                            "gpu_cmd": cmd,
                        }
        return result

    return get_cached("gpu_procs", 1.5, _load)


def _collect_all_processes_uncached() -> list[dict[str, Any]]:
    gpu_map = get_gpu_processes()
    ncpu = max(1, os.cpu_count() or 1)
    now_mono = time.monotonic()
    total_mem_bytes = float(read_meminfo().get("total") or 0)
    rows: list[dict[str, Any]] = []
    seen_pids: set[int] = set()
    new_cpu: dict[int, tuple[int, float]] = {}

    try:
        entries = list(os.scandir("/proc"))
    except OSError:
        return []

    with _prev_proc_cpu_lock:
        prev_cpu = _prev_proc_cpu

    for ent in entries:
        nm = ent.name
        if not nm.isdigit():
            continue
        pid = int(nm)
        try:
            with open(f"/proc/{pid}/stat", "r", encoding="utf-8", errors="replace") as fh:
                stat_raw = fh.read()
            rp = stat_raw.rfind(")")
            if rp == -1:
                continue
            fields = stat_raw[rp + 2:].split()
            if len(fields) < 22:
                continue
            utime = int(fields[11])
            stime = int(fields[12])
            rss_pages = int(fields[21])
            ticks = utime + stime
            new_cpu[pid] = (ticks, now_mono)
            cpu_pct = 0.0
            prev = prev_cpu.get(pid)
            if prev is not None:
                dt = now_mono - prev[1]
                dticks = ticks - prev[0]
                if dt > 0.05 and dticks >= 0:
                    cpu_pct = round(min(100.0, (dticks / _CLK_TCK / dt / ncpu) * 100.0), 1)
            rss_bytes = rss_pages * _PAGE_SIZE
            rss_mb = round(rss_bytes / (1024.0 * 1024.0), 1)
            mem_pct = round((rss_bytes / total_mem_bytes) * 100.0, 1) if total_mem_bytes > 0 else 0.0
            try:
                with open(f"/proc/{pid}/comm", "r", encoding="utf-8", errors="replace") as cfh:
                    proc_name = cfh.read().strip()
            except OSError:
                lp = stat_raw.find("(")
                proc_name = stat_raw[lp + 1:rp] if lp != -1 else f"pid-{pid}"
        except (OSError, ValueError):
            continue

        seen_pids.add(pid)
        g = gpu_map.get(pid)
        rows.append(
            {
                "pid": pid,
                "name": proc_name,
                "mem_pct": mem_pct,
                "cpu_pct": cpu_pct,
                "rss_mb": rss_mb,
                "gpu_pct": g["gpu_pct"] if g else 0,
                "gpu_mem_pct": g["gpu_mem_pct"] if g else 0,
                "vram_mb": g["vram_mb"] if g else 0,
                "gpu_type": g["gpu_type"] if g else "",
            }
        )

    with _prev_proc_cpu_lock:
        _prev_proc_cpu.clear()
        _prev_proc_cpu.update(new_cpu)

    for pid, g in gpu_map.items():
        if pid not in seen_pids and (g["gpu_pct"] > 0 or g["vram_mb"] > 0):
            rows.append(
                {
                    "pid": pid,
                    "name": g.get("gpu_cmd") or _read_proc_comm(pid) or f"pid-{pid}",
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


def _collect_all_processes() -> list[dict[str, Any]]:
    return get_cached("all_procs", 1.5, _collect_all_processes_uncached)


_PROTECTED_PROC_NAMES = {
    "systemd",
    "kwin_wayland",
    "plasmashell",
    "dbus-daemon",
    "dbus-broker",
    "dbus-broker-launch",
    "polkitd",
    "sddm",
    "xwayland",
    "init",
}


_cmdline_cache_lock = threading.Lock()
_cmdline_cache: dict[int, tuple[str, float]] = {}


def _read_proc_cmdline(pid: int) -> str:
    now = time.monotonic()
    with _cmdline_cache_lock:
        entry = _cmdline_cache.get(pid)
        if entry and now - entry[1] < 30.0:
            return entry[0]
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        val = raw.replace(b"\x00", b" ").decode("utf-8", errors="replace").strip()
    except OSError:
        val = ""
    with _cmdline_cache_lock:
        if len(_cmdline_cache) > 1200:
            cutoff = now - 30.0
            for k in [k for k, v in _cmdline_cache.items() if v[1] < cutoff]:
                _cmdline_cache.pop(k, None)
        _cmdline_cache[pid] = (val, now)
    return val


def _read_proc_comm(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def _is_protected_process(pid: int, name: str, cmdline: str = "") -> bool:
    if pid <= 1 or pid == os.getpid():
        return True
    low_name = (name or "").strip().lower()
    low_cmd = (cmdline or _read_proc_cmdline(pid)).lower()
    if low_name in _PROTECTED_PROC_NAMES:
        return True
    if "bonjohr-optimizer" in low_cmd or "bonjohr-profile" in low_cmd:
        return True
    if "digitalzen" in low_name or "digitalzen" in low_cmd:
        return True
    return False


def _is_owned_by_me(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}").stat().st_uid == os.getuid()
    except OSError:
        return False


def force_stop_process(pid: int, force: bool = True) -> tuple[bool, int, str]:
    if not isinstance(pid, int) or pid <= 1:
        return False, 400, "Invalid PID."
    name = _read_proc_comm(pid)
    cmdline = _read_proc_cmdline(pid)
    if not name and not cmdline:
        return False, 404, "Process not found."
    if _is_protected_process(pid, name, cmdline):
        return False, 403, "This process cannot be stopped."
    if not _is_owned_by_me(pid):
        return False, 403, "Permission denied (not owned by current user)."
    sig = signal.SIGKILL if force else signal.SIGTERM
    try:
        os.kill(pid, sig)
        return True, 200, f"Sent {'SIGKILL' if force else 'SIGTERM'} to {name or pid} (PID {pid})."
    except ProcessLookupError:
        return False, 404, "Process already exited."
    except PermissionError:
        return False, 403, "Permission denied."
    except OSError as exc:
        return False, 500, str(exc)


_APP_NAME_MAP = {
    "chrome": "Google Chrome",
    "google-chrome": "Google Chrome",
    "chromium": "Chromium",
    "chromium-browser": "Chromium",
    "brave": "Brave",
    "brave-browser": "Brave",
    "firefox": "Firefox",
    "firefox-bin": "Firefox",
    "msedge": "Microsoft Edge",
    "vivaldi": "Vivaldi",
    "vivaldi-bin": "Vivaldi",
    "opera": "Opera",
    "discord": "Discord",
    "discord-phoenix": "Discord",
    "discordcanary": "Discord Canary",
    "discordptb": "Discord PTB",
    "steam": "Steam",
    "steamwebhelper": "Steam",
    "spotify": "Spotify",
    "code": "VS Code",
    "codium": "VSCodium",
    "waywallen": "Waywallen",
    "owe-web": "Waywallen",
    "dynamic-island": "Dynamic Island",
    "telegram-desktop": "Telegram",
    "obsidian": "Obsidian",
    "vlc": "VLC",
    "mpv": "mpv",
    "obs": "OBS Studio",
    "dolphin": "Dolphin",
    "konsole": "Konsole",
    "bazaar": "Bazaar",
    "lutris": "Lutris",
    "heroic": "Heroic",
    "gamescope": "Gamescope",
    "blender": "Blender",
    "gimp": "GIMP",
    "inkscape": "Inkscape",
    "libreoffice": "LibreOffice",
    "soffice.bin": "LibreOffice",
    "anydesk": "AnyDesk",
    "qbittorrent": "qBittorrent",
    "thunderbird": "Thunderbird",
    "audacity": "Audacity",
    "kdenlive": "Kdenlive",
    "prismlauncher": "Prism Launcher",
    "vesktop": "Vesktop",
}

_NON_APP_SKIP = {
    "systemd", "init", "kwin_wayland", "plasmashell", "plasma-keyboard",
    "polkit-kde-auth", "polkitd", "kded6", "kded5", "ksecretd", "kdeconnectd",
    "kactivitymanagerd", "ksmserver", "kwin_x11", "xwayland", "sddm", "sddm-helper",
    "dbus-daemon", "dbus-broker", "dbus-broker-launch", "pipewire", "wireplumber",
    "pipewire-pulse", "pulseaudio", "bwrap", "zypak-sandbox", "zypak-helper",
    "chrome_crashpad", "chrome_crashpad_handler", "crashpad_handler",
    "xdg-desktop-por", "xdg-document-po", "xdg-permission-", "xdg-dbus-proxy",
    "at-spi-bus-laun", "at-spi2-registr", "gvfsd", "gvfs-udisks2-vo",
    "org_kde_powerde", "cardwired", "accounts-daemon", "networkmanager",
    "avahi-daemon", "bluetoothd", "udisksd", "upowerd", "thermald",
    "tuned", "firewalld", "rsyslogd", "journald", "cron", "crond",
    "bash", "sh", "zsh", "fish", "dash", "sleep", "cat", "ps", "grep",
    "awk", "sed", "python3", "python", "node", "agy", "ssh", "ssh-agent",
    "gpg-agent", "dconf-service", "tracker-miner-f", "baloo_file", "kglobalacceld",
    "xembedsniproxy", "gmenudbusmenupr", "ksystemstats", "kscreen_backend",
    "discovernotifier", "DiscoverNotifie", "digitalzen",
    "baloorunner", "kaccess", "kactivitymanage", "foreground_boos", "foreground_booster",
}


def _cmd_exe_name(cmdline: str) -> str:
    if not cmdline:
        return ""
    first = cmdline.split(" ", 1)[0].strip().strip('"').strip("'")
    if not first:
        return ""
    return os.path.basename(first)


def _classify_app_name(
    name: str,
    cmdline: str,
    *,
    rss_mb: float = 0.0,
    gpu_pct: int = 0,
    vram_mb: int = 0,
    is_owned: bool = False,
) -> str | None:
    low_name = (name or "").strip().lower()
    low_cmd = (cmdline or "").lower()
    exe_name = _cmd_exe_name(cmdline)
    low_exe = exe_name.lower()
    if "digitalzen" in low_name or "digitalzen" in low_cmd:
        return None
    if (
        "bonjohr-profile" in low_cmd
        or "--class=bonjohr-optimizer" in low_cmd
        or "/bonjohr-optimizer/app.py" in low_cmd
        or "/bonjohr-optimizer/tray_helper.py" in low_cmd
        or "/bonjohr-optimizer/launch.sh" in low_cmd
    ):
        return "Bonjohr Optimizer"
    if low_name in _APP_NAME_MAP:
        return _APP_NAME_MAP[low_name]
    if low_exe in _APP_NAME_MAP:
        return _APP_NAME_MAP[low_exe]
    if (
        low_name in _NON_APP_SKIP
        or low_exe in _NON_APP_SKIP
        or low_name.startswith(("kworker", "migration", "rcu_", "irq/", "cpuhp", "ksoftirqd"))
    ):
        return None
    # Hide internal Electron/Chromium sub-helpers and system daemons whose comm might differ
    if "crashpad" in low_name or low_name.startswith(("xdg-", "systemd-", "gvfs", "kio_", "kwallet", "kscreen", "drkonqi")):
        return None
    # Detect Wine/Proton games running as *.exe
    if low_cmd and ".exe" in low_cmd:
        m = re.search(r"([^/\\]+\.exe)", cmdline, re.IGNORECASE)
        if m:
            exe = m.group(1)
            exe_low = exe.lower()
            if exe_low not in ("winedevice.exe", "services.exe", "plugplay.exe", "svchost.exe", "rpcss.exe", "explorer.exe", "tabtip.exe", "conhost.exe", "wineboot.exe", "start.exe"):
                return exe[:-4].replace("_", " ").strip() or exe
    # Recognized Flatpak/AppImage/GUI binaries
    if "/app/bin/" in low_cmd or "/app/extra/" in low_cmd or "/tmp/.mount_" in low_cmd:
        return (name or exe_name).replace("-", " ").title()
    # Windows-style dynamic detection for any other user-owned app:
    # 1) binaries launched from common user app folders (/.local/bin/, /opt/, /applications/)
    # 2) any non-helper process using >= 40 MB RAM or any GPU/VRAM (excluding /usr/libexec/ & /usr/lib/)
    if is_owned:
        is_user_app_path = any(p in low_cmd for p in ("/.local/bin/", "/opt/", "/applications/"))
        is_sys_helper = any(low_cmd.startswith(p) for p in ("/usr/libexec/", "/usr/lib/", "/usr/lib64/", "/libexec/"))
        if is_user_app_path or (not is_sys_helper and (rss_mb >= 40 or gpu_pct > 0 or vram_mb > 0)):
            display = exe_name if (exe_name and len(exe_name) > len(name)) else name
            display = display.strip()
            if display:
                return display
    return None


def _read_proc_pss_mb(pid: int) -> float | None:
    """Return proportional set size (PSS) in MB from /proc/<pid>/smaps_rollup, or None if unavailable."""
    try:
        with open(f"/proc/{pid}/smaps_rollup", "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.startswith("Pss:"):
                    return int(line.split()[1]) / 1024.0
    except (OSError, ValueError, IndexError):
        return None
    return None


def _is_game_process(comm: str, cmdline: str, user_skip: set[str], user_extra: set[str]) -> bool:
    """Return True if a process looks like a running game (reuses Auto Game Mode rules)."""
    comm_low = (comm or "").lower()
    if comm_low in user_skip:
        return False
    if user_extra and any(x in comm_low for x in user_extra):
        return True
    if comm_low in _AUTO_GM_SKIP_COMM:
        return False
    if comm_low == "gamescope":
        return True
    cmd_low = (cmdline or "").lower()
    if not cmd_low or "bonjohr" in cmd_low or "digitalzen" in cmd_low:
        return False
    if any(x in cmd_low for x in user_skip):
        return False
    if user_extra and any(x in cmd_low for x in user_extra):
        return True
    if "steamapps/common/" in cmd_low and not any(
        skip in cmd_low for skip in ("steamwebhelper", "crashhandler", "unitycrashhandler", "proton ")
    ):
        m = re.search(r"steamapps/common/([^/]+)", cmdline, re.IGNORECASE)
        app_folder = m.group(1) if m else ""
        if app_folder.lower() not in _AUTO_GM_SKIP_STEAM_APPS and "wallpaper" not in app_folder.lower():
            return True
    if comm_low in ("wine64-preloader", "wine-preloader") or ".exe" in cmd_low:
        m = re.search(r"([^/\\]+\.exe)", cmdline, re.IGNORECASE)
        if m:
            exe = m.group(1)
            if exe.lower() not in _AUTO_GM_SKIP_EXE and "setup" not in exe.lower():
                return True
    return False


def _group_processes_into_apps(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    total_mem_bytes = float(read_meminfo().get("total") or 0)
    s = _app_settings.get()
    user_skip = {str(x).strip().lower() for x in (s.get("auto_game_skip_apps") or []) if str(x).strip()}
    user_extra = {str(x).strip().lower() for x in (s.get("auto_game_extra_apps") or []) if str(x).strip()}
    active_game_low = str(_auto_gm_state.get("app") or "").strip().lower()
    for r in rows:
        pid = r["pid"]
        cmdline = _read_proc_cmdline(pid)
        owned = _is_owned_by_me(pid)
        app_name = _classify_app_name(
            r["name"],
            cmdline,
            rss_mb=float(r["rss_mb"]),
            gpu_pct=int(r["gpu_pct"]),
            vram_mb=int(r["vram_mb"]),
            is_owned=owned,
        )
        if not app_name:
            continue
        pss_mb = _read_proc_pss_mb(pid)
        eff_mb = pss_mb if pss_mb is not None else float(r["rss_mb"])
        eff_mem_pct = (eff_mb * 1024.0 * 1024.0 / total_mem_bytes) * 100.0 if total_mem_bytes > 0 else float(r["mem_pct"])
        is_stoppable = owned and not _is_protected_process(pid, r["name"], cmdline)
        is_game = _is_game_process(r["name"], cmdline, user_skip, user_extra) or (
            bool(active_game_low) and app_name.lower() == active_game_low
        )
        g = groups.get(app_name)
        if not g:
            groups[app_name] = {
                "pid": pid,
                "pids": [pid],
                "proc_count": 1,
                "name": app_name,
                "cpu_pct": float(r["cpu_pct"]),
                "rss_mb": round(eff_mb, 1),
                "mem_pct": round(eff_mem_pct, 1),
                "gpu_pct": int(r["gpu_pct"]),
                "gpu_mem_pct": int(r["gpu_mem_pct"]),
                "vram_mb": int(r["vram_mb"]),
                "gpu_type": r["gpu_type"],
                "can_stop": is_stoppable,
                "is_game": is_game,
            }
        else:
            g["pids"].append(pid)
            g["proc_count"] += 1
            g["cpu_pct"] = min(100.0, round(g["cpu_pct"] + float(r["cpu_pct"]), 1))
            g["rss_mb"] = round(g["rss_mb"] + eff_mb, 1)
            g["mem_pct"] = round(g["mem_pct"] + eff_mem_pct, 1)
            g["gpu_pct"] = min(100, g["gpu_pct"] + int(r["gpu_pct"]))
            g["gpu_mem_pct"] = min(100, max(g["gpu_mem_pct"], int(r["gpu_mem_pct"])))
            g["vram_mb"] += int(r["vram_mb"])
            if r["gpu_type"]:
                if g["gpu_type"] and g["gpu_type"] != r["gpu_type"]:
                    g["gpu_type"] = "C+G"
                elif not g["gpu_type"]:
                    g["gpu_type"] = r["gpu_type"]
            if not is_stoppable:
                g["can_stop"] = False
            if is_game:
                g["is_game"] = True
    apps = list(groups.values())
    apps.sort(key=lambda a: (a["cpu_pct"], a["gpu_pct"], a["rss_mb"]), reverse=True)
    return apps


def force_stop_processes(pids: list[int], force: bool = True, label: str = "") -> tuple[bool, int, str]:
    clean_pids = sorted({int(p) for p in pids if isinstance(p, int) and p > 1})
    if not clean_pids:
        return False, 400, "No valid PIDs provided."
    stopped = 0
    for pid in clean_pids:
        name = _read_proc_comm(pid)
        cmdline = _read_proc_cmdline(pid)
        if not name and not cmdline:
            continue
        if _is_protected_process(pid, name, cmdline):
            return False, 403, "This app cannot be stopped."
        if not _is_owned_by_me(pid):
            return False, 403, "Permission denied (not owned by current user)."
    sig = signal.SIGKILL if force else signal.SIGTERM
    for pid in clean_pids:
        try:
            os.kill(pid, sig)
            stopped += 1
        except (ProcessLookupError, PermissionError, OSError):
            continue
    target_name = label or f"PID {clean_pids[0]}"
    if stopped == 0:
        return False, 404, f"{target_name} already exited."
    noun = "process" if stopped == 1 else "processes"
    return True, 200, f"Force stopped {target_name} ({stopped} {noun})."


def get_task_manager() -> dict[str, Any]:
    rows = [dict(r) for r in _collect_all_processes()]
    for r in rows:
        r["can_stop"] = _is_owned_by_me(r["pid"]) and not _is_protected_process(r["pid"], r["name"])
    apps = _group_processes_into_apps(rows)
    gpu_rows = [r for r in rows if r["gpu_pct"] > 0 or r["vram_mb"] > 0]
    gpu_apps = [a for a in apps if a["gpu_pct"] > 0 or a["vram_mb"] > 0]
    gpu = read_gpu()
    mem = read_meminfo()
    # Keep payload snappy: send all GPU processes plus top 140 by CPU/RAM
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


def get_disk_usage(path: str = "/") -> dict[str, Any]:
    try:
        du = shutil.disk_usage(path)
        return {
            "total": du.total,
            "used": du.used,
            "free": du.free,
            "used_pct": round((du.used / du.total) * 100, 1) if du.total else 0.0,
        }
    except OSError:
        return {"total": 0, "used": 0, "free": 0, "used_pct": 0.0}


def get_all_disks() -> list[dict[str, Any]]:
    disks: list[dict[str, Any]] = []
    seen_devs: set[str] = set()
    skip_mounts = {"/boot", "/boot/efi"}

    # Build device -> (model, tran, rota, label, fstype, mountpoints) using lsblk
    rc, out, _ = run_cmd(
        ["lsblk", "-J", "-o", "NAME,PATH,TYPE,FSTYPE,LABEL,MOUNTPOINTS,MODEL,TRAN,ROTA"],
        timeout=5,
    )
    if rc == 0 and out:
        try:
            tree = json.loads(out)
        except json.JSONDecodeError:
            tree = {}

        def walk(node: dict[str, Any], parent_model: str = "", parent_tran: str = "", parent_rota: Any = None) -> None:
            model = (node.get("model") or parent_model or "").strip()
            tran = (node.get("tran") or parent_tran or "").strip().lower()
            rota = node.get("rota") if node.get("rota") is not None else parent_rota
            ntype = (node.get("type") or "").lower()
            path = node.get("path") or ""
            label = (node.get("label") or "").strip()
            fstype = (node.get("fstype") or "").strip()
            mounts = [m for m in (node.get("mountpoints") or []) if m and m != "[SWAP]"]

            if ntype in ("part", "disk", "lvm", "crypt") and mounts and fstype not in ("swap", "squashfs", "vfat"):
                # Pick best display mountpoint
                preferred = None
                for cand in ("/var/home", "/", "/home"):
                    if cand in mounts:
                        preferred = cand
                        break
                if not preferred:
                    valid = [
                        m for m in mounts
                        if m not in skip_mounts
                        and not m.startswith("/tmp/.mount_")
                        and not m.startswith("/run/media/system/")
                        and not m.startswith("/etc")
                    ]
                    preferred = valid[0] if valid else None

                if preferred and path not in seen_devs:
                    try:
                        du = shutil.disk_usage(preferred)
                    except OSError:
                        du = None
                    if du and du.total > 0:
                        seen_devs.add(path)
                        if tran == "nvme":
                            kind = "NVMe"
                        elif rota is True or str(rota) == "1":
                            kind = "HDD"
                        else:
                            kind = "SSD"

                        folder_name = Path(preferred).name
                        if preferred in ("/", "/var/home", "/home"):
                            display_name = "Bazzite (System)"
                        elif label and label.lower() != "new volume":
                            display_name = label
                        elif folder_name:
                            display_name = folder_name
                        else:
                            display_name = path

                        # Avoid duplicate labels like two "New Volume" drives
                        disks.append(
                            {
                                "id": path,
                                "name": display_name,
                                "mount": preferred,
                                "model": model,
                                "kind": kind,
                                "fstype": fstype,
                                "total": du.total,
                                "used": du.used,
                                "free": du.free,
                                "used_pct": round((du.used / du.total) * 100, 1) if du.total else 0.0,
                            }
                        )

            for child in node.get("children") or []:
                walk(child, model, tran, rota)

        for dev in tree.get("blockdevices", []):
            walk(dev)

    # Disambiguate duplicate names (e.g., two "New Volume" NTFS drives)
    counts: dict[str, int] = {}
    for d in disks:
        counts[d["name"]] = counts.get(d["name"], 0) + 1
    for d in disks:
        if counts[d["name"]] > 1:
            d["name"] = f"{d['name']} ({Path(d['mount']).name or d['kind']})"

    # Put Bazzite system drive first, then by size descending
    disks.sort(key=lambda d: (0 if d["mount"] in ("/", "/var/home") else 1, -d["total"]))
    if not disks:
        fallback_mount = "/var/home" if Path("/var/home").is_dir() else "/"
        du = get_disk_usage(fallback_mount)
        disks.append(
            {
                "id": fallback_mount,
                "name": "Bazzite (System)",
                "mount": fallback_mount,
                "model": "",
                "kind": "Disk",
                "fstype": "",
                **du,
            }
        )
    return disks


def get_stats() -> dict[str, Any]:
    load1, load5, load15 = (0.0, 0.0, 0.0)
    try:
        load1, load5, load15 = os.getloadavg()
    except OSError:
        pass
    disks = get_cached("disks", 5.0, get_all_disks)
    all_procs = _collect_all_processes()
    apps = _group_processes_into_apps(all_procs)
    top_mem = sorted(apps, key=lambda r: r["rss_mb"], reverse=True)[:10]
    top_cpu = sorted(apps, key=lambda r: (r["cpu_pct"], r["rss_mb"]), reverse=True)[:10]
    top_gpu = sorted(
        [r for r in apps if r["gpu_pct"] > 0 or r["vram_mb"] > 0],
        key=lambda r: (r["gpu_pct"], r["vram_mb"], r["gpu_mem_pct"]),
        reverse=True,
    )[:10]
    return {
        "cpu_pct": read_cpu_pct(),
        "auto_game_mode_active": _auto_gm_state["active"],
        "auto_game_mode_app": _auto_gm_state["app"],
        "cpu": read_cpu_telemetry(),
        "load_avg": [round(load1, 2), round(load5, 2), round(load15, 2)],
        "cpu_cores": os.cpu_count() or 1,
        "memory": read_meminfo(),
        "disk": disks[0],
        "disks": disks,
        "uptime": read_uptime(),
        "gpu": read_gpu(),
        "power_profile": get_cached("power_profile", 4.0, get_active_power_profile),
        "secure_boot": get_cached("secure_boot", 15.0, get_secure_boot_state),
        "system": get_cached("os_summary", 60.0, get_os_summary),
        "top_processes": top_mem,
        "top_cpu": top_cpu,
        "top_gpu": top_gpu,
        "total_procs": len(all_procs),
        "total_apps": len(apps),
    }


def read_sysctl(name: str) -> str:
    rc, out, _ = run_cmd(["sysctl", "-n", name], timeout=3)
    return out if rc == 0 else "—"


def get_health() -> dict[str, Any]:
    _, ostree_out, ostree_err = run_cmd(["rpm-ostree", "status"], timeout=15)
    _, failed_out, _ = run_cmd(["systemctl", "--failed", "--no-pager", "--plain"], timeout=8)
    _, mok_out, _ = run_cmd(["mokutil", "--sb-state"], timeout=5)
    _, mok_list_out, _ = run_cmd(["mokutil", "--list-enrolled"], timeout=5)
    has_ublue_mok = "ublue" in mok_list_out.lower() or "universal blue" in mok_list_out.lower()
    steam_shader = HOME / ".local/share/Steam/steamapps/shadercache"
    thp = "—"
    try:
        thp = Path("/sys/kernel/mm/transparent_hugepage/enabled").read_text(encoding="utf-8").strip()
    except OSError:
        pass

    return {
        "rpm_ostree": ostree_out or ostree_err or "Unavailable",
        "failed_services": failed_out or "No failed units.",
        "secure_boot": mok_out or "unknown",
        "ublue_mok_enrolled": has_ublue_mok,
        "swappiness": read_sysctl("vm.swappiness"),
        "dirty_ratio": read_sysctl("vm.dirty_ratio"),
        "vfs_cache_pressure": read_sysctl("vm.vfs_cache_pressure"),
        "thp": thp,
        "steam_shader_bytes": dir_size(steam_shader),
        "steam_shader_human": format_bytes(dir_size(steam_shader)),
    }


def get_brew_cache_dir() -> Path | None:
    rc, out, _ = run_cmd(["brew", "--cache"], timeout=10)
    if rc == 0 and out:
        p = Path(out).resolve()
        if p.exists():
            return p
    return None


def _parse_brew_free_bytes(output: str) -> int:
    """Parse bytes from `brew cleanup -n --prune=all -s` output."""
    if not output:
        return 0
    m = re.search(r"free approximately\s+([\d.]+)\s*([KMGT]?i?B)", output, re.IGNORECASE)
    if not m:
        return 0
    val = float(m.group(1))
    unit = m.group(2).upper()
    mult = {
        "B": 1,
        "KB": 1000,
        "KIB": 1024,
        "MB": 1000**2,
        "MIB": 1024**2,
        "GB": 1000**3,
        "GIB": 1024**3,
        "TB": 1000**4,
        "TIB": 1024**4,
    }.get(unit, 1)
    return int(val * mult)


def get_brew_reclaimable_bytes() -> int:
    """Return bytes that `brew cleanup --prune=all -s` will actually remove (excludes api/bootsnap metadata)."""
    if not shutil.which("brew"):
        return 0
    rc, out, err = run_cmd(["brew", "cleanup", "-n", "--prune=all", "-s"], timeout=15)
    if rc != 0:
        return 0
    return _parse_brew_free_bytes(f"{out}\n{err}")


def find_browser_cookie_files() -> tuple[list[tuple[str, Path]], list[str]]:
    """Locate website cookie databases across installed browsers (skips bonjohr-profile & extension cookies)."""
    chromium_roots = [
        ("Google Chrome (Flatpak)", HOME / ".var/app/com.google.Chrome/config/google-chrome"),
        ("Google Chrome", HOME / ".config/google-chrome"),
        ("Google Chrome Dev", HOME / ".var/app/com.google.ChromeDev/config/google-chrome-unstable"),
        ("Chromium (Flatpak)", HOME / ".var/app/org.chromium.Chromium/config/chromium"),
        ("Chromium", HOME / ".config/chromium"),
        ("Ungoogled Chromium", HOME / ".var/app/io.github.ungoogled_software.ungoogled_chromium/config/chromium"),
        ("Brave (Flatpak)", HOME / ".var/app/com.brave.Browser/config/BraveSoftware/Brave-Browser"),
        ("Brave", HOME / ".config/BraveSoftware/Brave-Browser"),
        ("Microsoft Edge (Flatpak)", HOME / ".var/app/com.microsoft.Edge/config/microsoft-edge"),
        ("Microsoft Edge", HOME / ".config/microsoft-edge"),
        ("Vivaldi (Flatpak)", HOME / ".var/app/com.vivaldi.Vivaldi/config/vivaldi"),
        ("Vivaldi", HOME / ".config/vivaldi"),
        ("Opera (Flatpak)", HOME / ".var/app/com.opera.Opera/config/opera"),
        ("Opera", HOME / ".config/opera"),
    ]
    firefox_roots = [
        ("Firefox", HOME / ".config/mozilla/firefox"),
        ("Firefox", HOME / ".mozilla/firefox"),
        ("Firefox (Flatpak)", HOME / ".var/app/org.mozilla.firefox/.mozilla/firefox"),
    ]

    found: list[tuple[str, Path]] = []
    browsers_seen: list[str] = []

    for label, root in chromium_roots:
        if not root.is_dir() or root.is_symlink():
            continue
        matched_any = False
        for entry in root.iterdir():
            if not entry.is_dir() or entry.is_symlink():
                continue
            name = entry.name
            if not (name == "Default" or name == "Guest Profile" or name.startswith("Profile ")):
                continue
            for rel in ("Cookies", "Cookies-journal", "Network/Cookies", "Network/Cookies-journal"):
                fp = entry / rel
                if fp.is_file() and not fp.is_symlink():
                    resolved = fp.resolve()
                    if HOME in resolved.parents and "bonjohr-profile" not in resolved.parts:
                        found.append((label, resolved))
                        matched_any = True
        if matched_any and label not in browsers_seen:
            browsers_seen.append(label)

    for label, root in firefox_roots:
        if not root.is_dir() or root.is_symlink():
            continue
        matched_any = False
        for entry in root.iterdir():
            if not entry.is_dir() or entry.is_symlink():
                continue
            for rel in ("cookies.sqlite", "cookies.sqlite-wal", "cookies.sqlite-shm"):
                fp = entry / rel
                if fp.is_file() and not fp.is_symlink():
                    resolved = fp.resolve()
                    if HOME in resolved.parents:
                        found.append((label, resolved))
                        matched_any = True
        if matched_any and label not in browsers_seen:
            browsers_seen.append(label)

    return found, browsers_seen


def detect_running_browsers() -> list[str]:
    rc, out, _ = run_cmd(["ps", "-eo", "comm"], timeout=4)
    if rc != 0 or not out:
        return []
    names = {line.strip().lower() for line in out.splitlines()}
    running: list[str] = []
    checks = [
        ("Firefox", ("firefox", "firefox-bin")),
        ("Brave", ("brave", "brave-browser")),
        ("Edge", ("msedge",)),
        ("Vivaldi", ("vivaldi", "vivaldi-bin")),
        ("Opera", ("opera",)),
        ("Chromium", ("chromium", "chromium-browser")),
    ]
    for label, tokens in checks:
        if any(t in names for t in tokens):
            running.append(label)
    # Check non-bonjohr Chrome processes specifically
    rc2, args_out, _ = run_cmd(["ps", "-eo", "args"], timeout=4)
    if rc2 == 0 and args_out:
        for line in args_out.splitlines():
            low = line.lower()
            if ("/chrome" in low or low.startswith("chrome ")) and "bonjohr-profile" not in low and "--type=" not in low:
                running.append("Chrome")
                break
    return sorted(set(running))


def scan_cleanup() -> list[dict[str, Any]]:
    thumb_dir = HOME / ".cache" / "thumbnails"
    trash_files = HOME / ".local" / "share" / "Trash" / "files"
    trash_info = HOME / ".local" / "share" / "Trash" / "info"
    pip_dir = HOME / ".cache" / "pip"
    font_dir = HOME / ".cache" / "fontconfig"
    shader_dir = HOME / ".local" / "share" / "Steam" / "steamapps" / "shadercache"
    brew_cache = get_brew_cache_dir()

    _, journal_out, _ = run_cmd(["journalctl", "--disk-usage"], timeout=5)
    journal_note = journal_out or "Unknown"

    thumb_b = dir_size(thumb_dir)
    trash_b = dir_size(trash_files) + dir_size(trash_info)
    pip_b = dir_size(pip_dir)
    font_b = dir_size(font_dir)
    brew_b = get_brew_reclaimable_bytes() if brew_cache else 0
    shader_b = dir_size(shader_dir)

    cookie_files, cookie_browsers = find_browser_cookie_files()
    cookie_b = 0
    for _, fp in cookie_files:
        try:
            cookie_b += fp.stat().st_size
        except OSError:
            pass
    browser_note = f"Found: {', '.join(cookie_browsers)}." if cookie_browsers else "No browser cookie files found."

    return [
        {
            "id": "thumbnails",
            "name": "Thumbnail Cache",
            "desc": "Cached image/video preview thumbnails (~/.cache/thumbnails).",
            "size_bytes": thumb_b,
            "size_human": format_bytes(thumb_b),
            "safe": True,
            "needs_admin": False,
            "default": thumb_b > 0,
        },
        {
            "id": "trash",
            "name": "Trash Bin",
            "desc": "Permanently deletes files currently inside your Trash.",
            "size_bytes": trash_b,
            "size_human": format_bytes(trash_b),
            "safe": True,
            "needs_admin": False,
            "default": False,
        },
        {
            "id": "pip_cache",
            "name": "Pip Cache",
            "desc": "Cached Python wheel downloads (~/.cache/pip).",
            "size_bytes": pip_b,
            "size_human": format_bytes(pip_b),
            "safe": True,
            "needs_admin": False,
            "default": pip_b > 0,
        },
        {
            "id": "font_cache",
            "name": "Fontconfig Cache",
            "desc": "Cached font metadata (~/.cache/fontconfig). Rebuilt automatically.",
            "size_bytes": font_b,
            "size_human": format_bytes(font_b),
            "safe": True,
            "needs_admin": False,
            "default": False,
        },
        {
            "id": "brew_cache",
            "name": "Homebrew Cache",
            "desc": "Removes cached Homebrew downloads & old versions (`brew cleanup --prune=all -s`). Keeps api/bootsnap metadata.",
            "size_bytes": brew_b,
            "size_human": format_bytes(brew_b),
            "safe": True,
            "needs_admin": False,
            "default": brew_b > 0,
        },
        {
            "id": "flatpak_unused",
            "name": "Unused Flatpak Runtimes",
            "desc": "Runs `flatpak uninstall --unused -y` to drop orphaned runtimes.",
            "size_bytes": 0,
            "size_human": "Check on run",
            "safe": True,
            "needs_admin": False,
            "default": True,
        },
        {
            "id": "journal",
            "name": "Old Systemd Journal Logs",
            "desc": f"Trims logs older than 7 days / over 200M. Current: {journal_note}",
            "size_bytes": 0,
            "size_human": journal_note.replace("Archived and active journals take up ", "").replace(" in the file system.", ""),
            "safe": True,
            "needs_admin": True,
            "default": False,
        },
        {
            "id": "browser_cookies",
            "name": "Browser Cookies (Optional)",
            "desc": f"Removes website cookies only (will sign you out of sites; leaves extensions untouched). Close browsers first. {browser_note}",
            "size_bytes": cookie_b,
            "size_human": format_bytes(cookie_b),
            "safe": False,
            "needs_admin": False,
            "default": False,
        },
        {
            "id": "steam_shader",
            "name": "Steam Shader Cache (Optional)",
            "desc": "Only clear if running low on space — games may stutter briefly while rebuilding shaders.",
            "size_bytes": shader_b,
            "size_human": format_bytes(shader_b),
            "safe": False,
            "needs_admin": False,
            "default": False,
        },
    ]


def execute_cleanup_job(job_id: str, targets: list[str]) -> None:
    total_freed = 0
    errors = 0

    for tid in targets:
        append_job_log(job_id, f"\n--- {ALLOWED_CLEANUP_TARGETS[tid]} ---")
        try:
            if tid == "thumbnails":
                freed = safe_clear_dir(HOME / ".cache" / "thumbnails")
                total_freed += freed
                append_job_log(job_id, f"Cleared thumbnails: freed {format_bytes(freed)}")
            elif tid == "trash":
                freed = safe_clear_dir(HOME / ".local" / "share" / "Trash" / "files")
                freed += safe_clear_dir(HOME / ".local" / "share" / "Trash" / "info")
                total_freed += freed
                append_job_log(job_id, f"Emptied Trash: freed {format_bytes(freed)}")
            elif tid == "pip_cache":
                freed = safe_clear_dir(HOME / ".cache" / "pip")
                total_freed += freed
                append_job_log(job_id, f"Cleared pip cache: freed {format_bytes(freed)}")
            elif tid == "font_cache":
                freed = safe_clear_dir(HOME / ".cache" / "fontconfig")
                total_freed += freed
                append_job_log(job_id, f"Cleared font cache: freed {format_bytes(freed)}")
            elif tid == "browser_cookies":
                running = detect_running_browsers()
                if running:
                    append_job_log(job_id, f"Note: {', '.join(running)} appears to be running — restart it afterward so cleared cookies take full effect.")
                cookie_files, _ = find_browser_cookie_files()
                if not cookie_files:
                    append_job_log(job_id, "No browser cookie files found.")
                else:
                    freed = 0
                    removed_count = 0
                    for label, fp in cookie_files:
                        try:
                            if fp.exists() and not fp.is_symlink() and HOME in fp.resolve().parents:
                                sz = fp.stat().st_size
                                fp.unlink()
                                freed += sz
                                removed_count += 1
                                append_job_log(job_id, f"Removed {label}: {fp.name} ({format_bytes(sz)})")
                        except OSError as exc:
                            append_job_log(job_id, f"Skipped {fp}: {exc}")
                    total_freed += freed
                    append_job_log(job_id, f"Cleared {removed_count} cookie file(s): freed {format_bytes(freed)}")
            elif tid == "steam_shader":
                freed = safe_clear_dir(HOME / ".local/share/Steam/steamapps/shadercache")
                total_freed += freed
                append_job_log(job_id, f"Cleared Steam shader cache: freed {format_bytes(freed)}")
            elif tid == "brew_cache":
                brew_cache = get_brew_cache_dir()
                before_brew = dir_size(brew_cache) if brew_cache else 0
                rc = run_cmd_streaming(job_id, ["brew", "cleanup", "--prune=all", "-s"], timeout=120)
                after_brew = dir_size(brew_cache) if brew_cache else 0
                freed_brew = max(0, before_brew - after_brew)
                total_freed += freed_brew
                if rc != 0:
                    errors += 1
                else:
                    append_job_log(job_id, f"Cleared Homebrew cache: freed {format_bytes(freed_brew)}")
            elif tid == "flatpak_unused":
                rc = run_cmd_streaming(job_id, ["flatpak", "uninstall", "--unused", "-y", "--noninteractive"], timeout=180)
                if rc != 0:
                    errors += 1
            elif tid == "journal":
                rc = run_cmd_streaming(
                    job_id,
                    ["pkexec", "journalctl", "--vacuum-time=7d", "--vacuum-size=200M"],
                    timeout=120,
                )
                if rc != 0:
                    errors += 1
        except Exception as exc:
            errors += 1
            append_job_log(job_id, f"ERROR: {exc}")

    summary = f"Cleanup finished. Direct cache freed: {format_bytes(total_freed)}."
    if errors:
        summary += f" ({errors} step(s) returned warnings/errors)"
    append_job_log(job_id, f"\n{summary}")
    finish_job(job_id, "error" if errors else "done", {"freed_bytes": total_freed, "freed_human": format_bytes(total_freed)})


_EXCLUDED_APP_KEYWORDS = ("digitalzen", "bonjohr-optimizer", "bonjohr")

_SAFE_DIR_DENYLIST = {
    "config", ".config", "local", ".local", "share", "cache", ".cache", ".var", "home",
    "desktop", "documents", "downloads", "pictures", "videos", "music",
    "templates", "public", "mozilla", ".mozilla", "google", "chromium", "steam",
    "flatpak", "homebrew", "linuxbrew", "autostart", "applications", "systemd",
    "dbus", "fontconfig", "thumbnails", "trash", "pulse", "pipewire", "kde",
    "plasma", "gtk-3.0", "gtk-4.0", "qt5ct", "qt6ct", "digitalzen", "bonjohr-optimizer",
}


def _is_excluded_app(name: str, app_id: str) -> bool:
    low = f"{name} {app_id}".lower()
    return "digitalzen" in low


def _app_match_tokens(name: str, app_id: str) -> tuple[set[str], set[str]]:
    """Return (exact_ids, slug_tokens) for safe leftover discovery."""
    exact_ids: set[str] = set()
    slugs: set[str] = set()
    cid = (app_id or "").strip()
    cname = (name or "").strip()
    if cid:
        exact_ids.add(cid.lower())
        parts = [p for p in cid.split(".") if p]
        if len(parts) >= 2:
            tail = parts[-1].lower()
            if len(tail) >= 3 and tail not in _SAFE_DIR_DENYLIST:
                slugs.add(tail)
        elif len(cid) >= 3 and cid.lower() not in _SAFE_DIR_DENYLIST:
            slugs.add(cid.lower())
    if cname:
        low_name = cname.lower()
        for cand in (
            low_name,
            re.sub(r"[^a-z0-9]+", "-", low_name).strip("-"),
            re.sub(r"[^a-z0-9]+", "", low_name),
        ):
            if len(cand) >= 4 and cand not in _SAFE_DIR_DENYLIST:
                slugs.add(cand)
    return exact_ids, slugs


def _path_is_safe_leftover(p: Path) -> bool:
    try:
        resolved = p.resolve()
    except OSError:
        return False
    if resolved == HOME or HOME not in resolved.parents:
        return False
    low = str(resolved).lower()
    if any(k in low for k in _EXCLUDED_APP_KEYWORDS):
        return False
    if p.name.lower() in _SAFE_DIR_DENYLIST:
        return False
    return True


def scan_app_leftovers(manager: str, app_id: str, app_name: str = "") -> list[dict[str, Any]]:
    if _is_excluded_app(app_name, app_id):
        return []
    exact_ids, slugs = _app_match_tokens(app_name, app_id)
    found: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add_item(kind: str, p: Path, default: bool = True) -> None:
        if not p.exists() and not p.is_symlink():
            return
        if not _path_is_safe_leftover(p):
            return
        key = str(p.resolve())
        if key in seen:
            return
        seen.add(key)
        sz = dir_size(p) if not p.is_symlink() else 0
        found.append(
            {
                "kind": kind,
                "path": str(p),
                "size_bytes": sz,
                "size_human": format_bytes(sz),
                "default": default,
            }
        )

    # 1. Exact Flatpak sandbox data (~/.var/app/<app_id>)
    if manager == "flatpak" and app_id:
        fp_data = HOME / ".var" / "app" / app_id
        if fp_data.exists():
            is_chrome_self = app_id == "com.google.Chrome" and (fp_data / "config" / "bonjohr-profile").exists()
            add_item("data", fp_data, default=not is_chrome_self)
            if is_chrome_self and found:
                found[-1]["warning"] = "Contains Bonjohr Optimizer's app window profile — uncheck unless you want to reset it."

    # 2. Exact / slug matches inside user config, data, and cache dirs
    roots = [
        ("config", HOME / ".config"),
        ("data", HOME / ".local" / "share"),
        ("cache", HOME / ".cache"),
    ]
    for kind, root in roots:
        if not root.is_dir():
            continue
        for entry in root.iterdir():
            ename = entry.name.lower()
            if ename in _SAFE_DIR_DENYLIST or ename in ("applications", "autostart", "icons", "themes"):
                continue
            if ename in exact_ids or ename in slugs:
                add_item(kind, entry, True)

    # 3. Matching autostart and user desktop shortcuts
    for kind, root in (
        ("autostart", HOME / ".config" / "autostart"),
        ("shortcut", HOME / ".local" / "share" / "applications"),
    ):
        if not root.is_dir():
            continue
        for fp in root.glob("*.desktop"):
            stem = fp.stem.lower()
            if stem in exact_ids or any(stem == s or stem.startswith(f"{s}.") for s in slugs):
                add_item(kind, fp, True)

    found.sort(key=lambda x: (-x["size_bytes"], x["kind"], x["path"]))
    return found


_LINUX_ESSENTIALS: list[dict[str, str]] = [
    {"id": "com.ticktick.TickTick", "name": "TickTick", "category": "Productivity", "manager": "flatpak", "desc": "To-do list, calendar & habit tracker"},
    {"id": "io.github.brunofin.Cohesion", "name": "Notion (Cohesion)", "category": "Productivity", "manager": "flatpak", "desc": "Desktop wrapper for Notion (Flathub)"},
    {"id": "org.videolan.VLC", "name": "VLC Media Player", "category": "Media", "manager": "flatpak", "desc": "Plays virtually any video or audio file"},
    {"id": "com.discordapp.Discord", "name": "Discord", "category": "Chat", "manager": "flatpak", "desc": "Voice, video & community chat"},
    {"id": "com.valvesoftware.Steam", "name": "Steam", "category": "Gaming", "manager": "flatpak", "desc": "PC gaming store & Proton library"},
    {"id": "com.obsproject.Studio", "name": "OBS Studio", "category": "Media", "manager": "flatpak", "desc": "Screen recording & live streaming"},
    {"id": "com.visualstudio.code", "name": "VS Code", "category": "Dev", "manager": "flatpak", "desc": "Lightweight code editor"},
    {"id": "git", "name": "Git", "category": "Dev", "manager": "brew", "desc": "Distributed version control system"},
    {"id": "com.google.Chrome", "name": "Google Chrome", "category": "Browser", "manager": "flatpak", "desc": "Fast web browser"},
    {"id": "com.spotify.Client", "name": "Spotify", "category": "Media", "manager": "flatpak", "desc": "Music & podcast streaming"},
    {"id": "org.telegram.desktop", "name": "Telegram", "category": "Chat", "manager": "flatpak", "desc": "Fast cloud messaging app"},
    {"id": "sevenzip", "name": "7-Zip", "category": "Tools", "manager": "brew", "desc": "Fast open-source archive manager"},
]
_LINUX_ESSENTIALS_BY_ID = {x["id"]: x for x in _LINUX_ESSENTIALS}


def get_essential_apps() -> list[dict[str, Any]]:
    fp_installed: set[str] = set()
    rc, out, _ = run_cmd(["flatpak", "list", "--app", "--columns=application"], timeout=8)
    if rc == 0 and out:
        for line in out.splitlines():
            app_id = line.strip()
            if app_id:
                fp_installed.add(app_id.lower())
    brew_installed: set[str] = set()
    rc2, out2, _ = run_cmd(["brew", "list", "--formula", "-1"], timeout=8)
    if rc2 == 0 and out2:
        for line in out2.splitlines():
            pkg = line.strip()
            if pkg:
                brew_installed.add(pkg.lower())
    items: list[dict[str, Any]] = []
    for entry in _LINUX_ESSENTIALS:
        eid = entry["id"].lower()
        if entry["manager"] == "flatpak":
            installed = eid in fp_installed
        elif eid == "sevenzip":
            installed = eid in brew_installed or bool(shutil.which("7z")) or bool(shutil.which("7zz"))
        else:
            installed = eid in brew_installed or bool(shutil.which(entry["id"]))
        items.append({**entry, "installed": installed})
    return items


def execute_essentials_install_job(job_id: str, ids: list[str]) -> None:
    errors = 0
    for app_id in ids:
        entry = _LINUX_ESSENTIALS_BY_ID.get(app_id)
        if not entry:
            continue
        append_job_log(job_id, f"\n--- Installing {entry['name']} ({entry['id']}) ---")
        if entry["manager"] == "flatpak":
            cmd = ["flatpak", "install", "-y", "flathub", entry["id"]]
        else:
            cmd = ["brew", "install", entry["id"]]
        rc = run_cmd_streaming(job_id, cmd, timeout=600)
        if rc != 0:
            errors += 1
            append_job_log(job_id, f"Failed to install {entry['name']} (exit {rc}).")
        else:
            append_job_log(job_id, f"Installed {entry['name']} ✓")
    with _cache_lock:
        _static_cache.pop("installed_apps", None)
    finish_job(job_id, "done" if errors == 0 else "error", {"errors": errors, "count": len(ids)})


def list_installed_apps() -> dict[str, Any]:
    flatpaks = []
    rc, out, _ = run_cmd(
        ["flatpak", "list", "--app", "--columns=name,application,version,origin,installation"],
        timeout=15,
    )
    if rc == 0 and out:
        for line in out.splitlines():
            cols = line.split("\t")
            if len(cols) >= 2:
                name = cols[0].strip()
                aid = cols[1].strip()
                if _is_excluded_app(name, aid):
                    continue
                flatpaks.append(
                    {
                        "manager": "flatpak",
                        "name": name,
                        "id": aid,
                        "version": cols[2].strip() if len(cols) > 2 else "",
                        "origin": cols[3].strip() if len(cols) > 3 else "",
                        "scope": cols[4].strip() if len(cols) > 4 else "system",
                    }
                )
    flatpaks.sort(key=lambda x: x["name"].lower())

    brews = []
    rc2, out2, _ = run_cmd(["brew", "list", "--formula", "--versions"], timeout=15)
    if rc2 == 0 and out2:
        for line in out2.splitlines():
            parts = line.split()
            if parts and not _is_excluded_app(parts[0], parts[0]):
                brews.append(
                    {
                        "manager": "brew",
                        "name": parts[0],
                        "id": parts[0],
                        "version": parts[1] if len(parts) > 1 else "",
                        "origin": "homebrew",
                        "scope": "user",
                    }
                )
    brews.sort(key=lambda x: x["name"].lower())

    return {"flatpak": flatpaks, "brew": brews}


def execute_app_remove_job(
    job_id: str,
    manager: str,
    app_id: str,
    app_name: str,
    scope: str,
    deep: bool = False,
    leftover_paths: list[str] | None = None,
) -> None:
    if manager == "flatpak":
        args = ["flatpak", "uninstall", "-y", "--noninteractive"]
        if deep:
            args.append("--delete-data")
        if scope == "user":
            args.append("--user")
        args.append(app_id)
    else:
        args = ["brew", "uninstall", app_id]

    rc = run_cmd_streaming(job_id, args, timeout=180)
    freed_total = 0
    removed_leftovers = 0

    if deep and leftover_paths:
        append_job_log(job_id, "\n--- Deep Leftover Cleanup (Revo Mode) ---")
        allowed = {item["path"]: item for item in scan_app_leftovers(manager, app_id, app_name)}
        for raw_p in leftover_paths:
            match = allowed.get(raw_p)
            if not match:
                continue
            p = Path(match["path"])
            if not p.exists() and not p.is_symlink():
                continue
            if not _path_is_safe_leftover(p):
                append_job_log(job_id, f"Skipped unsafe path: {p}")
                continue
            try:
                sz = match["size_bytes"]
                if p.is_symlink() or p.is_file():
                    p.unlink(missing_ok=True)
                elif p.is_dir():
                    shutil.rmtree(p, ignore_errors=False)
                freed_total += sz
                removed_leftovers += 1
                append_job_log(job_id, f"Removed [{match['kind']}] {p} ({format_bytes(sz)})")
            except OSError as exc:
                append_job_log(job_id, f"Could not remove {p}: {exc}")

    if rc == 0:
        extra = f" Deep-cleaned {removed_leftovers} leftover item(s) ({format_bytes(freed_total)})." if deep else ""
        append_job_log(job_id, f"\nRemoved {app_id} successfully.{extra}")
        finish_job(job_id, "done", {"removed": app_id, "leftovers_removed": removed_leftovers, "freed_human": format_bytes(freed_total)})
    else:
        append_job_log(job_id, f"\nRemoval failed (exit code {rc}).")
        finish_job(job_id, "error", {"exit_code": rc})


def check_updates() -> dict[str, Any]:
    fp_updates = []
    rc, out, err = run_cmd(
        ["flatpak", "remote-ls", "--updates", "--columns=name,application,version,branch,origin"],
        timeout=30,
    )
    if rc == 0 and out:
        for line in out.splitlines():
            cols = line.split("\t")
            if len(cols) >= 2:
                fp_updates.append(
                    {
                        "manager": "flatpak",
                        "name": cols[0].strip(),
                        "id": cols[1].strip(),
                        "current": "Installed",
                        "version": cols[2].strip() if len(cols) > 2 else "",
                        "branch": cols[3].strip() if len(cols) > 3 else "",
                        "origin": cols[4].strip() if len(cols) > 4 else "",
                        "source": cols[4].strip() if len(cols) > 4 and cols[4].strip() else "flatpak",
                    }
                )

    brew_updates = []
    rc2, out2, err2 = run_cmd(["brew", "outdated", "--json=v2"], timeout=30)
    if rc2 == 0 and out2:
        try:
            data = json.loads(out2)
            for item in data.get("formulae", []):
                brew_updates.append(
                    {
                        "manager": "brew",
                        "name": item.get("name", ""),
                        "id": item.get("name", ""),
                        "current": ", ".join(item.get("installed_versions", [])),
                        "version": item.get("current_version", ""),
                        "latest": item.get("current_version", ""),
                        "source": "homebrew",
                    }
                )
        except json.JSONDecodeError:
            pass

    rc3, ostree_out, ostree_err = run_cmd(["rpm-ostree", "upgrade", "--check"], timeout=45)
    os_check = (ostree_out or ostree_err or "Could not check OS updates.").strip()
    os_low = os_check.lower()
    if rc3 == 77 or "no updates available" in os_low or "no upgrade" in os_low:
        os_has_update = False
        os_checked = True
    elif rc3 == 0 and "available" in os_low:
        os_has_update = True
        os_checked = True
    else:
        os_has_update = False
        os_checked = False

    return {
        "flatpak": fp_updates,
        "flatpak_error": err if rc != 0 else "",
        "brew": brew_updates,
        "brew_error": err2 if rc2 != 0 else "",
        "system_check": os_check,
        "system_has_update": os_has_update,
        "system_update_checked": os_checked,
    }


def execute_single_update_job(job_id: str, manager: str, app_id: str, app_name: str = "") -> None:
    if manager == "system":
        execute_update_job(job_id, "system")
        return
    if manager == "flatpak":
        rc = run_cmd_streaming(job_id, ["flatpak", "update", "-y", "--noninteractive", app_id], timeout=600)
    elif manager == "brew":
        rc = run_cmd_streaming(job_id, ["brew", "upgrade", app_id], timeout=600)
    else:
        append_job_log(job_id, f"Unknown package manager: {manager}")
        finish_job(job_id, "error")
        return
    if rc == 0:
        append_job_log(job_id, f"\nUpdated {app_name or app_id} successfully.")
    else:
        append_job_log(job_id, f"\nUpdate failed (exit code {rc}).")
    finish_job(job_id, "done" if rc == 0 else "error", {"updated": app_id, "exit_code": rc})


def execute_update_job(job_id: str, target: str) -> None:
    if target == "flatpak":
        rc = run_cmd_streaming(job_id, ["flatpak", "update", "-y", "--noninteractive"], timeout=600)
    elif target == "brew":
        rc = run_cmd_streaming(job_id, ["brew", "update"], timeout=300)
        if rc == 0:
            rc = run_cmd_streaming(job_id, ["brew", "upgrade"], timeout=600)
    elif target == "system":
        rc = run_cmd_streaming(job_id, ["rpm-ostree", "upgrade"], timeout=1200)
        if rc != 0:
            with _jobs_lock:
                logs = "\n".join(_jobs.get(job_id, {}).get("logs", [])).lower()
            if "not authorized" in logs or "permission denied" in logs or "polkit" in logs:
                append_job_log(job_id, "Retrying with administrator prompt (pkexec)...")
                rc = run_cmd_streaming(job_id, ["pkexec", "rpm-ostree", "upgrade"], timeout=1200)
    else:
        append_job_log(job_id, "Unknown update target.")
        finish_job(job_id, "error")
        return

    if rc == 0:
        append_job_log(job_id, f"\n{target.capitalize()} updates finished successfully.")
        finish_job(job_id, "done")
    else:
        append_job_log(job_id, f"\nUpdate failed (exit code {rc}).")
        finish_job(job_id, "error", {"exit_code": rc})


def execute_boost_job(job_id: str, action: str) -> None:
    if action == "drop_caches":
        before = read_meminfo()
        append_job_log(
            job_id,
            f"Before: Used {format_bytes(before['used'])}, Cached/Buffers {format_bytes(before['cached'] + before['buffers'])}, Available {format_bytes(before['available'])}",
        )
        rc = run_cmd_streaming(job_id, ["pkexec", "sh", "-c", "sync && echo 3 > /proc/sys/vm/drop_caches"], timeout=60)
        time.sleep(0.4)
        after = read_meminfo()
        append_job_log(
            job_id,
            f"After:  Used {format_bytes(after['used'])}, Cached/Buffers {format_bytes(after['cached'] + after['buffers'])}, Available {format_bytes(after['available'])}",
        )
        reclaimed = max(0, (before["cached"] + before["buffers"]) - (after["cached"] + after["buffers"]))
        if rc == 0:
            append_job_log(job_id, f"\nCache trimmed: {format_bytes(reclaimed)} of disk cache dropped.")
            finish_job(
                job_id,
                "done",
                {
                    "reclaimed_human": format_bytes(reclaimed),
                    "reclaimed_bytes": reclaimed,
                    "before_ram_pct": before["used_pct"],
                    "after_ram_pct": after["used_pct"],
                },
            )
        else:
            finish_job(job_id, "error", {"exit_code": rc})
    elif action == "flush_dns":
        _flush_dns_cache(job_id, timeout=20)
        finish_job(job_id, "done")
    elif action == "fstrim":
        rc = run_cmd_streaming(job_id, ["pkexec", "fstrim", "-av"], timeout=180)
        finish_job(job_id, "done" if rc == 0 else "error")


_WINDOW_CLASS = "bonjohr-optimizer"
_drag_lock = threading.Lock()
_drag_state: dict[str, Any] | None = None

DISCORD_CFG_PATH = HOME / ".config" / "bonjohr-optimizer" / "discord.json"
DEFAULT_DISCORD_CLIENT_ID = "1587759118675087392"
DEFAULT_DISCORD_ICON_URL = "https://cdn.discordapp.com/app-icons/1587759118675087392/a8faad70946efaff1fa6b581becee2d0.png?size=512"


class DiscordRPC:
    """Zero-dependency Discord Rich Presence over local Unix IPC socket."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sock: socket.socket | None = None
        self._connected_client_id: str = ""
        self._session_start: int = int(time.time())
        self._current_view: str = "Overview"
        self._last_state_text: str = ""
        self._last_stats_push: float = 0.0
        self._status: str = "Disabled"
        self._config: dict[str, Any] = self._load_config()

    def _load_config(self) -> dict[str, Any]:
        defaults = {
            "enabled": False,
            "client_id": DEFAULT_DISCORD_CLIENT_ID,
            "show_stats": True,
            "large_image": DEFAULT_DISCORD_ICON_URL,
        }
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
            DISCORD_CFG_PATH.parent.mkdir(parents=True, exist_ok=True)
            DISCORD_CFG_PATH.write_text(json.dumps(self._config, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _find_socket_paths(self) -> list[str]:
        candidates: list[str] = []
        base_dirs = [
            os.environ.get("XDG_RUNTIME_DIR", ""),
            f"/run/user/{os.getuid()}",
            os.environ.get("TMPDIR", ""),
            "/tmp",
        ]
        seen_dirs: set[str] = set()
        for d in base_dirs:
            if not d or d in seen_dirs:
                continue
            seen_dirs.add(d)
            for sub in (
                "",
                "app/com.discordapp.Discord",
                ".flatpak/com.discordapp.Discord/xdg-run",
                "snap.discord",
            ):
                folder = os.path.join(d, sub) if sub else d
                for i in range(10):
                    p = os.path.join(folder, f"discord-ipc-{i}")
                    if os.path.exists(p):
                        candidates.append(p)
        return candidates

    @staticmethod
    def _pack(op: int, payload: dict[str, Any]) -> bytes:
        data = json.dumps(payload).encode("utf-8")
        return struct.pack("<II", op, len(data)) + data

    @staticmethod
    def _recv_frame(sock: socket.socket) -> tuple[int, dict[str, Any]] | None:
        header = b""
        while len(header) < 8:
            chunk = sock.recv(8 - len(header))
            if not chunk:
                return None
            header += chunk
        op, length = struct.unpack("<II", header)
        body = b""
        while len(body) < length:
            chunk = sock.recv(length - len(body))
            if not chunk:
                return None
            body += chunk
        try:
            return op, json.loads(body.decode("utf-8"))
        except Exception:
            return op, {}

    def _disconnect_locked(self, clear_activity: bool = False) -> None:
        sock = self._sock
        self._sock = None
        self._connected_client_id = ""
        if sock:
            if clear_activity:
                try:
                    sock.sendall(
                        self._pack(
                            1,
                            {
                                "cmd": "SET_ACTIVITY",
                                "args": {"pid": os.getpid(), "activity": None},
                                "nonce": uuid.uuid4().hex,
                            },
                        )
                    )
                except Exception:
                    pass
            try:
                sock.close()
            except Exception:
                pass

    def _ensure_connected_locked(self) -> bool:
        cid = self._config.get("client_id", "").strip()
        if not self._config.get("enabled"):
            self._disconnect_locked(clear_activity=True)
            self._status = "Disabled"
            return False
        if not cid or not cid.isdigit():
            self._disconnect_locked(clear_activity=True)
            self._status = "Client ID required"
            return False
        if self._sock and self._connected_client_id == cid:
            return True

        self._disconnect_locked(clear_activity=True)
        paths = self._find_socket_paths()
        if not paths:
            self._status = "Discord not running"
            return False

        for path in paths:
            sock = None
            try:
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sock.settimeout(2.0)
                sock.connect(path)
                sock.sendall(self._pack(0, {"v": 1, "client_id": cid}))
                resp = self._recv_frame(sock)
                if resp and resp[0] == 1 and resp[1].get("evt") == "READY":
                    self._sock = sock
                    self._connected_client_id = cid
                    self._session_start = int(time.time())
                    self._status = "Connected"
                    return True
                sock.close()
            except Exception:
                if sock:
                    try:
                        sock.close()
                    except Exception:
                        pass
        self._status = "Connection failed"
        return False

    def _push_activity_locked(self, force: bool = False) -> None:
        if not self._ensure_connected_locked():
            return
        assert self._sock is not None
        now = time.time()
        if not force and now - self._last_stats_push < 12.0:
            return
        activity: dict[str, Any] = {
            "details": self._current_view or "Overview",
            "timestamps": {"start": self._session_start},
        }
        if self._config.get("show_stats") and self._last_state_text:
            activity["state"] = self._last_state_text
        img_key = self._config.get("large_image", "").strip()
        if img_key:
            activity["assets"] = {
                "large_image": img_key,
                "large_text": "Bonjohr Optimizer",
            }
        payload = {
            "cmd": "SET_ACTIVITY",
            "args": {"pid": os.getpid(), "activity": activity},
            "nonce": uuid.uuid4().hex,
        }
        try:
            self._sock.sendall(self._pack(1, payload))
            self._recv_frame(self._sock)
            self._last_stats_push = now
            self._status = "Connected"
        except Exception:
            self._disconnect_locked(clear_activity=False)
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
                self._push_activity_locked(force=True)
            else:
                self._disconnect_locked(clear_activity=True)
                self._status = "Disabled"
            return self.status()

    def set_view(self, view_label: str) -> dict[str, Any]:
        with self._lock:
            self._current_view = (view_label or "Overview")[:48]
            if self._config.get("enabled"):
                self._push_activity_locked(force=True)
            return self.status()

    def update_stats(self, cpu_pct: float, ram_pct: float) -> None:
        with self._lock:
            if not self._config.get("enabled"):
                return
            if self._config.get("show_stats"):
                self._last_state_text = f"CPU {cpu_pct:.0f}% · RAM {ram_pct:.0f}%"
                self._push_activity_locked(force=False)
            elif not self._sock:
                self._push_activity_locked(force=True)

    def status(self) -> dict[str, Any]:
        return {
            **self._config,
            "status": self._status,
            "discord_found": bool(self._find_socket_paths()),
        }

    def close(self) -> None:
        with self._lock:
            self._disconnect_locked(clear_activity=True)


_discord_rpc = DiscordRPC()


def _is_excluded_startup_entry(path: Path, raw_text: str) -> bool:
    combined = f"{path.name}\n{raw_text}".lower()
    return "digitalzen" in combined


def _parse_desktop_entry(path: Path) -> dict[str, str]:
    data: dict[str, str] = {}
    in_entry = False
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return data
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            in_entry = line == "[Desktop Entry]"
            continue
        if in_entry and "=" in line:
            k, v = line.split("=", 1)
            k = k.strip()
            if k not in data:
                data[k] = v.strip()
    return data


def _update_desktop_enabled(path: Path, enabled: bool) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    out: list[str] = []
    in_entry = False
    saw_entry = False
    wrote_hidden = False
    wrote_gnome = False
    hidden_val = "false" if enabled else "true"
    gnome_val = "true" if enabled else "false"

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if in_entry:
                if not wrote_hidden:
                    out.append(f"Hidden={hidden_val}")
                    wrote_hidden = True
                if not wrote_gnome:
                    out.append(f"X-GNOME-Autostart-enabled={gnome_val}")
                    wrote_gnome = True
            in_entry = stripped == "[Desktop Entry]"
            if in_entry:
                saw_entry = True
            out.append(line)
            continue
        if in_entry and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key == "Hidden":
                out.append(f"Hidden={hidden_val}")
                wrote_hidden = True
                continue
            if key == "X-GNOME-Autostart-enabled":
                out.append(f"X-GNOME-Autostart-enabled={gnome_val}")
                wrote_gnome = True
                continue
        out.append(line)

    if not saw_entry:
        out = ["[Desktop Entry]", "Type=Application"] + out
        in_entry = True
    if in_entry:
        if not wrote_hidden:
            out.append(f"Hidden={hidden_val}")
        if not wrote_gnome:
            out.append(f"X-GNOME-Autostart-enabled={gnome_val}")

    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def _safe_autostart_path(filename: str) -> Path | None:
    if not isinstance(filename, str) or not filename.endswith(".desktop"):
        return None
    if "/" in filename or "\\" in filename or filename.startswith("."):
        return None
    p = (AUTOSTART_DIR / filename).resolve()
    if p.parent != AUTOSTART_DIR.resolve():
        return None
    return p


def is_self_autostart_enabled() -> bool:
    if not AUTOSTART_SELF_FILE.is_file():
        return False
    entry = _parse_desktop_entry(AUTOSTART_SELF_FILE)
    if entry.get("Hidden", "false").lower() == "true":
        return False
    if entry.get("X-GNOME-Autostart-enabled", "true").lower() == "false":
        return False
    return True


def set_self_autostart(enabled: bool) -> bool:
    AUTOSTART_DIR.mkdir(parents=True, exist_ok=True)
    if enabled:
        exec_path = str((BASE_DIR / "launch.sh").resolve())
        icon_path = str((BASE_DIR / "icon-kde.png").resolve())
        content = "\n".join(
            [
                "[Desktop Entry]",
                "Type=Application",
                "Name=Bonjohr Optimizer",
                "Comment=Bazzite-native performance, cleanup, update, and system tweak dashboard",
                f"Exec={exec_path}",
                f"Icon={icon_path}",
                "Terminal=false",
                "Categories=System;Utility;",
                "StartupNotify=false",
                "Hidden=false",
                "X-GNOME-Autostart-enabled=true",
                "",
            ]
        )
        AUTOSTART_SELF_FILE.write_text(content, encoding="utf-8")
        return True
    if AUTOSTART_SELF_FILE.exists():
        AUTOSTART_SELF_FILE.unlink(missing_ok=True)
    return False


_HIGH_IMPACT_HINTS = (
    "steam", "epic", "discord", "chrome", "brave", "firefox", "opera",
    "spotify", "slack", "zoom", "obs", "vscode", "code", "lutris", "heroic",
)
_MED_IMPACT_HINTS = ("update", "helper", "tray", "sync", "cloud", "agent", "daemon", "launcher")


def _startup_impact(name: str, cmd: str) -> str:
    low = f"{name} {cmd}".lower()
    if any(h in low for h in _HIGH_IMPACT_HINTS):
        return "High"
    if any(h in low for h in _MED_IMPACT_HINTS):
        return "Medium"
    return "Low"


def list_startup_apps() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not AUTOSTART_DIR.is_dir():
        return items
    for fp in sorted(AUTOSTART_DIR.glob("*.desktop")):
        if not fp.is_file() or fp.is_symlink():
            continue
        try:
            raw = fp.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if _is_excluded_startup_entry(fp, raw):
            continue
        entry = _parse_desktop_entry(fp)
        hidden = entry.get("Hidden", "false").lower() == "true"
        gnome_enabled = entry.get("X-GNOME-Autostart-enabled", "true").lower() != "false"
        enabled = (not hidden) and gnome_enabled
        items.append(
            {
                "file": fp.name,
                "name": entry.get("Name") or fp.stem,
                "comment": entry.get("Comment", ""),
                "exec": entry.get("Exec", ""),
                "enabled": enabled,
                "is_self": fp.name == AUTOSTART_SELF_FILE.name,
                "impact": _startup_impact(entry.get("Name") or fp.stem, entry.get("Exec", "")),
            }
        )
    items.sort(key=lambda x: (0 if x["is_self"] else 1, x["name"].lower()))
    return items


def list_available_launchers() -> list[dict[str, Any]]:
    search_dirs = [
        HOME / ".local/share/applications",
        HOME / ".local/share/flatpak/exports/share/applications",
        Path("/var/lib/flatpak/exports/share/applications"),
        Path("/usr/share/applications"),
    ]
    existing_files = {p.name for p in AUTOSTART_DIR.glob("*.desktop")} if AUTOSTART_DIR.is_dir() else set()
    seen_ids: set[str] = set()
    apps: list[dict[str, Any]] = []

    for d in search_dirs:
        if not d.is_dir():
            continue
        for fp in sorted(d.glob("*.desktop")):
            if fp.name in seen_ids or fp.name in existing_files or not fp.is_file():
                continue
            try:
                raw = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if _is_excluded_startup_entry(fp, raw):
                continue
            entry = _parse_desktop_entry(fp)
            if entry.get("Type") != "Application":
                continue
            if entry.get("NoDisplay", "false").lower() == "true":
                continue
            if entry.get("Hidden", "false").lower() == "true":
                continue
            name = entry.get("Name", "").strip()
            exec_cmd = entry.get("Exec", "").strip()
            if not name or not exec_cmd:
                continue
            seen_ids.add(fp.name)
            apps.append(
                {
                    "file": fp.name,
                    "name": name,
                    "comment": entry.get("Comment", ""),
                    "exec": exec_cmd,
                    "source_path": str(fp),
                }
            )
    apps.sort(key=lambda x: x["name"].lower())
    return apps


def _parse_version_tuple(ver: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", ver or "")
    if not nums:
        return (0,)
    parts = [int(n) for n in nums[:4]]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def _detect_git_github_repo() -> str:
    rc, out, _ = run_cmd(["git", "-C", str(BASE_DIR), "remote", "get-url", "origin"], timeout=4)
    if rc != 0 or not out:
        return ""
    m = re.search(r"github\.com[:/]([A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+?)(?:\.git)?/?$", out.strip())
    return m.group(1) if m else ""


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


class AppSettings:
    """Persistent Bonjohr Optimizer settings (Auto RAM Trim & Program Updates)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._config: dict[str, Any] = self._load()
        self._last_auto_trim_ts: float = 0.0
        self._last_auto_trim_job_id: str = ""
        self._auto_trim_running: bool = False

    def _load(self) -> dict[str, Any]:
        defaults: dict[str, Any] = {
            "auto_ram_trim": False,
            "auto_ram_threshold": 85,
            "auto_ram_cooldown_sec": 300,
            "auto_clean_enabled": False,
            "auto_clean_interval_hours": 168,
            "last_auto_clean_ts": 0.0,
            "close_to_tray": False,
            "auto_game_mode": False,
            "auto_game_skip_apps": [],
            "auto_game_extra_apps": [],
            "auto_game_pause_wallpaper": False,
            "update_url": "",
            "ui_settings": {},
            "ignored_updates": [],
            "global_mic_disabled": False,
        }
        try:
            if APP_CFG_PATH.exists():
                raw = json.loads(APP_CFG_PATH.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    defaults["auto_ram_trim"] = bool(raw.get("auto_ram_trim", False))
                    thr = int(raw.get("auto_ram_threshold", 85))
                    defaults["auto_ram_threshold"] = max(50, min(95, thr))
                    cd = int(raw.get("auto_ram_cooldown_sec", 300))
                    defaults["auto_ram_cooldown_sec"] = max(60, min(3600, cd))
                    defaults["auto_clean_enabled"] = bool(raw.get("auto_clean_enabled", False))
                    defaults["auto_clean_interval_hours"] = max(24, min(720, int(raw.get("auto_clean_interval_hours", 168))))
                    defaults["last_auto_clean_ts"] = float(raw.get("last_auto_clean_ts", 0.0))
                    defaults["close_to_tray"] = bool(raw.get("close_to_tray", False))
                    defaults["auto_game_mode"] = bool(raw.get("auto_game_mode", False))
                    if isinstance(raw.get("auto_game_skip_apps"), list):
                        defaults["auto_game_skip_apps"] = [str(x).strip().lower() for x in raw["auto_game_skip_apps"] if str(x).strip()][:100]
                    if isinstance(raw.get("auto_game_extra_apps"), list):
                        defaults["auto_game_extra_apps"] = [str(x).strip().lower() for x in raw["auto_game_extra_apps"] if str(x).strip()][:100]
                    defaults["auto_game_pause_wallpaper"] = bool(raw.get("auto_game_pause_wallpaper", False))
                    url = str(raw.get("update_url", "")).strip()
                    defaults["update_url"] = url[:300]
                    if isinstance(raw.get("ui_settings"), dict):
                        defaults["ui_settings"] = raw["ui_settings"]
                    if isinstance(raw.get("ignored_updates"), list):
                        defaults["ignored_updates"] = [str(x) for x in raw["ignored_updates"][:500]]
                    defaults["global_mic_disabled"] = bool(raw.get("global_mic_disabled", False))
        except Exception:
            pass
        return defaults

    def is_global_mic_disabled(self) -> bool:
        with self._lock:
            return bool(self._config.get("global_mic_disabled", False))

    def set_global_mic_disabled(self, disabled: bool) -> None:
        with self._lock:
            self._config["global_mic_disabled"] = bool(disabled)
            self._save()

    def _save(self) -> None:
        try:
            APP_CFG_PATH.parent.mkdir(parents=True, exist_ok=True)
            APP_CFG_PATH.write_text(json.dumps(self._config, indent=2), encoding="utf-8")
        except Exception:
            pass

    def get(self) -> dict[str, Any]:
        with self._lock:
            return {
                **self._config,
                "platform": "linux",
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
                    thr = int(body["auto_ram_threshold"])
                    self._config["auto_ram_threshold"] = max(50, min(95, thr))
                except (TypeError, ValueError):
                    pass
            if "auto_ram_cooldown_sec" in body:
                try:
                    cd = int(body["auto_ram_cooldown_sec"])
                    self._config["auto_ram_cooldown_sec"] = max(60, min(3600, cd))
                except (TypeError, ValueError):
                    pass
            if "update_url" in body:
                self._config["update_url"] = _normalize_update_url(body["update_url"])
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
        job_id = create_job("Scheduled Auto-Clean", "clean thumbnails, pip_cache, font_cache")
        threading.Thread(target=execute_cleanup_job, args=(job_id, ["thumbnails", "pip_cache", "font_cache"]), daemon=True).start()

    def maybe_trigger_auto_ram_trim(self, used_pct: float) -> str:
        with self._lock:
            if not self._config["auto_ram_trim"]:
                return self._last_auto_trim_job_id
            if used_pct < float(self._config["auto_ram_threshold"]):
                return self._last_auto_trim_job_id
            now = time.time()
            if self._auto_trim_running or (now - self._last_auto_trim_ts < float(self._config["auto_ram_cooldown_sec"])):
                return self._last_auto_trim_job_id

            threshold = int(self._config["auto_ram_threshold"])
            job_id = create_job(
                f"Auto RAM Trim ({used_pct:.0f}% ≥ {threshold}%)",
                "pkexec sh -c 'sync && echo 3 > /proc/sys/vm/drop_caches'",
            )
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
                    raw = resp.read(64 * 1024).decode("utf-8", errors="replace")
                data = json.loads(raw)
            except Exception as http_exc:
                # Private GitHub repos return 404/401 to unauthenticated urllib requests; fall back to gh CLI
                if gh_match:
                    rc, out, _ = run_cmd(["gh", "api", f"repos/{gh_match.group(1)}/releases/latest"], timeout=10)
                    if rc == 0 and out:
                        data = json.loads(out)
                    else:
                        raise http_exc
                else:
                    raise http_exc
            latest = str(data.get("version") or data.get("tag_name") or "").strip()
            if not latest:
                base["message"] = "Update manifest did not contain a version field."
                return base
            latest_label = latest.lstrip("vV")
            avail = _parse_version_tuple(latest) > _parse_version_tuple(APP_VERSION)
            base["latest_version"] = latest.lstrip("vV")
            base["latest_label"] = latest_label
            base["update_available"] = avail
            base["notes"] = str(data.get("notes") or data.get("body") or "").strip()[:1000]
            base["download_url"] = str(data.get("url") or data.get("html_url") or "").strip()
            base["message"] = (
                f"Update available: {latest_label} — installed: {APP_VERSION_LABEL}"
                if avail
                else f"You are on the latest version — {APP_VERSION_LABEL}."
            )
            return base
        except Exception as exc:
            base["message"] = f"Could not check update URL: {exc}"
            return base


_app_settings = AppSettings()

_tray_lock = threading.Lock()
_tray_proc: subprocess.Popen | None = None
_server_port_ref: list[int] = [0]


def _start_tray_helper() -> bool:
    global _tray_proc
    with _tray_lock:
        if _tray_proc and _tray_proc.poll() is None:
            return True
        sys_py = "/usr/bin/python3"
        helper = str((BASE_DIR / "tray_helper.py").resolve())
        icon = str((BASE_DIR / "icon-kde.png").resolve())
        launcher = str((BASE_DIR / "launch.sh").resolve())
        port = _server_port_ref[0]
        if not port or not Path(sys_py).exists() or not Path(helper).exists():
            return False
        try:
            _tray_proc = subprocess.Popen(
                [sys_py, helper, "--port", str(port), "--token", AUTH_TOKEN, "--icon", icon, "--launcher", launcher],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True
        except Exception:
            return False


def _stop_tray_helper() -> None:
    global _tray_proc
    with _tray_lock:
        proc = _tray_proc
        _tray_proc = None
    if proc and proc.poll() is None:
        try:
            proc.terminate()
        except Exception:
            pass


def _close_app_windows() -> None:
    env = os.environ.copy()
    env.setdefault("DISPLAY", ":0")
    rc, out, _ = run_cmd(["wmctrl", "-lx"], timeout=4, env=env)
    if rc == 0 and out:
        for line in out.splitlines():
            if _WINDOW_CLASS in line.lower():
                parts = line.split()
                if parts:
                    run_cmd(["wmctrl", "-i", "-c", parts[0]], timeout=4, env=env)


def _ping_ms(host: str) -> float | None:
    rc, out, _ = run_cmd(["ping", "-c", "1", "-W", "1", host], timeout=3)
    if rc == 0 and out:
        m = re.search(r"time=([0-9.]+)\s*ms", out)
        if m:
            return round(float(m.group(1)), 1)
    return None


def _split_nmcli_terse(line: str) -> list[str]:
    fields: list[str] = []
    buf: list[str] = []
    escaped = False
    for ch in line:
        if escaped:
            buf.append(ch)
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == ":":
            fields.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    fields.append("".join(buf))
    return fields


def _get_active_nm_connection_info() -> tuple[str, str]:
    """Return (uuid, name) of the primary active NetworkManager connection."""
    if not shutil.which("nmcli"):
        return "", ""
    rc, out, _ = run_cmd(["nmcli", "-t", "-f", "UUID,NAME,TYPE", "con", "show", "--active"], timeout=5)
    if rc != 0 or not out:
        return "", ""
    preferred: tuple[str, str] | None = None
    fallback: tuple[str, str] | None = None
    for line in out.splitlines():
        parts = _split_nmcli_terse(line)
        if len(parts) < 3:
            continue
        uuid, name, ctype = parts[0].strip(), parts[1], parts[2].strip()
        if not uuid:
            continue
        if ctype in ("802-3-ethernet", "802-11-wireless", "ethernet", "wifi"):
            preferred = (uuid, name)
            break
        if fallback is None and ctype in ("bridge", "bond", "pppoe"):
            fallback = (uuid, name)
    return preferred or fallback or ("", "")


def _flush_dns_cache(job_id: str, timeout: int = 15) -> int:
    """Flush DNS cache if systemd-resolved (resolvectl) is available; skip gracefully otherwise."""
    if not shutil.which("resolvectl"):
        append_job_log(job_id, "DNS cache flush skipped (systemd-resolved / resolvectl not installed).")
        return 0
    rc, _, err = run_cmd(["resolvectl", "flush-caches"], timeout=timeout)
    if rc == 0:
        append_job_log(job_id, "DNS cache flushed.")
        return 0
    low = (err or "").lower()
    if any(k in low for k in ("unit not found", "could not get", "no such file", "service not", "not active")):
        append_job_log(job_id, "DNS cache flush skipped (systemd-resolved is not active).")
        return 0
    append_job_log(job_id, "Retrying DNS flush with administrator prompt (pkexec)...")
    rc2 = run_cmd_streaming(job_id, ["pkexec", "resolvectl", "flush-caches"], timeout=max(45, timeout))
    if rc2 != 0:
        append_job_log(job_id, "DNS cache flush skipped (could not flush via resolvectl).")
    return rc2


_DNS_PRESETS = {
    "cloudflare": ("1.1.1.1", "1.0.0.1"),
    "google": ("8.8.8.8", "8.8.4.4"),
    "quad9": ("9.9.9.9", "149.112.112.112"),
    "opendns": ("208.67.222.222", "208.67.220.220"),
}


def _parallel_dns_pings() -> dict[str, float | None]:
    results: dict[str, float | None] = {}
    def probe(name: str, ip: str) -> None:
        results[name] = _ping_ms(ip)
    threads = [threading.Thread(target=probe, args=(k, v[0]), daemon=True) for k, v in _DNS_PRESETS.items()]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=3.5)
    return results


def get_active_ports() -> list[dict[str, Any]]:
    rc, out, _ = run_cmd(["ss", "-tulpn"], timeout=6)
    items: list[dict[str, Any]] = []
    seen: set[tuple[int, int]] = set()
    if rc == 0 and out:
        for line in out.splitlines()[1:]:
            parts = line.split()
            if len(parts) < 5:
                continue
            proto = parts[0].upper()
            state = parts[1].upper()
            local = parts[4]
            if ":" not in local:
                continue
            port_s = local.rsplit(":", 1)[1]
            if not port_s.isdigit():
                continue
            port = int(port_s)
            rest = " ".join(parts[5:])
            m_pid = re.search(r"pid=(\d+)", rest)
            m_name = re.search(r'"([^"]+)"', rest)
            pid = int(m_pid.group(1)) if m_pid else 0
            name = m_name.group(1) if m_name else (f"pid-{pid}" if pid else "system")
            if (port, pid) in seen:
                continue
            seen.add((port, pid))
            items.append({
                "port": port,
                "proto": proto,
                "state": state,
                "address": local,
                "pid": pid,
                "name": name,
                "can_stop": pid > 1 and pid != os.getpid(),
            })
    items.sort(key=lambda x: x["port"])
    return items[:150]


def get_dns_status() -> dict[str, Any]:
    uuid, con = _get_active_nm_connection_info()
    dns_list: list[str] = []
    nmcli_ok = bool(shutil.which("nmcli"))
    if uuid:
        rc, out, _ = run_cmd(["nmcli", "-g", "ipv4.dns", "con", "show", "uuid", uuid], timeout=5)
        if rc == 0 and out:
            dns_list = [x.strip() for x in out.replace(",", " ").split() if x.strip()]
    preset = "auto"
    for p_name, (p1, p2) in _DNS_PRESETS.items():
        if any(s in (p1, p2) for s in dns_list):
            preset = p_name
            break
    if preset == "auto" and dns_list:
        preset = "custom"
    pings = _parallel_dns_pings()
    return {
        "connection": con or ("NetworkManager not installed" if not nmcli_ok else "No active connection"),
        "dns_servers": dns_list,
        "preset": preset,
        "cloudflare_ms": pings.get("cloudflare"),
        "google_ms": pings.get("google"),
        "quad9_ms": pings.get("quad9"),
        "opendns_ms": pings.get("opendns"),
        "supported": nmcli_ok and bool(uuid),
    }


def execute_dns_switch_job(job_id: str, preset: str) -> None:
    if not shutil.which("nmcli"):
        append_job_log(job_id, "ERROR: NetworkManager (nmcli) is not installed on this system.")
        finish_job(job_id, "error")
        return
    dns_map = {k: (f"{v[0]} {v[1]}", "yes") for k, v in _DNS_PRESETS.items()}
    dns_map["auto"] = ("", "no")
    if preset not in dns_map:
        append_job_log(job_id, f"ERROR: Unknown DNS preset '{preset}'.")
        finish_job(job_id, "error")
        return
    uuid, con = _get_active_nm_connection_info()
    if not uuid:
        append_job_log(job_id, "ERROR: No active NetworkManager connection found.")
        finish_job(job_id, "error")
        return
    servers, ignore_auto = dns_map[preset]
    append_job_log(job_id, f"Connection: {con} ({uuid})")
    mod_cmd = ["nmcli", "con", "mod", "uuid", uuid, "ipv4.dns", servers, "ipv4.ignore-auto-dns", ignore_auto]
    rc = run_cmd_streaming(job_id, mod_cmd, timeout=15)
    if rc != 0:
        append_job_log(job_id, "Retrying with administrator prompt (pkexec)...")
        rc = run_cmd_streaming(job_id, ["pkexec"] + mod_cmd, timeout=60)
    if rc != 0:
        append_job_log(job_id, f"\nERROR: Failed to update DNS settings (exit code {rc}).")
        finish_job(job_id, "error", {"exit_code": rc})
        return
    up_cmd = ["nmcli", "con", "up", "uuid", uuid]
    rc_up = run_cmd_streaming(job_id, up_cmd, timeout=25)
    if rc_up != 0:
        append_job_log(job_id, "Retrying reconnect with administrator prompt (pkexec)...")
        rc_up = run_cmd_streaming(job_id, ["pkexec"] + up_cmd, timeout=60)
    if rc_up != 0:
        append_job_log(job_id, f"\nERROR: DNS saved, but failed to reactivate '{con}' (exit code {rc_up}). Reconnect manually to apply.")
        finish_job(job_id, "error", {"exit_code": rc_up})
        return
    _flush_dns_cache(job_id, timeout=15)
    append_job_log(job_id, f"\nDNS switched to {preset} successfully.")
    finish_job(job_id, "done")


# ---------------------------------------------------------------------------
# VPN Manager (VPNGate free servers + WireGuard/OpenVPN import + VPN CLIs)
# ---------------------------------------------------------------------------
VPN_DIR = HOME / ".config" / "bonjohr-optimizer" / "vpn"
_vpn_lock = threading.Lock()
_vpngate_cache: dict[str, Any] = {"ts": 0.0, "servers": [], "configs": {}}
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
        if in_block:
            out_lines.append(raw)
            continue
        if not s or s.startswith("#") or s.startswith(";"):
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


def _fetch_public_ip_info() -> dict[str, str]:
    try:
        req = urllib.request.Request(
            "https://ipwho.is/",
            headers={"User-Agent": f"BonjohrOptimizer/{APP_VERSION_LABEL}"},
        )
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
    try:
        req = urllib.request.Request(
            "https://api.ipify.org?format=json",
            headers={"User-Agent": f"BonjohrOptimizer/{APP_VERSION_LABEL}"},
        )
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        if isinstance(data, dict) and data.get("ip"):
            return {"ip": str(data["ip"]), "country": "", "country_code": ""}
    except Exception:
        pass
    return {"ip": "", "country": "", "country_code": ""}


def _list_nm_vpn_profiles() -> list[dict[str, Any]]:
    if not shutil.which("nmcli"):
        return []
    rc, out, _ = run_cmd(["nmcli", "-t", "-f", "UUID,NAME,TYPE,ACTIVE", "con", "show"], timeout=5)
    if rc != 0 or not out:
        return []
    profiles: list[dict[str, Any]] = []
    for line in out.splitlines():
        parts = _split_nmcli_terse(line)
        if len(parts) < 4:
            continue
        uuid_s, name, ctype, active_s = parts[0].strip(), parts[1], parts[2].strip(), parts[3].strip().lower()
        if ctype in ("vpn", "wireguard") and uuid_s:
            needs_auth = False
            if ctype == "vpn" and not name.startswith("Bonjohr-VPNGate-"):
                drc, dout, _ = run_cmd(["nmcli", "-g", "vpn.data", "con", "show", "uuid", uuid_s], timeout=4)
                if drc == 0:
                    data_str = dout or ""
                    has_user = bool(re.search(r"(^|,)\s*username\s*=\s*[^,\s]+", data_str))
                    pw_never_saved = bool(re.search(r"(^|,)\s*password-flags\s*=\s*2\b", data_str))
                    ovpn_file = VPN_DIR / f"{name}.ovpn"
                    has_auth_directive = False
                    if ovpn_file.is_file():
                        try:
                            has_auth_directive = bool(re.search(r"^\s*auth-user-pass\b", ovpn_file.read_text(encoding="utf-8", errors="ignore"), re.M | re.I))
                        except OSError:
                            pass
                    needs_auth = (pw_never_saved or has_auth_directive) and not has_user
            profiles.append({
                "uuid": uuid_s,
                "name": name,
                "type": ctype,
                "active": active_s == "yes",
                "is_vpngate": name.startswith("Bonjohr-VPNGate-"),
                "needs_auth": needs_auth,
            })
    return profiles


def _detect_vpn_clis() -> list[dict[str, Any]]:
    clis: list[dict[str, Any]] = []
    # NordVPN
    if shutil.which("nordvpn"):
        rc, out, _ = run_cmd(["nordvpn", "status"], timeout=4)
        low = (out or "").lower()
        connected = rc == 0 and "status: connected" in low
        status_line = next((l.strip() for l in (out or "").splitlines() if "status:" in l.lower() or "country:" in l.lower()), "Installed")
        clis.append({"id": "nordvpn", "name": "NordVPN", "installed": True, "connected": connected, "status": status_line, "supports_country": True})
    # Cloudflare WARP
    if shutil.which("warp-cli"):
        rc, out, _ = run_cmd(["warp-cli", "status"], timeout=4)
        low = (out or "").lower()
        connected = rc == 0 and "connected" in low and "disconnected" not in low
        status_line = (out or "").strip().splitlines()[0] if (out or "").strip() else "Installed"
        clis.append({"id": "warp-cli", "name": "Cloudflare WARP", "installed": True, "connected": connected, "status": status_line, "supports_country": False})
    # Tailscale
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
    # Mullvad
    if shutil.which("mullvad"):
        rc, out, _ = run_cmd(["mullvad", "status"], timeout=4)
        low = (out or "").lower()
        connected = rc == 0 and low.startswith("connected")
        status_line = (out or "").strip().splitlines()[0] if (out or "").strip() else "Installed"
        clis.append({"id": "mullvad", "name": "Mullvad VPN", "installed": True, "connected": connected, "status": status_line, "supports_country": False})
    return clis


def _invalidate_vpn_cache() -> None:
    with _cache_lock:
        _static_cache.pop("vpn_ip", None)


def get_vpn_status() -> dict[str, Any]:
    profiles = _list_nm_vpn_profiles()
    clis = _detect_vpn_clis()
    active_name = ""
    active_type = ""
    active_uuid = ""
    for p in profiles:
        if p["active"]:
            active_name = p["name"]
            active_type = p["type"]
            active_uuid = p["uuid"]
            break
    if not active_name:
        for c in clis:
            if c["connected"] and c["id"] != "tailscale":
                active_name = c["name"]
                active_type = c["id"]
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
        "nm_available": bool(shutil.which("nmcli")),
        "ovpn_available": bool(shutil.which("openvpn")),
        "wg_available": bool(shutil.which("wg-quick")),
    }


def get_vpngate_servers(refresh: bool = False) -> dict[str, Any]:
    now = time.time()
    with _vpn_lock:
        if not refresh and _vpngate_cache["servers"] and now - _vpngate_cache["ts"] < 300:
            return {
                "servers": _vpngate_cache["servers"],
                "fetched_at": int(_vpngate_cache["ts"]),
                "cached": True,
            }
    try:
        req = urllib.request.Request(
            _VPNGATE_API_URL,
            headers={"User-Agent": f"BonjohrOptimizer/{APP_VERSION_LABEL}"},
        )
        with urllib.request.urlopen(req, timeout=14) as resp:
            raw_csv = resp.read().decode("utf-8", errors="replace")
    except Exception as exc:
        with _vpn_lock:
            if _vpngate_cache["servers"]:
                return {"servers": _vpngate_cache["servers"], "fetched_at": int(_vpngate_cache["ts"]), "cached": True, "warning": str(exc)}
        return {"servers": [], "error": f"Could not reach VPNGate: {exc}"}

    lines = [l for l in raw_csv.splitlines() if l.strip() and not l.startswith("*") and not l.startswith("#")]
    parsed: list[tuple[int, dict[str, Any], str]] = []
    reader = csv.reader(io.StringIO("\n".join(lines)))
    for row in reader:
        if len(row) < 15:
            continue
        hostname, ip, score_s, ping_s, speed_s, country_long, country_short, sessions_s = row[:8]
        b64_cfg = row[14].strip()
        if not ip or not b64_cfg or not country_long:
            continue
        if not re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", ip.strip()):
            continue
        try:
            score = int(score_s)
        except ValueError:
            score = 0
        try:
            ping_ms = int(ping_s)
        except ValueError:
            ping_ms = -1
        try:
            speed_mbps = round(int(speed_s) / 1_000_000, 1)
        except ValueError:
            speed_mbps = 0.0
        try:
            sessions = int(sessions_s)
        except ValueError:
            sessions = 0
        cc = re.sub(r"[^A-Za-z]", "", country_short.upper())[:4] or "XX"
        sid = hashlib.sha1(f"{hostname}:{ip}:{cc}".encode("utf-8")).hexdigest()[:12]
        parsed.append((
            score,
            {
                "id": sid,
                "hostname": hostname.strip(),
                "ip": ip.strip(),
                "country": country_long.strip(),
                "country_code": cc,
                "ping_ms": ping_ms if ping_ms >= 0 else None,
                "speed_mbps": speed_mbps,
                "sessions": sessions,
                "score": score,
            },
            b64_cfg,
        ))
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


def _disconnect_nm_vpns(job_id: str) -> None:
    for p in _list_nm_vpn_profiles():
        if p["active"]:
            append_job_log(job_id, f"Disconnecting {p['name']}...")
            rc = run_cmd_streaming(job_id, ["nmcli", "con", "down", "uuid", p["uuid"]], timeout=20)
            if rc != 0:
                run_cmd_streaming(job_id, ["pkexec", "nmcli", "con", "down", "uuid", p["uuid"]], timeout=45)


def _cleanup_old_vpngate_profiles() -> None:
    for p in _list_nm_vpn_profiles():
        if p.get("is_vpngate") and not p["active"]:
            run_cmd(["nmcli", "con", "delete", "uuid", p["uuid"]], timeout=10)


def execute_vpngate_connect_job(job_id: str, server_id: str) -> None:
    if not shutil.which("nmcli"):
        append_job_log(job_id, "ERROR: NetworkManager (nmcli) is required to connect VPNGate profiles.")
        finish_job(job_id, "error")
        return
    with _vpn_lock:
        b64_cfg = _vpngate_cache["configs"].get(server_id, "")
        srv = next((s for s in _vpngate_cache["servers"] if s["id"] == server_id), None)
    if not b64_cfg or not srv:
        append_job_log(job_id, "ERROR: Server expired from cache. Refresh the free server list and try again.")
        finish_job(job_id, "error")
        return
    try:
        raw_ovpn = base64.b64decode(b64_cfg).decode("utf-8", errors="replace")
    except Exception as exc:
        append_job_log(job_id, f"ERROR: Invalid OpenVPN config payload: {exc}")
        finish_job(job_id, "error")
        return

    safe_ovpn = _sanitize_ovpn(raw_ovpn, add_legacy_ciphers=True)
    VPN_DIR.mkdir(parents=True, exist_ok=True)
    profile_name = f"Bonjohr-VPNGate-{srv['country_code']}-{srv['ip']}"
    ovpn_path = VPN_DIR / f"{profile_name}.ovpn"
    ovpn_path.write_text(safe_ovpn, encoding="utf-8")
    try:
        os.chmod(ovpn_path, 0o600)
    except OSError:
        pass

    _disconnect_nm_vpns(job_id)
    _cleanup_old_vpngate_profiles()

    append_job_log(job_id, f"Importing {srv['country']} ({srv['ip']}) into NetworkManager...")
    imp_cmd = ["nmcli", "connection", "import", "type", "openvpn", "file", str(ovpn_path)]
    rc = run_cmd_streaming(job_id, imp_cmd, timeout=20)
    if rc != 0:
        append_job_log(job_id, "Retrying import with administrator prompt (pkexec)...")
        rc = run_cmd_streaming(job_id, ["pkexec"] + imp_cmd, timeout=60)
    if rc != 0:
        append_job_log(job_id, "ERROR: Could not import OpenVPN profile. Ensure NetworkManager-openvpn is installed.")
        finish_job(job_id, "error", {"exit_code": rc})
        return

    target = next((p for p in _list_nm_vpn_profiles() if p["name"] == profile_name), None)
    up_cmd = ["nmcli", "con", "up", "uuid", target["uuid"]] if target else ["nmcli", "con", "up", profile_name]
    append_job_log(job_id, f"Connecting to {srv['country']} ({srv['ip']})...")
    rc_up = run_cmd_streaming(job_id, up_cmd, timeout=45)
    if rc_up != 0:
        append_job_log(job_id, "Retrying connect with administrator prompt (pkexec)...")
        rc_up = run_cmd_streaming(job_id, ["pkexec"] + up_cmd, timeout=75)
    _invalidate_vpn_cache()
    if rc_up == 0:
        append_job_log(job_id, f"\nConnected to {srv['country']} ({srv['ip']})!")
        finish_job(job_id, "done")
    else:
        append_job_log(job_id, "\nERROR: Connection failed. Volunteer servers go offline often — try another server in the same country.")
        finish_job(job_id, "error", {"exit_code": rc_up})


def _shred_and_unlink(path: str) -> None:
    if not path:
        return
    try:
        p = Path(path)
        if p.is_file():
            size = p.stat().st_size
            if size > 0:
                p.write_bytes(b"\x00" * size)
            p.unlink(missing_ok=True)
    except OSError:
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:
            pass


def execute_vpn_connect_job(
    job_id: str,
    mode: str,
    profile_uuid: str = "",
    cli: str = "",
    country: str = "",
    username: str = "",
    password: str = "",
) -> None:
    if mode == "nm":
        if not shutil.which("nmcli"):
            append_job_log(job_id, "ERROR: NetworkManager (nmcli) is not installed.")
            finish_job(job_id, "error")
            return
        match = next((p for p in _list_nm_vpn_profiles() if p["uuid"] == profile_uuid), None)
        if not match:
            append_job_log(job_id, "ERROR: VPN profile not found.")
            finish_job(job_id, "error")
            return
        _disconnect_nm_vpns(job_id)
        append_job_log(job_id, f"Connecting to {match['name']}...")
        ephemeral_auth = bool(username or password)
        pw_file = ""
        set_temp_user = False
        try:
            if ephemeral_auth:
                if any(c in username for c in ("\n", "\r", "\x00", ",")) or any(c in password for c in ("\n", "\r", "\x00")):
                    append_job_log(job_id, "ERROR: Invalid characters in username or password.")
                    finish_job(job_id, "error")
                    return
                if username:
                    mod_cmd = ["nmcli", "con", "mod", "uuid", profile_uuid, "+vpn.data", f"username={username},password-flags=2"]
                    mrc, _, _ = run_cmd(mod_cmd, timeout=10)
                    if mrc != 0:
                        mrc, _, _ = run_cmd(["pkexec"] + mod_cmd, timeout=45)
                    if mrc == 0:
                        set_temp_user = True
                if password:
                    # Prefer RAM-backed XDG_RUNTIME_DIR tmpfs; wipe and unlink immediately in finally.
                    rt_dir = os.environ.get("XDG_RUNTIME_DIR")
                    base_tmp = rt_dir if (rt_dir and os.path.isdir(rt_dir)) else None
                    fd, pw_file = tempfile.mkstemp(prefix="bonjohr-vpn-", dir=base_tmp)
                    try:
                        os.chmod(pw_file, 0o600)
                        with os.fdopen(fd, "w", encoding="utf-8") as fh:
                            fh.write(f"vpn.secrets.password:{password}\n")
                    except Exception:
                        _shred_and_unlink(pw_file)
                        raise
            up_cmd = ["nmcli", "con", "up", "uuid", profile_uuid]
            if pw_file:
                up_cmd += ["passwd-file", pw_file]
            rc = run_cmd_streaming(job_id, up_cmd, timeout=45)
            if rc != 0:
                append_job_log(job_id, "Retrying with administrator prompt (pkexec)...")
                rc = run_cmd_streaming(job_id, ["pkexec"] + up_cmd, timeout=75)
        finally:
            if pw_file:
                _shred_and_unlink(pw_file)
            if set_temp_user:
                clr_cmd = ["nmcli", "con", "mod", "uuid", profile_uuid, "-vpn.data", "username"]
                crc, _, _ = run_cmd(clr_cmd, timeout=10)
                if crc != 0:
                    run_cmd(["pkexec"] + clr_cmd, timeout=45)
            username = ""
            password = ""
        _invalidate_vpn_cache()
        finish_job(job_id, "done" if rc == 0 else "error", {"exit_code": rc})
        return

    if mode == "cli":
        if cli == "nordvpn" and shutil.which("nordvpn"):
            cmd = ["nordvpn", "connect"]
            clean_country = country.strip()
            if clean_country:
                if not re.fullmatch(r"[A-Za-z0-9 _-]{1,40}", clean_country):
                    append_job_log(job_id, "ERROR: Invalid country name.")
                    finish_job(job_id, "error")
                    return
                cmd.append(clean_country)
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
        finish_job(job_id, "done" if rc == 0 else "error", {"exit_code": rc})
        return

    append_job_log(job_id, "ERROR: Invalid VPN connection mode.")
    finish_job(job_id, "error")


def execute_vpn_disconnect_job(job_id: str, cli: str = "") -> None:
    if cli:
        cmd_map = {
            "nordvpn": ["nordvpn", "disconnect"],
            "warp-cli": ["warp-cli", "disconnect"],
            "tailscale": ["tailscale", "down"],
            "mullvad": ["mullvad", "disconnect"],
        }
        cmd = cmd_map.get(cli)
        if not cmd or not shutil.which(cli):
            append_job_log(job_id, f"ERROR: VPN CLI '{cli}' is not available.")
            finish_job(job_id, "error")
            return
        rc = run_cmd_streaming(job_id, cmd, timeout=30)
        _invalidate_vpn_cache()
        finish_job(job_id, "done" if rc == 0 else "error", {"exit_code": rc})
        return

    _disconnect_nm_vpns(job_id)
    for c in _detect_vpn_clis():
        if c["connected"] and c["id"] in ("nordvpn", "warp-cli", "mullvad"):
            dis_map = {
                "nordvpn": ["nordvpn", "disconnect"],
                "warp-cli": ["warp-cli", "disconnect"],
                "mullvad": ["mullvad", "disconnect"],
            }
            run_cmd_streaming(job_id, dis_map[c["id"]], timeout=30)
    _cleanup_old_vpngate_profiles()
    _invalidate_vpn_cache()
    append_job_log(job_id, "VPN disconnected.")
    finish_job(job_id, "done")


def import_vpn_profile(name: str, filename: str, content: str) -> tuple[bool, int, dict[str, Any]]:
    if not shutil.which("nmcli"):
        return False, 400, {"error": "NetworkManager (nmcli) is required to import VPN profiles."}
    if not content or len(content.encode("utf-8")) > 256 * 1024:
        return False, 400, {"error": "Config file is empty or exceeds 256 KB."}
    ext = Path(filename or "").suffix.lower()
    if ext not in (".ovpn", ".conf"):
        return False, 400, {"error": "Only .ovpn (OpenVPN) and .conf (WireGuard) files are supported."}
    vpn_type = "openvpn" if ext == ".ovpn" else "wireguard"
    if vpn_type == "openvpn":
        cleaned = _sanitize_ovpn(content, add_legacy_ciphers=False)
    else:
        if "[interface]" not in content.lower() or "[peer]" not in content.lower():
            return False, 400, {"error": "Invalid WireGuard config (missing [Interface] or [Peer])."}
        cleaned = content.replace("\r\n", "\n")
    slug = _safe_vpn_slug(name or Path(filename).stem, fallback="vpn-profile")
    VPN_DIR.mkdir(parents=True, exist_ok=True)
    dst = VPN_DIR / f"{slug}{ext}"
    dst.write_text(cleaned, encoding="utf-8")
    try:
        os.chmod(dst, 0o600)
    except OSError:
        pass
    rc, out, err = run_cmd(["nmcli", "connection", "import", "type", vpn_type, "file", str(dst)], timeout=20)
    if rc != 0:
        rc, out, err = run_cmd(["pkexec", "nmcli", "connection", "import", "type", vpn_type, "file", str(dst)], timeout=60)
    if rc != 0:
        return False, 500, {"error": (err or out or f"Failed to import {vpn_type} profile.").strip()}
    # Prevent NetworkManager from auto-connecting imported WireGuard/VPN profiles on import/reboot,
    # and enforce password-flags=2 (never save password) for OpenVPN profiles with auth-user-pass.
    m_uuid = re.search(r"\(([0-9a-fA-F-]{36})\)", out or "")
    if m_uuid:
        mod_cmd = ["nmcli", "con", "mod", "uuid", m_uuid.group(1), "connection.autoconnect", "no"]
        if vpn_type == "openvpn" and re.search(r"^\s*auth-user-pass\b", cleaned, re.M | re.I):
            mod_cmd += ["+vpn.data", "password-flags=2"]
        mrc, _, _ = run_cmd(mod_cmd, timeout=10)
        if mrc != 0:
            run_cmd(["pkexec"] + mod_cmd, timeout=45)
    needs_auth = vpn_type == "openvpn" and bool(re.search(r"^\s*auth-user-pass\b", cleaned, re.M | re.I))
    return True, 200, {"ok": True, "name": slug, "type": vpn_type, "needs_auth": needs_auth, "message": f"Imported {slug} ({vpn_type})."}


def delete_vpn_profile(profile_uuid: str) -> tuple[bool, int, dict[str, Any]]:
    if not shutil.which("nmcli"):
        return False, 400, {"error": "NetworkManager (nmcli) is not installed."}
    match = next((p for p in _list_nm_vpn_profiles() if p["uuid"] == profile_uuid), None)
    if not match:
        return False, 404, {"error": "VPN profile not found."}
    rc, out, err = run_cmd(["nmcli", "con", "delete", "uuid", profile_uuid], timeout=15)
    if rc != 0:
        rc, out, err = run_cmd(["pkexec", "nmcli", "con", "delete", "uuid", profile_uuid], timeout=60)
    if rc != 0:
        return False, 500, {"error": (err or out or "Failed to delete VPN profile.").strip()}
    _invalidate_vpn_cache()
    return True, 200, {"ok": True, "message": f"Removed {match['name']}."}


# ---------------------------------------------------------------------------
# Protection & Privacy Monitor (Security status + Camera/Mic usage on Linux)
# ---------------------------------------------------------------------------
_privacy_lock = threading.Lock()
_privacy_history: dict[tuple[str, str], dict[str, Any]] = {}


def _proc_display_name(pid: int) -> str:
    try:
        comm = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="ignore").strip()
        if comm:
            return comm
    except OSError:
        pass
    return f"pid-{pid}"


def _scan_flatpak_media_perms() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    cam: list[dict[str, Any]] = []
    mic: list[dict[str, Any]] = []
    if not shutil.which("flatpak"):
        return cam, mic
    rc, out, _ = run_cmd(["flatpak", "list", "--app", "--columns=name,application"], timeout=8)
    if rc != 0 or not out:
        return cam, mic
    # Check XDG Portal camera permissions in one call
    portal_denied: set[str] = set()
    prc_all, pout_all, _ = run_cmd(["flatpak", "permission-list"], timeout=5)
    if prc_all == 0 and pout_all:
        for pl in pout_all.splitlines():
            pcols = pl.split("\t")
            if len(pcols) >= 4 and pcols[0] == "devices" and pcols[1] == "camera" and pcols[3].strip().lower() == "no":
                portal_denied.add(pcols[2].strip())
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        name, app_id = parts[0].strip(), parts[1].strip()
        if not app_id or _is_excluded_app(name, app_id):
            continue
        prc, pout, _ = run_cmd(["flatpak", "info", "--show-permissions", app_id], timeout=4)
        if prc != 0 or not pout:
            continue
        low = pout.lower()
        has_cam = bool(re.search(r"devices=.*(\ball\b|camera)", low))
        has_mic = bool(re.search(r"sockets=.*(pulseaudio|pipewire)", low))
        ov_rc, ov_out, _ = run_cmd(["flatpak", "override", "--user", "--show", app_id], timeout=3)
        ov_low = (ov_out or "").lower() if ov_rc == 0 else ""
        cam_blocked = (app_id in portal_denied) or bool(re.search(r"devices=.*(!all|!camera)", ov_low))
        mic_blocked = bool(re.search(r"sockets=.*!pulseaudio", ov_low))
        if has_cam or cam_blocked:
            cam.append({
                "name": name or app_id,
                "id": app_id,
                "allowed": not cam_blocked,
                "detail": "Flatpak permission (camera blocked)" if cam_blocked else "Flatpak permission (camera/devices)",
            })
        if has_mic or mic_blocked:
            mic.append({
                "name": name or app_id,
                "id": app_id,
                "allowed": not mic_blocked,
                "detail": "Flatpak permission (mic/audio blocked)" if mic_blocked else "Flatpak permission (audio/mic)",
            })
    return cam, mic


def _linux_camera_modules() -> list[str]:
    mods: list[str] = []
    try:
        loaded = Path("/proc/modules").read_text(encoding="utf-8", errors="ignore").splitlines()
        names = {l.split()[0] for l in loaded if l.strip()}
        for m in ("uvcvideo", "v4l2loopback"):
            if m in names:
                mods.append(m)
    except OSError:
        pass
    return mods


def toggle_camera_permission(app_id: str, allow: bool) -> tuple[bool, int, dict[str, Any]]:
    if not shutil.which("flatpak"):
        return False, 400, {"error": "Flatpak is not installed."}
    if not app_id or not re.fullmatch(r"[A-Za-z0-9._-]+", app_id) or _is_excluded_app("", app_id):
        return False, 400, {"error": "Invalid application ID."}
    # 1. XDG Desktop Portal camera permission (works for portal-aware apps without breaking GPU)
    run_cmd(["flatpak", "permission-set", "devices", "camera", app_id, "yes" if allow else "no"], timeout=8)
    # 2. User override for raw /dev/video* while preserving GPU (--device=dri)
    if allow:
        ov_cmd = ["flatpak", "override", "--user", "--device=all", app_id]
    else:
        ov_cmd = ["flatpak", "override", "--user", "--nodevice=all", "--device=dri", app_id]
    rc, out, err = run_cmd(ov_cmd, timeout=10)
    if rc != 0:
        return False, 500, {"error": (err or out or "Failed to update Flatpak camera permission.").strip()}
    with _cache_lock:
        _static_cache.pop("flatpak_media_perms", None)
    state_word = "enabled" if allow else "disabled"
    return True, 200, {"ok": True, "message": f"Camera {state_word} for {app_id}. Restart the app for changes to apply."}


_CAMERA_BLACKLIST_PATH = Path("/etc/modprobe.d/bonjohr-disable-camera.conf")
_MIC_GUARD_SCRIPT_PATH = HOME / ".config" / "bonjohr-optimizer" / "mic-mute-guard.sh"
_MIC_GUARD_AUTOSTART_PATH = AUTOSTART_DIR / "bonjohr-mic-mute.desktop"


def _is_global_linux_camera_allowed() -> bool:
    return not _CAMERA_BLACKLIST_PATH.exists()


def toggle_global_camera(allow: bool) -> tuple[bool, int, dict[str, Any]]:
    if not allow:
        script = (
            f"cat <<'EOF' > {_CAMERA_BLACKLIST_PATH}\n"
            "# Managed by Bonjohr Optimizer (permanent camera disable)\n"
            "blacklist uvcvideo\n"
            "install uvcvideo /bin/false\n"
            "blacklist v4l2loopback\n"
            "install v4l2loopback /bin/false\n"
            "EOF\n"
            f"chmod 644 {_CAMERA_BLACKLIST_PATH}\n"
            "failed=''\n"
            "for m in uvcvideo v4l2loopback; do\n"
            "  if grep -q \"^$m \" /proc/modules 2>/dev/null; then\n"
            "    modprobe -r \"$m\" 2>/dev/null || failed=\"$failed $m\"\n"
            "  fi\n"
            "done\n"
            "if [ -n \"$failed\" ]; then echo \"IN_USE:$failed\"; fi\n"
        )
        rc, out, err = run_cmd(["pkexec", "sh", "-c", script], timeout=45)
        if rc != 0:
            return False, 500, {"error": (err or out or "Could not permanently disable camera.").strip()}
        if "IN_USE:" in (out or ""):
            in_use = (out or "").split("IN_USE:", 1)[1].strip()
            return True, 200, {
                "ok": True,
                "allowed": False,
                "message": f"Camera permanently disabled for future reboots, but currently in use ({in_use}). Close that app or restart to finish unloading.",
            }
        return True, 200, {
            "ok": True,
            "allowed": False,
            "message": "Camera permanently disabled (blocked across reboots).",
        }
    script = f"rm -f {_CAMERA_BLACKLIST_PATH} && (modprobe uvcvideo 2>/dev/null || true)\n"
    rc, out, err = run_cmd(["pkexec", "sh", "-c", script], timeout=45)
    if rc != 0:
        return False, 500, {"error": (err or out or "Could not re-enable camera.").strip()}
    return True, 200, {"ok": True, "allowed": True, "message": "Camera permanently enabled."}


def _set_all_linux_mic_mute(mute: bool) -> tuple[bool, str]:
    mute_val = "1" if mute else "0"
    if shutil.which("pactl"):
        rc, out, err = run_cmd(["pactl", "list", "sources", "short"], timeout=5)
        muted_any = False
        last_err = ""
        if rc == 0 and out:
            for line in out.splitlines():
                cols = line.split("\t")
                if len(cols) >= 2 and ".monitor" not in cols[1]:
                    src_rc, _, src_err = run_cmd(["pactl", "set-source-mute", cols[0].strip(), mute_val], timeout=5)
                    if src_rc == 0:
                        muted_any = True
                    elif src_err:
                        last_err = src_err.strip()
        if muted_any:
            return True, ""
        # Fallback to @DEFAULT_SOURCE@ if list had no non-monitor entries
        src_rc, src_out, src_err = run_cmd(["pactl", "set-source-mute", "@DEFAULT_SOURCE@", mute_val], timeout=5)
        if src_rc == 0:
            return True, ""
        return False, (last_err or src_err or src_out or "Could not update microphone mute state.").strip()
    if shutil.which("wpctl"):
        rc, out, err = run_cmd(["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", mute_val], timeout=5)
        if rc == 0:
            return True, ""
        return False, (err or out or "Could not update microphone mute state.").strip()
    return False, "Neither pactl nor wpctl is available to toggle microphone."


def _sync_mic_guard_autostart(disabled: bool) -> None:
    try:
        if disabled:
            _MIC_GUARD_SCRIPT_PATH.parent.mkdir(parents=True, exist_ok=True)
            _MIC_GUARD_SCRIPT_PATH.write_text(
                "#!/bin/sh\n"
                "sleep 3\n"
                "if command -v pactl >/dev/null 2>&1; then\n"
                "  for id in $(pactl list sources short 2>/dev/null | awk '$2 !~ /\\.monitor$/ {print $1}'); do\n"
                "    pactl set-source-mute \"$id\" 1\n"
                "  done\n"
                "elif command -v wpctl >/dev/null 2>&1; then\n"
                "  wpctl set-mute @DEFAULT_AUDIO_SOURCE@ 1\n"
                "fi\n",
                encoding="utf-8",
            )
            os.chmod(_MIC_GUARD_SCRIPT_PATH, 0o755)
            AUTOSTART_DIR.mkdir(parents=True, exist_ok=True)
            _MIC_GUARD_AUTOSTART_PATH.write_text(
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Name=Bonjohr Mic Mute Guard\n"
                f"Exec={_MIC_GUARD_SCRIPT_PATH}\n"
                "OnlyShowIn=KDE;GNOME;XFCE;LXQt;\n"
                "NoDisplay=true\n"
                "X-GNOME-Autostart-enabled=true\n",
                encoding="utf-8",
            )
        else:
            _MIC_GUARD_AUTOSTART_PATH.unlink(missing_ok=True)
            _MIC_GUARD_SCRIPT_PATH.unlink(missing_ok=True)
    except OSError:
        pass


def _enforce_persistent_mic_state() -> None:
    if _app_settings.is_global_mic_disabled():
        _set_all_linux_mic_mute(True)


def _is_global_linux_mic_allowed() -> bool:
    if _app_settings.is_global_mic_disabled():
        return False
    if shutil.which("pactl"):
        rc, out, _ = run_cmd(["pactl", "get-source-mute", "@DEFAULT_SOURCE@"], timeout=3)
        if rc == 0 and out:
            return "yes" not in out.lower()
    if shutil.which("wpctl"):
        rc, out, _ = run_cmd(["wpctl", "get-volume", "@DEFAULT_AUDIO_SOURCE@"], timeout=3)
        if rc == 0 and out:
            return "[MUTED]" not in out
    return True


def toggle_mic_permission(app_id: str, allow: bool) -> tuple[bool, int, dict[str, Any]]:
    if not shutil.which("flatpak"):
        return False, 400, {"error": "Flatpak is not installed."}
    if not app_id or not re.fullmatch(r"[A-Za-z0-9._-]+", app_id) or _is_excluded_app("", app_id):
        return False, 400, {"error": "Invalid application ID."}
    flag = "--socket=pulseaudio" if allow else "--nosocket=pulseaudio"
    rc, out, err = run_cmd(["flatpak", "override", "--user", flag, app_id], timeout=10)
    if rc != 0:
        return False, 500, {"error": (err or out or "Failed to update Flatpak microphone permission.").strip()}
    with _cache_lock:
        _static_cache.pop("flatpak_media_perms", None)
    state_word = "enabled" if allow else "disabled"
    return True, 200, {"ok": True, "message": f"Microphone/audio {state_word} for {app_id}. Restart the app for changes to apply."}


def toggle_global_mic(allow: bool) -> tuple[bool, int, dict[str, Any]]:
    ok, err = _set_all_linux_mic_mute(not allow)
    if not ok:
        return False, 500, {"error": err}
    _app_settings.set_global_mic_disabled(not allow)
    _sync_mic_guard_autostart(not allow)
    msg = (
        "Microphone permanently enabled (unmuted across logins)."
        if allow
        else "Microphone permanently disabled (muted across logins and reboots)."
    )
    return True, 200, {"ok": True, "allowed": allow, "message": msg}


def get_privacy_status() -> dict[str, Any]:
    now_str = time.strftime("%H:%M:%S")
    cam_active: dict[str, dict[str, Any]] = {}
    mic_active: dict[str, dict[str, Any]] = {}

    # 1. Active camera via /proc/[pid]/fd -> /dev/video*
    #    Active mic fallback via /proc/[pid]/fd -> /dev/snd/pcm*c
    my_uid = os.getuid() if hasattr(os, "getuid") else -1
    try:
        for entry in os.scandir("/proc"):
            if not entry.name.isdigit():
                continue
            pid = int(entry.name)
            try:
                if my_uid >= 0 and entry.stat().st_uid != my_uid:
                    continue
            except OSError:
                continue
            fd_dir = f"/proc/{pid}/fd"
            try:
                fds = os.listdir(fd_dir)
            except OSError:
                continue
            for fd in fds:
                try:
                    target = os.readlink(f"{fd_dir}/{fd}")
                except OSError:
                    continue
                if target.startswith("/dev/video"):
                    pname = _proc_display_name(pid)
                    if not _is_excluded_app(pname, str(pid)):
                        cam_active[pname.lower()] = {
                            "name": pname,
                            "device": "camera",
                            "active": True,
                            "pid": pid,
                            "detail": target,
                            "last_used": "Now",
                            "allowed": True,
                        }
                elif target.startswith("/dev/snd/pcm") and target.endswith("c"):
                    pname = _proc_display_name(pid)
                    if pname.lower() not in ("pipewire", "wireplumber", "pulseaudio") and not _is_excluded_app(pname, str(pid)):
                        mic_active.setdefault(pname.lower(), {
                            "name": pname,
                            "device": "microphone",
                            "active": True,
                            "pid": pid,
                            "detail": target,
                            "last_used": "Now",
                            "allowed": True,
                        })
    except OSError:
        pass

    # 2. Active mic via pactl (ignores .monitor loopback sources so visualizers aren't flagged!)
    if shutil.which("pactl"):
        monitor_ids: set[str] = set()
        src_rc, src_out, _ = run_cmd(["pactl", "list", "sources", "short"], timeout=4)
        if src_rc == 0 and src_out:
            for line in src_out.splitlines():
                cols = line.split("\t")
                if len(cols) >= 2 and ".monitor" in cols[1]:
                    monitor_ids.add(cols[0].strip())
        so_rc, so_out, _ = run_cmd(["pactl", "list", "source-outputs"], timeout=4)
        if so_rc == 0 and so_out:
            blocks = re.split(r"(?m)^Source Output #", so_out)
            for blk in blocks[1:]:
                m_src = re.search(r"^\s*Source:\s*(\d+)", blk, re.M)
                if m_src and m_src.group(1) in monitor_ids:
                    continue
                if re.search(r"^\s*Corked:\s*yes\b", blk, re.M | re.I):
                    continue
                m_app = re.search(r'application\.name\s*=\s*"([^"]+)"', blk)
                m_bin = re.search(r'application\.process\.binary\s*=\s*"([^"]+)"', blk)
                m_pid = re.search(r'application\.process\.id\s*=\s*"(\d+)"', blk)
                name = (m_app.group(1) if m_app else (m_bin.group(1) if m_bin else "Unknown app")).strip()
                pid = int(m_pid.group(1)) if m_pid else 0
                if _is_excluded_app(name, m_bin.group(1) if m_bin else ""):
                    continue
                mic_active[name.lower()] = {
                    "name": name,
                    "device": "microphone",
                    "active": True,
                    "pid": pid,
                    "detail": f"PID {pid} · PipeWire" if pid else "PipeWire stream",
                    "last_used": "Now",
                    "allowed": True,
                }

    # 3. Active PipeWire camera streams via pw-dump (handles Portal/Flatpak cameras)
    if shutil.which("pw-dump"):
        pw_rc, pw_out, _ = run_cmd(["pw-dump"], timeout=4)
        if pw_rc == 0 and pw_out:
            try:
                nodes = json.loads(pw_out)
                for obj in nodes:
                    info = obj.get("info") or {}
                    if str(info.get("state") or "").lower() != "running":
                        continue
                    props = info.get("props") or {}
                    mc = str(props.get("media.class") or "")
                    if "Stream/Input/Video" in mc:
                        name = str(props.get("application.name") or props.get("node.name") or "Camera app").strip()
                        pid = int(props.get("application.process.id") or 0)
                        if not _is_excluded_app(name, ""):
                            cam_active[name.lower()] = {
                                "name": name,
                                "device": "camera",
                                "active": True,
                                "pid": pid,
                                "detail": f"PID {pid} · PipeWire" if pid else "PipeWire video stream",
                                "last_used": "Now",
                                "allowed": True,
                            }
            except Exception:
                pass

    # Update session history so recently active apps show up under Inactive
    with _privacy_lock:
        for dev, active_map in (("camera", cam_active), ("microphone", mic_active)):
            for k, item in active_map.items():
                _privacy_history[(dev, k)] = {**item, "last_seen": now_str}

        hist_cam = [
            {**v, "active": False, "last_used": f"Last seen {v['last_seen']}"}
            for (d, k), v in _privacy_history.items()
            if d == "camera" and k not in cam_active
        ]
        hist_mic = [
            {**v, "active": False, "last_seen": v["last_seen"], "last_used": f"Last seen {v['last_seen']}"}
            for (d, k), v in _privacy_history.items()
            if d == "microphone" and k not in mic_active
        ]

    # Add cached Flatpak permitted apps as Inactive entries (without duplicating active/history entries)
    fp_cam, fp_mic = get_cached("flatpak_media_perms", 120.0, _scan_flatpak_media_perms)
    cam_keys = set(cam_active.keys()) | {x["name"].lower() for x in hist_cam}
    mic_keys = set(mic_active.keys()) | {x["name"].lower() for x in hist_mic}
    for f in fp_cam:
        if f["name"].lower() not in cam_keys:
            hist_cam.append({
                "name": f["name"],
                "device": "camera",
                "active": False,
                "pid": 0,
                "detail": f["detail"],
                "last_used": "-",
                "allowed": bool(f.get("allowed", True)),
                "can_toggle": True,
                "app_id": f["id"],
            })
    for f in fp_mic:
        if f["name"].lower() not in mic_keys:
            hist_mic.append({
                "name": f["name"],
                "device": "microphone",
                "active": False,
                "pid": 0,
                "detail": f["detail"],
                "last_used": "-",
                "allowed": bool(f.get("allowed", True)),
                "can_toggle": True,
                "app_id": f["id"],
            })

    cam_active_list = sorted(cam_active.values(), key=lambda x: x["name"].lower())
    mic_active_list = sorted(mic_active.values(), key=lambda x: x["name"].lower())
    hist_cam.sort(key=lambda x: x["name"].lower())
    hist_mic.sort(key=lambda x: x["name"].lower())
    cam_mods = _linux_camera_modules()
    return {
        "platform": "linux",
        "camera_active": cam_active_list,
        "mic_active": mic_active_list,
        "camera_apps": cam_active_list + hist_cam,
        "mic_apps": mic_active_list + hist_mic,
        "camera_count": len(cam_active_list),
        "mic_count": len(mic_active_list),
        "global_camera_allowed": _is_global_linux_camera_allowed(),
        "global_mic_allowed": _is_global_linux_mic_allowed(),
        "camera_modules": cam_mods,
    }


def get_protection_status() -> dict[str, Any]:
    fw_state = "unknown"
    fw_ok = False
    if shutil.which("firewall-cmd"):
        rc, out, _ = run_cmd(["firewall-cmd", "--state"], timeout=4)
        fw_state = (out or "stopped").strip()
        fw_ok = rc == 0 and fw_state.lower() == "running"
    elif shutil.which("ufw"):
        rc, out, _ = run_cmd(["ufw", "status"], timeout=4)
        low = (out or "").lower()
        fw_ok = rc == 0 and "status: active" in low
        fw_state = "active" if fw_ok else "inactive"
    selinux = "unknown"
    if shutil.which("getenforce"):
        rc, out, _ = run_cmd(["getenforce"], timeout=4)
        if rc == 0 and out:
            selinux = out.strip()
    sb = get_cached("secure_boot", 15.0, get_secure_boot_state)
    clamav = bool(shutil.which("clamscan"))
    return {
        "platform": "linux",
        "firewall_state": fw_state,
        "firewall_enabled": fw_ok,
        "selinux": selinux,
        "secure_boot": sb,
        "clamav_installed": clamav,
        "privacy": get_privacy_status(),
    }


def _get_hardware_specs_uncached() -> dict[str, Any]:
    cpu = "Unknown CPU"
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.lower().startswith("model name") and ":" in line:
                cpu = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    board = "Unknown"
    for p in ("/sys/devices/virtual/dmi/id/board_vendor", "/sys/devices/virtual/dmi/id/board_name"):
        pass
    try:
        v = Path("/sys/devices/virtual/dmi/id/board_vendor").read_text(encoding="utf-8", errors="ignore").strip()
        n = Path("/sys/devices/virtual/dmi/id/board_name").read_text(encoding="utf-8", errors="ignore").strip()
        if v or n:
            board = f"{v} {n}".strip()
    except OSError:
        pass
    gpu = read_gpu()
    gpu_str = f"{gpu['name']} ({gpu['vram_total_mb']} MB VRAM · Driver {gpu['driver']})" if gpu else "No NVIDIA GPU detected"
    storage = ", ".join(f"{d['name']} ({format_bytes(d['total'])})" for d in get_all_disks())
    return {
        "cpu": cpu,
        "gpu": gpu_str,
        "gpu_driver": gpu["driver"] if gpu else "",
        "ram": format_bytes(read_meminfo()["total"]),
        "motherboard": board,
        "storage": storage,
        "os": get_os_summary().get("os", "Bazzite Linux"),
    }


def get_hardware_specs() -> dict[str, Any]:
    return get_cached("hw_specs", 60.0, _get_hardware_specs_uncached)


def _run_ping_series(host: str, count: int = 10) -> dict[str, Any]:
    rc, out, _ = run_cmd(["ping", "-c", str(count), "-W", "1", host], timeout=count * 2 + 4)
    times = [float(x) for x in re.findall(r"time=([0-9.]+)\s*ms", out or "", re.IGNORECASE)]
    lost_m = re.search(r"([0-9.]+)%\s*packet loss", out or "", re.IGNORECASE)
    loss_pct = float(lost_m.group(1)) if lost_m else (100.0 if not times else round(((count - len(times)) / count) * 100.0, 1))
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


def _find_linux_smartctl() -> str | None:
    p = shutil.which("smartctl")
    if p:
        return p
    for cand in ("/usr/sbin/smartctl", "/sbin/smartctl", "/usr/bin/smartctl"):
        if Path(cand).is_file():
            return cand
    return None


def _find_linux_busctl() -> str | None:
    for cand in ("/usr/bin/busctl", "/bin/busctl"):
        if Path(cand).is_file():
            return cand
    return shutil.which("busctl")


def _get_udisks2_drive_map(busctl_exe: str) -> dict[str, tuple[str, dict[str, Any]]]:
    """Map block device name (e.g. 'sda', 'nvme0n1') -> (udisks2_drive_path, drive_interfaces)."""
    rc, out, _ = run_cmd(
        [
            busctl_exe, "--json=short", "call",
            "org.freedesktop.UDisks2",
            "/org/freedesktop/UDisks2",
            "org.freedesktop.DBus.ObjectManager",
            "GetManagedObjects",
        ],
        timeout=8,
    )
    if rc != 0 or not out:
        return {}
    try:
        payload = json.loads(out)
        objects = (payload.get("data") or [{}])[0]
        if not isinstance(objects, dict):
            return {}
        dev_to_drive: dict[str, tuple[str, dict[str, Any]]] = {}
        for path, ifaces in objects.items():
            if not path.startswith("/org/freedesktop/UDisks2/block_devices/"):
                continue
            blk = ifaces.get("org.freedesktop.UDisks2.Block") or {}
            drive_path = (blk.get("Drive") or {}).get("data")
            if not isinstance(drive_path, str) or not drive_path or drive_path == "/":
                continue
            drive_ifaces = objects.get(drive_path)
            if isinstance(drive_ifaces, dict):
                dev_to_drive[path.rsplit("/", 1)[-1]] = (drive_path, drive_ifaces)
        return dev_to_drive
    except Exception:
        return {}


def _read_nvme_hwmon_temp(dev_name: str) -> int | None:
    try:
        base = Path(f"/sys/block/{dev_name}/device")
        for hw in base.glob("hwmon*/temp1_input"):
            raw = hw.read_text(encoding="utf-8").strip()
            if raw.lstrip("-").isdigit():
                val = int(raw) // 1000
                if 0 < val < 120:
                    return val
    except Exception:
        pass
    return None


def _get_storage_health_uncached() -> dict[str, Any]:
    drives: list[dict[str, Any]] = []
    smartctl_exe = _find_linux_smartctl()
    busctl_exe = _find_linux_busctl()
    udisks_map: dict[str, tuple[str, dict[str, Any]]] | None = None
    is_root = hasattr(os, "geteuid") and os.geteuid() == 0
    rc, out, _ = run_cmd(["lsblk", "-J", "-d", "-o", "NAME,MODEL,SIZE,ROTA,TRAN"], timeout=6)
    if rc == 0 and out:
        try:
            data = json.loads(out)
            for dev in data.get("blockdevices", []):
                name = str(dev.get("name") or "")
                if not name or name.startswith(("loop", "zram", "sr")):
                    continue
                size_s = str(dev.get("size") or "")
                size_m = re.match(r"([0-9.]+)\s*([GMTP]?)", size_s.upper())
                size_gb = 0
                if size_m:
                    val = float(size_m.group(1))
                    unit = size_m.group(2)
                    size_gb = int(val * 1024) if unit == "T" else (int(val) if unit == "G" else 0)
                rota = bool(dev.get("rota"))
                tran = str(dev.get("tran") or "").upper()
                media = "HDD" if rota else ("NVMe" if tran == "NVME" else "SSD")
                health = "Healthy"
                temp_c: int | None = _read_nvme_hwmon_temp(name) if media == "NVMe" else None
                life_pct: int | None = None
                perf_pct: int = 100
                power_hours: int | None = None
                read_err: int | None = None
                tbw_gb: float | None = None
                source = "lsblk"

                if smartctl_exe:
                    rc2, s_out, _ = run_cmd([smartctl_exe, "-j", "-H", "-A", f"/dev/{name}"], timeout=8)
                    if s_out:
                        try:
                            sd = json.loads(s_out)
                            passed = (sd.get("smart_status") or {}).get("passed")
                            if passed is False:
                                health = "Unhealthy"
                                perf_pct = 70
                            if sd.get("temperature", {}).get("current"):
                                temp_c = int(sd["temperature"]["current"])
                            if sd.get("power_on_time", {}).get("hours") is not None:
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
                                if media != "HDD":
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

                # Fallback to UDisks2 over D-Bus (works without root/sudo on Bazzite & Linux desktops)
                if busctl_exe and (life_pct is None or power_hours is None or read_err is None):
                    if udisks_map is None:
                        udisks_map = _get_udisks2_drive_map(busctl_exe)
                    entry = udisks_map.get(name)
                    if entry:
                        drive_path, drive_ifaces = entry
                        nvme_props = drive_ifaces.get("org.freedesktop.UDisks2.NVMe.Controller")
                        ata_props = drive_ifaces.get("org.freedesktop.UDisks2.Drive.Ata")
                        if isinstance(nvme_props, dict):
                            cw = (nvme_props.get("SmartCriticalWarning") or {}).get("data")
                            if cw:
                                health = "Unhealthy"
                                perf_pct = min(perf_pct, 70)
                            t_raw = (nvme_props.get("SmartTemperature") or {}).get("data")
                            if isinstance(t_raw, (int, float)) and 200 < t_raw < 400:
                                temp_c = int(round(t_raw - 273.15))
                            poh = (nvme_props.get("SmartPowerOnHours") or {}).get("data")
                            if power_hours is None and isinstance(poh, (int, float)) and poh >= 0:
                                power_hours = int(poh)
                            rc3, a_out, _ = run_cmd(
                                [
                                    busctl_exe, "--json=short", "call",
                                    "org.freedesktop.UDisks2", drive_path,
                                    "org.freedesktop.UDisks2.NVMe.Controller",
                                    "SmartGetAttributes", "a{sv}", "0",
                                ],
                                timeout=8,
                            )
                            if rc3 == 0 and a_out:
                                try:
                                    attrs = (json.loads(a_out).get("data") or [{}])[0]
                                    if isinstance(attrs, dict):
                                        tdw = (attrs.get("total_data_written") or {}).get("data")
                                        if tbw_gb is None and isinstance(tdw, (int, float)) and tdw >= 0:
                                            tbw_gb = round(float(tdw) / (1024 ** 3), 1)
                                        pu = (attrs.get("percent_used") or {}).get("data")
                                        if life_pct is None and isinstance(pu, (int, float)):
                                            life_pct = max(0, min(100, 100 - int(pu)))
                                            source = "udisks2"
                                        me = (attrs.get("media_errors") or {}).get("data")
                                        if read_err is None and isinstance(me, (int, float)) and me >= 0:
                                            me_i = int(me)
                                            read_err = me_i
                                            if me_i > 0:
                                                perf_pct = max(10, perf_pct - min(60, me_i * 10))
                                except Exception:
                                    pass
                        elif isinstance(ata_props, dict):
                            if (ata_props.get("SmartFailing") or {}).get("data") is True:
                                health = "Unhealthy"
                                perf_pct = min(perf_pct, 70)
                            t_raw = (ata_props.get("SmartTemperature") or {}).get("data")
                            if temp_c is None and isinstance(t_raw, (int, float)) and 200 < t_raw < 400:
                                temp_c = int(round(t_raw - 273.15))
                            pos = (ata_props.get("SmartPowerOnSeconds") or {}).get("data")
                            if power_hours is None and isinstance(pos, (int, float)) and pos >= 0:
                                power_hours = int(pos // 3600)
                            n_bad = (ata_props.get("SmartNumBadSectors") or {}).get("data")
                            rc3, a_out, _ = run_cmd(
                                [
                                    busctl_exe, "--json=short", "call",
                                    "org.freedesktop.UDisks2", drive_path,
                                    "org.freedesktop.UDisks2.Drive.Ata",
                                    "SmartGetAttributes", "a{sv}", "0",
                                ],
                                timeout=8,
                            )
                            table: list[Any] = []
                            if rc3 == 0 and a_out:
                                try:
                                    parsed = (json.loads(a_out).get("data") or [[]])[0]
                                    if isinstance(parsed, list):
                                        table = parsed
                                except Exception:
                                    pass
                            bad = 0
                            has_bad_attr = False
                            for row in table:
                                if not isinstance(row, list) or len(row) < 7:
                                    continue
                                aid, _, _, a_val, _, _, a_pretty = row[:7]
                                if aid in (5, 197, 198) and isinstance(a_pretty, (int, float)):
                                    has_bad_attr = True
                                    bad += max(0, int(a_pretty))
                            if life_pct is None and media != "HDD":
                                for row in table:
                                    if not isinstance(row, list) or len(row) < 7:
                                        continue
                                    aid, _, _, a_val, _, _, a_pretty = row[:7]
                                    if aid in (202, 231, 177, 233) and isinstance(a_val, int):
                                        if aid == 202 and isinstance(a_pretty, (int, float)) and 0 <= int(a_pretty) <= 100:
                                            life_pct = max(0, min(100, 100 - int(a_pretty)))
                                        else:
                                            life_pct = max(0, min(100, a_val))
                                        source = "udisks2"
                                        break
                            if life_pct is None and table:
                                life_pct = max(0, 100 - min(100, bad * 5))
                                perf_pct = max(20, 100 - min(80, bad * 4))
                                source = "udisks2"
                            if read_err is None:
                                if has_bad_attr:
                                    read_err = bad
                                elif isinstance(n_bad, (int, float)) and n_bad >= 0:
                                    read_err = int(n_bad)

                drives.append({
                    "name": str(dev.get("model") or f"/dev/{name}").strip(),
                    "bus": tran or "SATA",
                    "media": media,
                    "health": health,
                    "size_gb": size_gb,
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
    return {"drives": drives, "is_admin": is_root, "has_smartctl": bool(smartctl_exe)}


def get_storage_health() -> dict[str, Any]:
    return get_cached("storage_health", 45.0, _get_storage_health_uncached)


def execute_network_repair_job(job_id: str) -> None:
    append_job_log(job_id, "--- Flushing DNS cache ---")
    _flush_dns_cache(job_id, timeout=15)
    uuid, con = _get_active_nm_connection_info()
    if uuid:
        append_job_log(job_id, f"\n--- Reconnecting {con} ---")
        down_cmd = ["nmcli", "con", "down", "uuid", uuid]
        up_cmd = ["nmcli", "con", "up", "uuid", uuid]
        rc_down = run_cmd_streaming(job_id, down_cmd, timeout=15)
        if rc_down != 0:
            run_cmd_streaming(job_id, ["pkexec"] + down_cmd, timeout=60)
        rc = run_cmd_streaming(job_id, up_cmd, timeout=25)
        if rc != 0:
            append_job_log(job_id, "Retrying reconnect with administrator prompt (pkexec)...")
            rc = run_cmd_streaming(job_id, ["pkexec"] + up_cmd, timeout=60)
        finish_job(job_id, "done" if rc == 0 else "error")
    else:
        append_job_log(job_id, "DNS step finished (no active NetworkManager connection found).")
        finish_job(job_id, "done")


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
    append_job_log(job_id, "--- Flushing DNS cache ---")
    _flush_dns_cache(job_id, timeout=20)
    append_job_log(job_id, "\n--- Checking DNS latency ---")
    cf = _ping_ms("1.1.1.1")
    gg = _ping_ms("8.8.8.8")
    append_job_log(job_id, f"Cloudflare (1.1.1.1): {f'{cf} ms' if cf is not None else 'timeout'}")
    append_job_log(job_id, f"Google (8.8.8.8):     {f'{gg} ms' if gg is not None else 'timeout'}")
    if cf is not None and gg is not None:
        best = "Cloudflare (1.1.1.1)" if cf <= gg else "Google (8.8.8.8)"
        append_job_log(job_id, f"Recommended fastest DNS: {best}")
    append_job_log(job_id, "\nInternet optimization finished.")
    finish_job(job_id, "done")


def execute_gamemode_job(job_id: str, power_profile: bool, trim_ram: bool, flush_dns: bool, close_pids: list[int]) -> None:
    if close_pids:
        append_job_log(job_id, "--- Closing selected background apps ---")
        ok, _, msg = force_stop_processes(close_pids, force=True, label="selected apps")
        append_job_log(job_id, msg)
    if power_profile:
        append_job_log(job_id, "\n--- Switching to Performance power profile ---")
        if shutil.which("tuned-adm"):
            rc = run_cmd_streaming(job_id, ["tuned-adm", "profile", "throughput-performance-bazzite"], timeout=20)
            if rc != 0:
                rc = run_cmd_streaming(job_id, ["tuned-adm", "profile", "throughput-performance"], timeout=20)
            if rc != 0:
                rc = run_cmd_streaming(job_id, ["pkexec", "tuned-adm", "profile", "throughput-performance-bazzite"], timeout=60)
            if rc != 0:
                run_cmd_streaming(job_id, ["pkexec", "tuned-adm", "profile", "throughput-performance"], timeout=60)
        elif shutil.which("powerprofilesctl"):
            run_cmd_streaming(job_id, ["powerprofilesctl", "set", "performance"], timeout=20)
        else:
            append_job_log(job_id, "Power profile switch skipped (tuned-adm / powerprofilesctl not installed).")
        with _cache_lock:
            _static_cache.pop("power_profile", None)
    if flush_dns:
        append_job_log(job_id, "\n--- Flushing DNS cache ---")
        _flush_dns_cache(job_id, timeout=15)
    if trim_ram:
        append_job_log(job_id, "\n--- Trimming RAM page cache ---")
        run_cmd_streaming(job_id, ["pkexec", "sh", "-c", "sync && echo 3 > /proc/sys/vm/drop_caches"], timeout=60)
    append_job_log(job_id, "\nGame Mode boost complete. Have fun!")
    finish_job(job_id, "done")


def _allowed_storage_roots() -> list[Path]:
    roots = [HOME]
    media_root = Path("/run/media") / os.environ.get("USER", HOME.name)
    if media_root.is_dir():
        for entry in media_root.iterdir():
            if entry.is_dir() and not entry.is_symlink():
                roots.append(entry.resolve())
    return roots


def _is_safe_storage_path(p: Path, allow_root: bool = False) -> bool:
    try:
        resolved = p.resolve()
    except OSError:
        return False
    low = str(resolved).lower()
    if "digitalzen" in low or "bonjohr-optimizer" in low:
        return False
    roots = _allowed_storage_roots()
    if allow_root and resolved in roots:
        return True
    if resolved == HOME:
        return False
    if resolved.name.lower() in _SAFE_DIR_DENYLIST and resolved.parent == HOME:
        return False
    return any(r in resolved.parents for r in roots)


def analyze_storage(target_str: str = "") -> dict[str, Any]:
    target = Path(target_str).resolve() if target_str else HOME
    if not target.is_dir() or not _is_safe_storage_path(target, allow_root=True):
        target = HOME
    folders: list[dict[str, Any]] = []
    files: list[dict[str, Any]] = []
    try:
        for entry in target.iterdir():
            if entry.is_symlink():
                continue
            low = entry.name.lower()
            if "digitalzen" in low:
                continue
            try:
                if entry.is_dir():
                    sz = dir_size(entry)
                    folders.append({"name": entry.name, "path": str(entry), "size_bytes": sz, "size_human": format_bytes(sz), "kind": "folder", "safe_delete": _is_safe_storage_path(entry)})
                elif entry.is_file():
                    st = entry.stat()
                    files.append({"name": entry.name, "path": str(entry), "size_bytes": st.st_size, "size_human": format_bytes(st.st_size), "kind": "file", "safe_delete": _is_safe_storage_path(entry)})
            except OSError:
                continue
    except OSError:
        pass
    folders.sort(key=lambda x: x["size_bytes"], reverse=True)
    files.sort(key=lambda x: x["size_bytes"], reverse=True)
    roots_out = [{"label": "Home" if r == HOME else r.name, "path": str(r)} for r in _allowed_storage_roots()]
    parent = str(target.parent) if _is_safe_storage_path(target.parent, allow_root=True) and target.parent != target else ""
    return {
        "path": str(target),
        "parent": parent,
        "roots": roots_out,
        "folders": folders[:25],
        "files": files[:25],
    }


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


def _read_net_totals_linux() -> tuple[int, int]:
    rx_total = 0
    tx_total = 0
    try:
        with open("/proc/net/dev", "r", encoding="utf-8", errors="replace") as fh:
            for line in fh.readlines()[2:]:
                if ":" not in line:
                    continue
                iface, rest = line.split(":", 1)
                iface = iface.strip()
                if iface == "lo" or iface.startswith(("docker", "veth", "virbr", "br-")):
                    continue
                cols = rest.split()
                if len(cols) >= 9:
                    rx_total += int(cols[0])
                    tx_total += int(cols[8])
    except (OSError, ValueError):
        pass
    return rx_total, tx_total


def _read_active_net_apps_linux() -> list[dict[str, Any]]:
    rc, out, _ = run_cmd(["ss", "-tunp", "state", "established"], timeout=4)
    if rc != 0 or not out:
        return []
    groups: dict[tuple[str, int], dict[str, Any]] = {}
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 5:
            continue
        remote = parts[4]
        if remote.startswith(("127.", "[::1]", "::1:", "localhost")):
            continue
        m = re.search(r'\("([^"]+)",pid=(\d+)', line)
        if not m:
            continue
        raw_name = m.group(1)
        pid = int(m.group(2))
        cmd = _read_proc_cmdline(pid)
        if "digitalzen" in raw_name.lower() or "digitalzen" in cmd.lower():
            continue
        display = _classify_app_name(raw_name, cmd, is_owned=True) or raw_name
        key = (display, pid)
        g = groups.get(key)
        if not g:
            groups[key] = {"name": display, "pid": pid, "connections": 1, "remote_sample": remote}
        else:
            g["connections"] += 1
    # Merge by app display name so multi-process apps appear once
    merged: dict[str, dict[str, Any]] = {}
    for g in groups.values():
        nm = g["name"]
        m = merged.get(nm)
        if not m:
            merged[nm] = dict(g)
        else:
            m["connections"] += g["connections"]
    res = list(merged.values())
    res.sort(key=lambda x: (-x["connections"], x["name"].lower()))
    return res[:20]


def get_live_network_info() -> dict[str, Any]:
    global _prev_net_sample, _last_net_speed
    now = time.monotonic()
    rx, tx = _read_net_totals_linux()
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
    apps = get_cached("live_net_apps", 2.0, _read_active_net_apps_linux)
    return {
        **speed,
        "total_rx_bytes": rx,
        "total_tx_bytes": tx,
        "apps": apps,
    }


def _parse_systemd_duration(val: str) -> float:
    total = 0.0
    for num, unit in re.findall(r"([\d.]+)\s*(min|ms|h|s)", val or ""):
        v = float(num)
        if unit == "h":
            total += v * 3600.0
        elif unit == "min":
            total += v * 60.0
        elif unit == "ms":
            total += v / 1000.0
        else:
            total += v
    return round(total, 2)


def _fmt_duration(sec: float) -> str:
    if sec >= 60:
        m = int(sec // 60)
        s = sec - m * 60
        return f"{m}m {s:.1f}s"
    if sec < 1.0:
        return f"{int(round(sec * 1000))} ms"
    return f"{sec:.2f}s"


def _get_boot_time_uncached() -> dict[str, Any]:
    breakdown: dict[str, float] = {}
    total_sec = 0.0
    summary = "Boot time unavailable."
    if shutil.which("systemd-analyze"):
        rc, out, _ = run_cmd(["systemd-analyze"], timeout=6)
        if rc == 0 and out:
            first = out.splitlines()[0].strip()
            summary = first
            for m in re.finditer(r"((?:\d+min\s*)?[\d.]+(?:ms|s))\s*\(([^)]+)\)", first):
                breakdown[m.group(2).strip().lower()] = _parse_systemd_duration(m.group(1))
            mt = re.search(r"=\s*((?:\d+min\s*)?[\d.]+(?:ms|s))", first)
            if mt:
                total_sec = _parse_systemd_duration(mt.group(1))
    slow_services: list[dict[str, Any]] = []
    if shutil.which("systemd-analyze"):
        rc2, out2, _ = run_cmd(["systemd-analyze", "blame", "--no-pager"], timeout=8)
        if rc2 == 0 and out2:
            for line in out2.splitlines()[:8]:
                m = re.match(r"^\s*((?:\d+min\s*)?[\d.]+(?:ms|s))\s+(\S+)", line)
                if not m:
                    continue
                dur = _parse_systemd_duration(m.group(1))
                impact = "high" if dur >= 3.0 else ("medium" if dur >= 1.0 else "low")
                slow_services.append({
                    "name": m.group(2),
                    "duration_sec": dur,
                    "duration_human": _fmt_duration(dur),
                    "impact": impact,
                })
    return {
        "total_sec": total_sec,
        "total_human": _fmt_duration(total_sec) if total_sec > 0 else "—",
        "summary": summary,
        "breakdown": [
            {"label": k.title(), "sec": v, "human": _fmt_duration(v)}
            for k, v in breakdown.items()
        ],
        "slow_services": slow_services,
    }


def get_boot_time_info() -> dict[str, Any]:
    return get_cached("boot_time_info", 60.0, _get_boot_time_uncached)


def scan_downloads_and_dupes() -> dict[str, Any]:
    dl = HOME / "Downloads"
    installer_exts = {".appimage", ".rpm", ".deb", ".exe", ".msi", ".zip", ".iso", ".xz", ".gz", ".tar", ".7z"}
    installers: list[dict[str, Any]] = []
    by_size: dict[int, list[Path]] = {}
    if dl.is_dir():
        for entry in dl.iterdir():
            if not entry.is_file() or entry.is_symlink():
                continue
            low = entry.name.lower()
            if "digitalzen" in low or "bonjohr" in low:
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            if entry.suffix.lower() in installer_exts or low.endswith((".tar.gz", ".tar.xz")):
                installers.append({
                    "name": entry.name,
                    "path": str(entry),
                    "size_bytes": st.st_size,
                    "size_human": format_bytes(st.st_size),
                    "mtime": int(st.st_mtime),
                })
            if st.st_size >= 1024:  # ignore tiny files
                by_size.setdefault(st.st_size, []).append(entry)

    duplicates: list[dict[str, Any]] = []
    for sz, paths in by_size.items():
        if len(paths) < 2:
            continue
        by_hash: dict[str, list[dict[str, Any]]] = {}
        for p in paths:
            try:
                digest = _file_sha256(p)
                st = p.stat()
                by_hash.setdefault(digest, []).append({
                    "name": p.name,
                    "path": str(p),
                    "mtime": int(st.st_mtime),
                    "is_image": p.suffix.lower() in _IMAGE_PREVIEW_EXTS,
                })
            except OSError:
                continue
        for digest, group in by_hash.items():
            if len(group) >= 2:
                group.sort(key=lambda x: x["mtime"])
                duplicates.append({
                    "hash": digest[:12],
                    "size_bytes": sz,
                    "size_human": format_bytes(sz),
                    "reclaimable_bytes": sz * (len(group) - 1),
                    "reclaimable_human": format_bytes(sz * (len(group) - 1)),
                    "files": group,
                })

    installers.sort(key=lambda x: x["size_bytes"], reverse=True)
    duplicates.sort(key=lambda x: x["reclaimable_bytes"], reverse=True)
    return {
        "downloads_dir": str(dl),
        "installers": installers,
        "duplicates": duplicates,
        "installer_total_human": format_bytes(sum(i["size_bytes"] for i in installers)),
        "duplicate_total_human": format_bytes(sum(d["reclaimable_bytes"] for d in duplicates)),
    }


def delete_storage_paths(paths: list[str], permanent: bool = False) -> tuple[int, int, list[str]]:
    freed = 0
    removed = 0
    errors: list[str] = []
    has_gio = shutil.which("gio") is not None
    for raw in paths:
        p = Path(str(raw))
        if not p.exists() and not p.is_symlink():
            continue
        if not _is_safe_storage_path(p, allow_root=False):
            errors.append(f"Skipped protected path: {p}")
            continue
        try:
            sz = dir_size(p) if not p.is_symlink() else 0
            if not permanent and has_gio:
                rc, _, err = run_cmd(["gio", "trash", str(p)], timeout=15)
                if rc != 0:
                    errors.append(f"Could not trash {p.name}: {err}")
                    continue
            else:
                if p.is_symlink() or p.is_file():
                    p.unlink(missing_ok=True)
                elif p.is_dir():
                    shutil.rmtree(p)
            freed += sz
            removed += 1
        except OSError as exc:
            errors.append(f"Failed {p.name}: {exc}")
    return removed, freed, errors


def scan_orphan_leftovers() -> list[dict[str, Any]]:
    var_app = HOME / ".var" / "app"
    if not var_app.is_dir():
        return []
    installed_ids: set[str] = set()
    rc, out, _ = run_cmd(["flatpak", "list", "--columns=application"], timeout=15)
    if rc == 0 and out:
        installed_ids = {line.strip().lower() for line in out.splitlines() if line.strip()}
    if not installed_ids:
        return []
    orphans: list[dict[str, Any]] = []
    for entry in sorted(var_app.iterdir()):
        if not entry.is_dir() or entry.is_symlink():
            continue
        eid = entry.name
        low = eid.lower()
        if low in installed_ids or low == "com.google.chrome":
            continue
        if "digitalzen" in low or "bonjohr" in low:
            continue
        sz = dir_size(entry)
        orphans.append({"id": eid, "path": str(entry), "size_bytes": sz, "size_human": format_bytes(sz)})
    orphans.sort(key=lambda x: x["size_bytes"], reverse=True)
    return orphans


def _relaunch_app(server: Any = None, delay: float = 0.35) -> None:
    def _worker() -> None:
        if delay > 0:
            time.sleep(delay)
        launcher = str((BASE_DIR / "launch.sh").resolve())
        old_pid = str(os.getpid())
        # Spawn detached restart helper BEFORE closing windows so trap cleanup cannot kill it;
        # wait for this process PID to exit to avoid restart races.
        subprocess.Popen(
            [
                "bash", "-c",
                'for _ in $(seq 1 40); do kill -0 "$2" 2>/dev/null || break; sleep 0.1; done; exec "$1" --restart',
                "_", launcher, old_pid,
            ],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=os.environ.copy(),
        )
        time.sleep(0.15)
        _discord_rpc.close()
        _stop_tray_helper()
        _close_app_windows()
        if server is not None:
            server.shutdown()
    threading.Thread(target=_worker, daemon=True).start()


def execute_self_update_job(job_id: str) -> None:
    append_job_log(job_id, "Pulling latest Bonjohr Optimizer updates from GitHub...")
    rc = run_cmd_streaming(job_id, ["git", "-C", str(BASE_DIR), "pull", "--ff-only"], timeout=60)
    if rc == 0:
        with _jobs_lock:
            logs_text = "\n".join(_jobs.get(job_id, {}).get("logs", []))
        if "already up to date" in logs_text.lower():
            append_job_log(job_id, "\nAlready up to date — no relaunch needed.")
            finish_job(job_id, "done", {"restarting": False, "up_to_date": True})
            return
        append_job_log(job_id, "\nUpdate complete! Relaunching Bonjohr Optimizer...")
        finish_job(job_id, "done", {"restarting": True, "up_to_date": False})
        def relaunch() -> None:
            time.sleep(1.0)
            launcher = str((BASE_DIR / "launch.sh").resolve())
            # Spawn detached restart helper BEFORE closing windows so trap cleanup cannot kill it
            subprocess.Popen(
                ["bash", "-c", 'sleep 1.0; exec "$1" --restart', "_", launcher],
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=os.environ.copy(),
            )
            time.sleep(0.2)
            _stop_tray_helper()
            _close_app_windows()
        threading.Thread(target=relaunch, daemon=True).start()
    else:
        append_job_log(job_id, "\nUpdate failed — check Activity Log.")
        finish_job(job_id, "error", {"exit_code": rc})


def find_app_window_id() -> str | None:
    env = os.environ.copy()
    env.setdefault("DISPLAY", ":0")
    rc, out, _ = run_cmd(["wmctrl", "-lx"], timeout=4, env=env)
    if rc == 0 and out:
        for line in out.splitlines():
            if _WINDOW_CLASS in line.lower():
                parts = line.split()
                if parts:
                    return parts[0]
    return None


def _open_x11():
    lib_path = ctypes.util.find_library("X11")
    if not lib_path:
        return None, None
    x11 = ctypes.CDLL(lib_path)
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    x11.XDefaultRootWindow.restype = ctypes.c_ulong
    x11.XQueryPointer.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_uint),
    ]
    x11.XGetGeometry.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint),
        ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint),
    ]
    x11.XTranslateCoordinates.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
        ctypes.c_int, ctypes.c_int,
        ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_ulong),
    ]
    x11.XMoveWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int]
    x11.XMoveResizeWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
    x11.XFlush.argtypes = [ctypes.c_void_p]
    display_name = os.environ.get("DISPLAY", ":0").encode("utf-8")
    dpy = x11.XOpenDisplay(display_name)
    if not dpy:
        return None, None
    return x11, dpy


def _query_pointer_and_geom(x11, dpy, wid: int) -> tuple[int, int, int, int, int, int]:
    root = x11.XDefaultRootWindow(dpy)
    root_ret = ctypes.c_ulong()
    child_ret = ctypes.c_ulong()
    rx, ry, wx, wy = ctypes.c_int(), ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
    mask = ctypes.c_uint()
    x11.XQueryPointer(dpy, root, ctypes.byref(root_ret), ctypes.byref(child_ret), ctypes.byref(rx), ctypes.byref(ry), ctypes.byref(wx), ctypes.byref(wy), ctypes.byref(mask))

    gx, gy = ctypes.c_int(), ctypes.c_int()
    gw, gh, bw, depth = ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint()
    x11.XGetGeometry(dpy, wid, ctypes.byref(root_ret), ctypes.byref(gx), ctypes.byref(gy), ctypes.byref(gw), ctypes.byref(gh), ctypes.byref(bw), ctypes.byref(depth))

    ax, ay = ctypes.c_int(), ctypes.c_int()
    x11.XTranslateCoordinates(dpy, wid, root, 0, 0, ctypes.byref(ax), ctypes.byref(ay), ctypes.byref(child_ret))
    return rx.value, ry.value, ax.value, ay.value, gw.value, gh.value


def window_drag_start(mode: str = "move") -> tuple[bool, str]:
    global _drag_state
    wid_hex = find_app_window_id()
    if not wid_hex:
        return False, "App window not found."
    # Close any prior held display connection first
    window_drag_end()
    x11, dpy = _open_x11()
    if not dpy:
        return False, "Cannot connect to X11 display."
    wid = int(wid_hex, 16)
    rx, ry, wx, wy, ww, wh = _query_pointer_and_geom(x11, dpy, wid)
    with _drag_lock:
        _drag_state = {
            "x11": x11,
            "dpy": dpy,
            "wid": wid,
            "mode": mode,
            "rx": rx,
            "ry": ry,
            "wx": wx,
            "wy": wy,
            "ww": ww,
            "wh": wh,
        }
    return True, "ok"


def window_drag_step() -> tuple[bool, str]:
    with _drag_lock:
        st = _drag_state
        if not st or not st.get("dpy"):
            return False, "No active drag."
        x11, dpy = st["x11"], st["dpy"]
        root = x11.XDefaultRootWindow(dpy)
        root_ret, child_ret = ctypes.c_ulong(), ctypes.c_ulong()
        rx, ry, wx, wy = ctypes.c_int(), ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
        mask = ctypes.c_uint()
        x11.XQueryPointer(dpy, root, ctypes.byref(root_ret), ctypes.byref(child_ret), ctypes.byref(rx), ctypes.byref(ry), ctypes.byref(wx), ctypes.byref(wy), ctypes.byref(mask))
        dx = rx.value - st["rx"]
        dy = ry.value - st["ry"]
        if st["mode"] == "resize_br":
            nw = max(780, st["ww"] + dx)
            nh = max(520, st["wh"] + dy)
            x11.XMoveResizeWindow(dpy, st["wid"], st["wx"], st["wy"], nw, nh)
        else:
            x11.XMoveWindow(dpy, st["wid"], st["wx"] + dx, st["wy"] + dy)
        x11.XFlush(dpy)
    return True, "ok"


def window_drag_end() -> None:
    global _drag_state
    with _drag_lock:
        st = _drag_state
        _drag_state = None
    if st and st.get("dpy"):
        try:
            st["x11"].XCloseDisplay(st["dpy"])
        except Exception:
            pass


def window_control(action: str, mode: str = "move") -> tuple[bool, str]:
    wid = find_app_window_id()
    if not wid:
        return False, "App window not found (requires XWayland launch)."
    env = os.environ.copy()
    env.setdefault("DISPLAY", ":0")
    if action == "minimize":
        rc, _, err = run_cmd(["xdotool", "windowminimize", str(int(wid, 16))], timeout=4, env=env)
        return rc == 0, err or "ok"
    if action == "toggle_maximize":
        rc, _, err = run_cmd(["wmctrl", "-i", "-r", wid, "-b", "toggle,maximized_vert,maximized_horz"], timeout=4, env=env)
        return rc == 0, err or "ok"
    if action == "drag_start":
        return window_drag_start(mode)
    if action == "drag_step":
        return window_drag_step()
    if action == "drag_end":
        window_drag_end()
        return True, "ok"
    return False, "Unknown window action"


def execute_power_profile_job(job_id: str, profile: str) -> None:
    if not shutil.which("tuned-adm"):
        append_job_log(job_id, "ERROR: tuned-adm is not installed on this system.")
        finish_job(job_id, "error")
        return
    rc = run_cmd_streaming(job_id, ["tuned-adm", "profile", profile], timeout=20)
    if rc != 0:
        append_job_log(job_id, "Retrying with administrator prompt (pkexec)...")
        rc = run_cmd_streaming(job_id, ["pkexec", "tuned-adm", "profile", profile], timeout=60)
    if rc == 0:
        with _cache_lock:
            _static_cache.pop("power_profile", None)
        active = get_active_power_profile()
        append_job_log(job_id, f"\nActive power profile is now: {active}")
        finish_job(job_id, "done", {"profile": active})
    else:
        finish_job(job_id, "error", {"exit_code": rc})


class BonjohrHandler(BaseHTTPRequestHandler):
    server_version = f"BonjohrOptimizer/{APP_VERSION_LABEL.lstrip('vV')}"

    def log_message(self, fmt: str, *args: Any) -> None:
        return  # keep stdout clean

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
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            token = qs.get("token", [""])[0]
        return secrets.compare_digest(token, AUTH_TOKEN)

    def read_json_body(self) -> dict[str, Any] | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0 or length > 1024 * 64:
                return None
            raw = self.rfile.read(length) if length else b"{}"
            data = json.loads(raw.decode("utf-8"))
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

        if not path.startswith("/api/"):
            self.serve_static(path)
            return

        if not self.check_token():
            self.send_json({"error": "Forbidden"}, status=403)
            return

        if path == "/api/stats":
            stats = get_stats()
            _discord_rpc.update_stats(stats["cpu_pct"], stats["memory"]["used_pct"])
            auto_job_id = _app_settings.maybe_trigger_auto_ram_trim(stats["memory"]["used_pct"])
            stats["auto_trim_job_id"] = auto_job_id
            stats["auto_trim_ts"] = _app_settings.get()["last_auto_trim_ts"]
            self.send_json(stats)
        elif path == "/api/discord/status":
            self.send_json(_discord_rpc.status())
        elif path == "/api/processes":
            self.send_json(get_task_manager())
        elif path == "/api/startup":
            self.send_json({"items": list_startup_apps(), "self_enabled": is_self_autostart_enabled()})
        elif path == "/api/startup/available":
            self.send_json({"apps": list_available_launchers()})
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
        elif path == "/api/settings/app":
            self.send_json(_app_settings.get())
        elif path == "/api/app/update-check":
            self.send_json(_app_settings.check_program_update())
        elif path == "/api/network/dns-status":
            self.send_json(get_dns_status())
        elif path == "/api/vpn/status":
            self.send_json(get_vpn_status())
        elif path == "/api/vpn/vpngate":
            qs = urllib.parse.parse_qs(parsed.query)
            refresh = qs.get("refresh", ["0"])[0] == "1"
            self.send_json(get_vpngate_servers(refresh=refresh))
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
        elif path == "/api/health/export":
            stats = get_stats()
            snapshot = {
                "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "app": f"Bonjohr Optimizer {APP_VERSION_LABEL}",
                "platform": "linux",
                "system": stats.get("system"),
                "memory": stats.get("memory"),
                "gpu": stats.get("gpu"),
                "disks": stats.get("disks"),
                "health": get_health(),
                "power_profile": get_active_power_profile(),
                "startup_apps": list_startup_apps(),
                "installed_apps": list_installed_apps(),
            }
            self.send_json(snapshot)
        elif path == "/api/health":
            hdata = get_health()
            hdata["bazzite_checks"] = get_cached("bazzite_checks", 30.0, _read_bazzite_checks)
            self.send_json(hdata)
        elif path == "/api/boost/log":
            self.send_json({"items": _read_boost_log(40)})
        elif path == "/api/benchmark/snapshot":
            qs = urllib.parse.parse_qs(parsed.query)
            save = qs.get("save", ["0"])[0] == "1"
            self.send_json(_take_benchmark_snapshot(save=save))
        elif path == "/api/health/alerts":
            self.send_json({"alerts": _get_health_alerts()})
        elif path == "/api/cleanup/scan":
            self.send_json({"items": scan_cleanup()})
        elif path == "/api/apps":
            self.send_json(list_installed_apps())
        elif path == "/api/apps/essentials":
            self.send_json({"items": get_essential_apps()})
        elif path == "/api/updates/check":
            self.send_json(check_updates())
        elif path == "/api/tweaks":
            health = get_health()
            self.send_json(
                {
                    "active_profile": get_cached("power_profile", 3.0, get_active_power_profile),
                    "profiles": ALLOWED_POWER_PROFILES,
                    "secure_boot": health["secure_boot"],
                    "ublue_mok_enrolled": health["ublue_mok_enrolled"],
                    "swappiness": health["swappiness"],
                    "dirty_ratio": health["dirty_ratio"],
                    "vfs_cache_pressure": health["vfs_cache_pressure"],
                    "thp": health["thp"],
                }
            )
        elif path.startswith("/api/jobs/"):
            job_id = path.split("/api/jobs/", 1)[1]
            with _jobs_lock:
                job = _jobs.get(job_id)
                if not job:
                    self.send_json({"error": "Job not found"}, status=404)
                    return
                self.send_json(dict(job))
        else:
            self.send_json({"error": "Not found"}, status=404)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if not self.check_token():
            self.send_json({"error": "Forbidden"}, status=403)
            return

        body = self.read_json_body()
        if body is None:
            self.send_json({"error": "Invalid JSON body"}, status=400)
            return

        if path == "/api/cleanup/run":
            targets = body.get("targets", [])
            if not isinstance(targets, list) or not targets:
                self.send_json({"error": "Select at least one cleanup target."}, status=400)
                return
            clean_targets = [t for t in targets if isinstance(t, str) and t in ALLOWED_CLEANUP_TARGETS]
            if len(clean_targets) != len(targets):
                self.send_json({"error": "Invalid cleanup target requested."}, status=400)
                return
            job_id = create_job("Temp & Cache Cleanup", f"clean {', '.join(clean_targets)}")
            threading.Thread(target=execute_cleanup_job, args=(job_id, clean_targets), daemon=True).start()
            self.send_json({"job_id": job_id})

        elif path == "/api/apps/leftovers":
            manager = str(body.get("manager", ""))
            app_id = str(body.get("id", ""))
            app_name = str(body.get("name", ""))
            if manager not in ("flatpak", "brew") or not app_id or _is_excluded_app(app_name, app_id):
                self.send_json({"error": "Invalid package identifier."}, status=400)
                return
            items = scan_app_leftovers(manager, app_id, app_name)
            total = sum(i["size_bytes"] for i in items)
            self.send_json({"items": items, "total_bytes": total, "total_human": format_bytes(total)})

        elif path == "/api/apps/remove":
            manager = body.get("manager", "")
            app_id = body.get("id", "")
            deep = bool(body.get("deep", False))
            leftover_paths = body.get("leftover_paths", [])
            if not isinstance(leftover_paths, list):
                leftover_paths = []
            if manager not in ("flatpak", "brew") or not isinstance(app_id, str) or not re.fullmatch(r"[A-Za-z0-9._+\-@/:]+", app_id):
                self.send_json({"error": "Invalid package identifier."}, status=400)
                return
            installed = list_installed_apps()
            match = next((x for x in installed[manager] if x["id"] == app_id), None)
            if not match:
                self.send_json({"error": "Package is not in the installed list."}, status=404)
                return
            preview = (
                f"flatpak uninstall -y {'--delete-data ' if deep else ''}{app_id}"
                if manager == "flatpak"
                else f"brew uninstall {app_id}" + (" + clean leftovers" if deep else "")
            )
            job_id = create_job(f"{'Deep ' if deep else ''}Remove {match['name']}", preview)
            threading.Thread(
                target=execute_app_remove_job,
                args=(job_id, manager, app_id, match["name"], match.get("scope", "system"), deep, [str(x) for x in leftover_paths]),
                daemon=True,
            ).start()
            self.send_json({"job_id": job_id})

        elif path == "/api/updates/single":
            mgr = str(body.get("manager", "flatpak"))
            app_id = str(body.get("id", "")).strip()
            app_name = str(body.get("name", app_id)).strip()
            if mgr not in ("flatpak", "brew", "system") or (mgr != "system" and not re.fullmatch(r"[A-Za-z0-9._+\-@/:]+", app_id)):
                self.send_json({"error": "Invalid package identifier."}, status=400)
                return
            previews = {
                "flatpak": f"flatpak update -y {app_id}",
                "brew": f"brew upgrade {app_id}",
                "system": "rpm-ostree upgrade",
            }
            job_id = create_job(f"Update {app_name or app_id}", previews[mgr])
            threading.Thread(target=execute_single_update_job, args=(job_id, mgr, app_id, app_name), daemon=True).start()
            self.send_json({"job_id": job_id})

        elif path == "/api/updates/run":
            target = body.get("target", "")
            if target not in ("flatpak", "brew", "system"):
                self.send_json({"error": "Invalid update target."}, status=400)
                return
            previews = {
                "flatpak": "flatpak update -y",
                "brew": "brew update && brew upgrade",
                "system": "rpm-ostree upgrade",
            }
            titles = {
                "flatpak": "Update Flatpak",
                "brew": "Update Homebrew",
                "system": "Update Bazzite OS",
            }
            job_id = create_job(titles[target], previews[target])
            threading.Thread(target=execute_update_job, args=(job_id, target), daemon=True).start()
            self.send_json({"job_id": job_id})

        elif path == "/api/tweaks/power-profile":
            profile = body.get("profile", "")
            if profile not in ALLOWED_POWER_IDS:
                self.send_json({"error": "Profile not allowed."}, status=400)
                return
            job_id = create_job("Switch Power Profile", f"tuned-adm profile {profile}")
            threading.Thread(target=execute_power_profile_job, args=(job_id, profile), daemon=True).start()
            self.send_json({"job_id": job_id})

        elif path == "/api/boost/action":
            action = body.get("action", "")
            if action not in ("drop_caches", "flush_dns", "fstrim"):
                self.send_json({"error": "Invalid boost action."}, status=400)
                return
            previews = {
                "drop_caches": "pkexec sh -c 'sync && echo 3 > /proc/sys/vm/drop_caches'",
                "flush_dns": "resolvectl flush-caches",
                "fstrim": "pkexec fstrim -av",
            }
            titles = {
                "drop_caches": "Memory Cache Trim",
                "flush_dns": "Flush DNS Cache",
                "fstrim": "SSD Trim (fstrim)",
            }
            job_id = create_job(titles[action], previews[action])
            threading.Thread(target=execute_boost_job, args=(job_id, action), daemon=True).start()
            self.send_json({"job_id": job_id})

        elif path == "/api/window/minimize":
            s = _app_settings.get()
            if s.get("close_to_tray") and _start_tray_helper():
                threading.Thread(target=_close_app_windows, daemon=True).start()
                self.send_json({"ok": True, "mode": "tray"})
            else:
                ok, msg = window_control("minimize")
                self.send_json({"ok": ok, "mode": "minimize", "message": msg}, status=200 if ok else 400)

        elif path == "/api/window/toggle-maximize":
            ok, msg = window_control("toggle_maximize")
            self.send_json({"ok": ok, "message": msg}, status=200 if ok else 400)

        elif path == "/api/window/drag-start":
            mode = body.get("mode", "move")
            if mode not in ("move", "resize_br"):
                mode = "move"
            ok, msg = window_control("drag_start", mode=mode)
            self.send_json({"ok": ok, "message": msg}, status=200 if ok else 400)

        elif path == "/api/window/drag-step":
            ok, msg = window_control("drag_step")
            self.send_json({"ok": ok, "message": msg}, status=200 if ok else 400)

        elif path == "/api/window/drag-end":
            window_control("drag_end")
            self.send_json({"ok": True})

        elif path == "/api/discord/config":
            res = _discord_rpc.configure(
                enabled=bool(body.get("enabled", False)),
                client_id=str(body.get("client_id", "")),
                show_stats=bool(body.get("show_stats", True)),
                large_image=str(body.get("large_image", "")),
            )
            self.send_json(res)

        elif path == "/api/discord/activity":
            res = _discord_rpc.set_view(str(body.get("label", "Overview")))
            self.send_json(res)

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
            raw_pid = body.get("pid")
            try:
                pid = int(raw_pid)
            except (TypeError, ValueError):
                self.send_json({"error": "Invalid PID."}, status=400)
                return
            ok, code, msg = force_stop_process(pid, force=force)
            self.send_json({"ok": ok, "pid": pid, "message": msg} if ok else {"error": msg}, status=code)

        elif path == "/api/settings/app":
            try:
                self.send_json(_app_settings.update(body))
            except ValueError as exc:
                self.send_json({"error": str(exc)}, status=400)

        elif path == "/api/settings/autostart":
            enabled = bool(body.get("enabled", False))
            state = set_self_autostart(enabled)
            self.send_json({"ok": True, "enabled": state})

        elif path == "/api/startup/toggle":
            filename = str(body.get("file", ""))
            enabled = bool(body.get("enabled", False))
            fp = _safe_autostart_path(filename)
            if not fp or not fp.is_file():
                self.send_json({"error": "Startup entry not found."}, status=404)
                return
            try:
                raw = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                self.send_json({"error": "Could not read startup entry."}, status=500)
                return
            if _is_excluded_startup_entry(fp, raw):
                self.send_json({"error": "Startup entry not found."}, status=404)
                return
            _update_desktop_enabled(fp, enabled)
            self.send_json({"ok": True, "file": filename, "enabled": enabled, "self_enabled": is_self_autostart_enabled()})

        elif path == "/api/startup/add":
            filename = str(body.get("file", ""))
            available = {a["file"]: a for a in list_available_launchers()}
            match = available.get(filename)
            if not match:
                self.send_json({"error": "Application not found."}, status=404)
                return
            AUTOSTART_DIR.mkdir(parents=True, exist_ok=True)
            dst = _safe_autostart_path(filename)
            if not dst:
                self.send_json({"error": "Invalid filename."}, status=400)
                return
            shutil.copy2(match["source_path"], dst)
            _update_desktop_enabled(dst, True)
            self.send_json({"ok": True, "file": filename, "items": list_startup_apps(), "self_enabled": is_self_autostart_enabled()})

        elif path == "/api/startup/remove":
            filename = str(body.get("file", ""))
            fp = _safe_autostart_path(filename)
            if not fp or not fp.is_file():
                self.send_json({"error": "Startup entry not found."}, status=404)
                return
            try:
                raw = fp.read_text(encoding="utf-8", errors="replace")
            except OSError:
                self.send_json({"error": "Could not read startup entry."}, status=500)
                return
            if _is_excluded_startup_entry(fp, raw):
                self.send_json({"error": "Startup entry not found."}, status=404)
                return
            fp.unlink(missing_ok=True)
            self.send_json({"ok": True, "file": filename, "self_enabled": is_self_autostart_enabled()})

        elif path == "/api/shutdown":
            _stop_tray_helper()
            _discord_rpc.close()
            self.send_json({"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()

        elif path == "/api/window/close":
            s = _app_settings.get()
            if s.get("close_to_tray") and _start_tray_helper():
                threading.Thread(target=_close_app_windows, daemon=True).start()
                self.send_json({"ok": True, "mode": "tray"})
            else:
                _stop_tray_helper()
                _discord_rpc.close()
                self.send_json({"ok": True, "mode": "quit"})
                threading.Thread(target=self.server.shutdown, daemon=True).start()

        elif path == "/api/gamemode/run":
            power_profile = bool(body.get("power_profile", True))
            trim_ram = bool(body.get("trim_ram", True))
            flush_dns = bool(body.get("flush_dns", True))
            raw_pids = body.get("close_pids", [])
            close_pids = []
            if isinstance(raw_pids, list):
                for x in raw_pids:
                    try:
                        close_pids.append(int(x))
                    except (TypeError, ValueError):
                        pass
            job_id = create_job("Game Mode Boost", "gaming profile + RAM trim + flush DNS")
            threading.Thread(target=execute_gamemode_job, args=(job_id, power_profile, trim_ram, flush_dns, close_pids), daemon=True).start()
            self.send_json({"job_id": job_id})

        elif path == "/api/network/dns":
            preset = str(body.get("preset", ""))
            if preset not in ("cloudflare", "google", "quad9", "opendns", "auto"):
                self.send_json({"error": "Invalid DNS preset."}, status=400)
                return
            job_id = create_job(f"Switch DNS ({preset.capitalize()})", f"nmcli con mod ipv4.dns ({preset})")
            threading.Thread(target=execute_dns_switch_job, args=(job_id, preset), daemon=True).start()
            self.send_json({"job_id": job_id})

        elif path == "/api/network/dns-benchmark":
            job_id = create_job("Benchmark & Apply Fastest DNS", "ping 1.1.1.1 / 8.8.8.8 / 9.9.9.9 / 208.67.222.222")
            threading.Thread(target=execute_dns_benchmark_job, args=(job_id,), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/network/stability":
            job_id = create_job("Ping Stability & Packet Loss Test", "ping -c 10 1.1.1.1 & 8.8.8.8")
            threading.Thread(target=execute_ping_stability_job, args=(job_id,), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/network/repair":
            job_id = create_job("Network Reset & Repair", "flush DNS + reconnect active interface")
            threading.Thread(target=execute_network_repair_job, args=(job_id,), daemon=True).start()
            self.send_json({"job_id": job_id})

        elif path == "/api/network/optimize":
            job_id = create_job("Optimize Internet", "resolvectl flush-caches + DNS latency check")
            threading.Thread(target=execute_optimize_internet_job, args=(job_id,), daemon=True).start()
            self.send_json({"job_id": job_id})

        elif path == "/api/vpn/vpngate/connect":
            server_id = str(body.get("id", "")).strip()
            if not re.fullmatch(r"[a-f0-9]{12}", server_id):
                self.send_json({"error": "Invalid server ID."}, status=400)
                return
            job_id = create_job("Connect Free VPN (VPNGate)", f"nmcli openvpn ({server_id})")
            threading.Thread(target=execute_vpngate_connect_job, args=(job_id, server_id), daemon=True).start()
            self.send_json({"job_id": job_id})

        elif path == "/api/vpn/connect":
            mode = str(body.get("mode", "")).strip()
            profile_uuid = str(body.get("uuid", "")).strip()
            cli = str(body.get("cli", "")).strip()
            country = str(body.get("country", "")).strip()
            # Never stored on disk or logged — passed directly into RAM-only ephemeral connect.
            username = str(body.get("username", ""))
            password = str(body.get("password", ""))
            label = cli or "VPN profile"
            job_id = create_job(f"Connect VPN ({label})", f"connect {mode}")
            threading.Thread(
                target=execute_vpn_connect_job,
                args=(job_id, mode, profile_uuid, cli, country, username, password),
                daemon=True,
            ).start()
            self.send_json({"job_id": job_id})

        elif path == "/api/vpn/disconnect":
            cli = str(body.get("cli", "")).strip()
            job_id = create_job("Disconnect VPN", f"disconnect {cli or 'active VPN'}")
            threading.Thread(target=execute_vpn_disconnect_job, args=(job_id, cli), daemon=True).start()
            self.send_json({"job_id": job_id})

        elif path == "/api/vpn/import":
            ok, code, payload = import_vpn_profile(
                str(body.get("name", "")),
                str(body.get("filename", "")),
                str(body.get("content", "")),
            )
            self.send_json(payload, status=code)

        elif path == "/api/vpn/profile/delete":
            ok, code, payload = delete_vpn_profile(str(body.get("uuid", "")).strip())
            self.send_json(payload, status=code)

        elif path == "/api/protection/camera-toggle":
            ok, code, payload = toggle_camera_permission(
                str(body.get("app_id", "")).strip(),
                bool(body.get("allow", False)),
            )
            self.send_json(payload, status=code)

        elif path == "/api/protection/camera-global":
            ok, code, payload = toggle_global_camera(bool(body.get("allow", False)))
            self.send_json(payload, status=code)

        elif path == "/api/protection/mic-toggle":
            ok, code, payload = toggle_mic_permission(
                str(body.get("app_id", "")),
                bool(body.get("allow", False)),
            )
            self.send_json(payload, status=code)

        elif path == "/api/protection/mic-global":
            ok, code, payload = toggle_global_mic(bool(body.get("allow", False)))
            self.send_json(payload, status=code)

        elif path == "/api/storage/analyze":
            self.send_json(analyze_storage(str(body.get("path", ""))))

        elif path == "/api/storage/open":
            target = Path(str(body.get("path", "")))
            if not _is_safe_storage_path(target, allow_root=True):
                self.send_json({"error": "Unsafe path."}, status=403)
                return
            folder = target if target.is_dir() else target.parent
            subprocess.Popen(["xdg-open", str(folder)], start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.send_json({"ok": True})

        elif path == "/api/storage/delete":
            paths = body.get("paths", [])
            permanent = bool(body.get("permanent", False))
            if not isinstance(paths, list) or not paths:
                self.send_json({"error": "No paths selected."}, status=400)
                return
            removed, freed, errors = delete_storage_paths([str(p) for p in paths], permanent=permanent)
            self.send_json({"ok": len(errors) == 0, "removed": removed, "freed_human": format_bytes(freed), "errors": errors})

        elif path == "/api/cleanup/orphans-delete":
            paths = body.get("paths", [])
            if not isinstance(paths, list) or not paths:
                self.send_json({"error": "No orphan folders selected."}, status=400)
                return
            allowed = {i["path"]: i for i in scan_orphan_leftovers()}
            removed = 0
            freed = 0
            for raw in paths:
                match = allowed.get(str(raw))
                if not match:
                    continue
                p = Path(match["path"])
                if p.is_dir() and _is_safe_storage_path(p):
                    shutil.rmtree(p, ignore_errors=True)
                    removed += 1
                    freed += match["size_bytes"]
            self.send_json({"ok": True, "removed": removed, "freed_human": format_bytes(freed)})

        elif path == "/api/app/self-update":
            job_id = create_job("Update Bonjohr Optimizer", "git pull --ff-only")
            threading.Thread(target=execute_self_update_job, args=(job_id,), daemon=True).start()
            self.send_json({"job_id": job_id})

        elif path == "/api/app/restart":
            self.send_json({"ok": True, "restarting": True})
            _relaunch_app(server=self.server)

        elif path == "/api/apps/essentials/install":
            raw_ids = body.get("ids") or []
            if not isinstance(raw_ids, list):
                self.send_json({"error": "Invalid app list."}, status=400)
                return
            ids = [str(x).strip() for x in raw_ids if str(x).strip() in _LINUX_ESSENTIALS_BY_ID]
            if not ids:
                self.send_json({"error": "No valid apps selected."}, status=400)
                return
            job_id = create_job(f"Install {len(ids)} Essential App(s)", f"Install: {', '.join(ids)}")
            threading.Thread(target=execute_essentials_install_job, args=(job_id, ids), daemon=True).start()
            self.send_json({"job_id": job_id})
        else:
            self.send_json({"error": "Not found"}, status=404)


_AUTO_GM_SKIP_STEAM_APPS = {
    "wallpaper_engine", "wallpaper32", "wallpaper64", "soundpad",
    "crosshairx", "lossless scaling", "losslessscaling", "steamworks shared",
    "proton", "steamlinuxruntime",
}
_AUTO_GM_SKIP_EXE = {
    "winedevice.exe", "services.exe", "plugplay.exe", "svchost.exe", "rpcss.exe",
    "explorer.exe", "tabtip.exe", "conhost.exe", "wineboot.exe", "start.exe",
    "steam.exe", "steamwebhelper.exe", "steamservice.exe", "epicgameslauncher.exe",
    "ubisoftconnect.exe", "eadesktop.exe", "battle.net.exe", "galaxyclient.exe",
    "crashhandler.exe", "crashpad_handler.exe", "unitycrashhandler64.exe",
    "wallpaper32.exe", "wallpaper64.exe", "webwallpaper32.exe", "ui32.exe",
}
_AUTO_GM_SKIP_COMM = {
    "steam", "steamwebhelper", "reaper", "pressure-vessel", "bwrap", "pv-adverb",
    "proton", "wineserver", "systemd", "kwin_wayland", "plasmashell", "chrome",
    "bonjohr-optimizer", "python3", "bash", "sh", "zsh",
}
_auto_gm_state: dict[str, Any] = {
    "active": False,
    "app": "",
    "prev_profile": None,
    "miss_count": 0,
}


def _is_perf_power_profile(profile: str) -> bool:
    low = (profile or "").strip().lower()
    return any(k in low for k in ("performance", "gaming", "ultimate", "latency-performance"))


def _detect_running_game() -> str:
    s = _app_settings.get()
    user_skip = {str(x).strip().lower() for x in (s.get("auto_game_skip_apps") or []) if str(x).strip()}
    user_extra = {str(x).strip().lower() for x in (s.get("auto_game_extra_apps") or []) if str(x).strip()}
    try:
        entries = list(os.scandir("/proc"))
    except OSError:
        return ""
    for ent in entries:
        nm = ent.name
        if not nm.isdigit():
            continue
        pid = int(nm)
        comm = _read_proc_comm(pid)
        comm_low = comm.lower()
        if comm_low in user_skip:
            continue
        if user_extra and any(x in comm_low for x in user_extra):
            return comm
        if comm_low in _AUTO_GM_SKIP_COMM:
            continue
        if comm_low in ("gamescope",):
            return "Gamescope"
        cmd = _read_proc_cmdline(pid)
        if not cmd:
            continue
        cmd_low = cmd.lower()
        if "bonjohr" in cmd_low or "digitalzen" in cmd_low:
            continue
        if any(x in cmd_low for x in user_skip):
            continue
        if user_extra and any(x in cmd_low for x in user_extra):
            return comm or "Game"
        if "steamapps/common/" in cmd_low and not any(
            skip in cmd_low for skip in ("steamwebhelper", "crashhandler", "unitycrashhandler", "proton ")
        ):
            m = re.search(r"steamapps/common/([^/]+)", cmd, re.IGNORECASE)
            app_folder = m.group(1) if m else (comm or "Steam Game")
            if app_folder.lower() in _AUTO_GM_SKIP_STEAM_APPS or "wallpaper" in app_folder.lower():
                continue
            return app_folder
        if comm_low in ("wine64-preloader", "wine-preloader") or ".exe" in cmd_low:
            m = re.search(r"([^/\\]+\.exe)", cmd, re.IGNORECASE)
            if m:
                exe = m.group(1)
                if exe.lower() not in _AUTO_GM_SKIP_EXE and "setup" not in exe.lower():
                    return exe[:-4].replace("_", " ").strip() or exe
    return ""


def _set_power_profile_silent(profile: str) -> bool:
    if not profile or profile == "unknown":
        return False
    ok = False
    if shutil.which("tuned-adm"):
        rc, _, _ = run_cmd(["tuned-adm", "profile", profile], timeout=10)
        ok = rc == 0
    elif shutil.which("powerprofilesctl"):
        target = "performance" if _is_perf_power_profile(profile) else ("power-saver" if "saver" in profile.lower() else "balanced")
        rc, _, _ = run_cmd(["powerprofilesctl", "set", target], timeout=10)
        ok = rc == 0
    if ok:
        with _cache_lock:
            _static_cache.pop("power_profile", None)
    return ok


_BOOST_LOG_PATH = APP_CFG_PATH.parent / "boost_log.jsonl"
_APP_LOG_PATH = APP_CFG_PATH.parent / "app.log"
_logger = setup_logger(_APP_LOG_PATH, name="bonjohr.linux")
_boost_log = BoostLog(_BOOST_LOG_PATH, max_entries=200)


def _log_boost_event(kind: str, details: dict[str, Any]) -> None:
    _boost_log.append(kind, details)
    _logger.info("boost_event kind=%s details=%s", kind, details)


def _read_boost_log(limit: int = 40) -> list[dict[str, Any]]:
    return _boost_log.read(limit)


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
                    "title": f"Low disk space on {d.get('mount', '/')}",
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
    try:
        bc = get_cached("bazzite_checks", 30.0, _read_bazzite_checks)
        if bc.get("pipewire_rt") == "disabled":
            alerts.append({
                "level": "warn",
                "code": "pipewire_rt",
                "title": "PipeWire realtime priority disabled",
                "detail": "Audio may crackle under load; verify rtkit is active.",
            })
    except Exception:
        pass
    return alerts


def _toggle_wallpaper_engine(pause: bool) -> None:
    sig = signal.SIGSTOP if pause else signal.SIGCONT
    try:
        for ent in os.scandir("/proc"):
            if not ent.name.isdigit():
                continue
            pid = int(ent.name)
            comm = _read_proc_comm(pid).lower()
            cmd = _read_proc_cmdline(pid).lower()
            if "wallpaper" in comm or "wallpaper_engine" in cmd or "waywallen" in comm:
                try:
                    os.kill(pid, sig)
                except OSError:
                    continue
    except Exception:
        pass


def _read_bazzite_checks() -> dict[str, Any]:
    pw_rt = "unknown"
    rc, out, _ = run_cmd(["journalctl", "--user", "-b", "-u", "pipewire", "--no-pager", "-n", "120"], timeout=4)
    if rc == 0 and out:
        low = out.lower()
        if "realtime scheduling disabled" in low:
            pw_rt = "disabled"
        elif "mod.rt" in low:
            pw_rt = "enabled"
    zram_total_mb = 0
    zram_used_mb = 0
    try:
        for line in Path("/proc/swaps").read_text(encoding="utf-8", errors="ignore").splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 4 and "zram" in parts[0]:
                zram_total_mb += int(parts[2]) // 1024
                zram_used_mb += int(parts[3]) // 1024
    except Exception:
        pass
    shader_mb = round(dir_size(HOME / ".cache" / "nvidia" / "GLCache") / (1024 * 1024), 1) if (HOME / ".cache" / "nvidia" / "GLCache").is_dir() else 0.0
    return {
        "pipewire_rt": pw_rt,
        "zram_total_mb": zram_total_mb,
        "zram_used_mb": zram_used_mb,
        "nvidia_shader_cache_mb": shader_mb,
    }


def _auto_game_mode_tick() -> None:
    if not _app_settings.get().get("auto_game_mode"):
        if _auto_gm_state["active"]:
            # Turned off by user: keep performance/ultimate plan untouched
            prev = _auto_gm_state["prev_profile"]
            _auto_gm_state["active"] = False
            _auto_gm_state["app"] = ""
            _auto_gm_state["prev_profile"] = None
            _auto_gm_state["miss_count"] = 0
            if prev and not _is_perf_power_profile(prev):
                _set_power_profile_silent(prev)
            if _app_settings.get().get("auto_game_pause_wallpaper"):
                _toggle_wallpaper_engine(pause=False)
            _log_boost_event("auto_game_stop", {"reverted_to": prev if (prev and not _is_perf_power_profile(prev)) else "kept"})
        return

    game = _detect_running_game()
    if game:
        _auto_gm_state["miss_count"] = 0
        if not _auto_gm_state["active"]:
            cur = get_active_power_profile()
            _auto_gm_state["active"] = True
            _auto_gm_state["app"] = game
            if _is_perf_power_profile(cur):
                # Already on a performance / ultimate plan: NEVER revert it later
                _auto_gm_state["prev_profile"] = None
            else:
                _auto_gm_state["prev_profile"] = cur
                if not _set_power_profile_silent("throughput-performance-bazzite"):
                    _set_power_profile_silent("throughput-performance")
            if _app_settings.get().get("auto_game_pause_wallpaper"):
                _toggle_wallpaper_engine(pause=True)
            try:
                mem = read_meminfo()
                gpu = read_gpu() or {}
                _log_boost_event("auto_game_start", {
                    "app": game,
                    "prev_profile": _auto_gm_state["prev_profile"] or cur,
                    "kept_perf": _auto_gm_state["prev_profile"] is None,
                    "ram_used_pct": mem.get("used_pct"),
                    "gpu_temp_c": gpu.get("temp_c"),
                })
            except Exception:
                pass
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
            if prev and not _is_perf_power_profile(prev):
                _set_power_profile_silent(prev)
            if _app_settings.get().get("auto_game_pause_wallpaper"):
                _toggle_wallpaper_engine(pause=False)
            _log_boost_event("auto_game_stop", {"reverted_to": prev if (prev and not _is_perf_power_profile(prev)) else "kept"})


def _auto_game_mode_loop() -> None:
    time.sleep(5)
    while True:
        try:
            _auto_game_mode_tick()
        except Exception:
            pass
        time.sleep(10)


def _notify(title: str, body: str) -> None:
    if shutil.which("notify-send"):
        run_cmd(["notify-send", "-a", "Bonjohr Optimizer", title, body], timeout=4)


def main() -> None:
    parser = argparse.ArgumentParser(description="Bonjohr Optimizer server")
    parser.add_argument("--port", type=int, default=0, help="Port on 127.0.0.1 (0 for random free port)")
    parser.add_argument("--boost", action="store_true", help="Run one-shot Game Mode Boost without opening the UI")
    parser.add_argument("--trim-ram", action="store_true", help="Run one-shot RAM cache trim without opening the UI")
    args = parser.parse_args()

    if args.boost:
        jid = create_job("Game Mode Boost (Hotkey)", "gaming profile + RAM trim + flush DNS")
        execute_gamemode_job(jid, True, True, True, [])
        _notify("Game Mode Boost", "Performance profile, DNS flush, and RAM trim complete.")
        return

    if args.trim_ram:
        jid = create_job("Memory Cache Trim (Hotkey)", "drop_caches")
        execute_boost_job(jid, "drop_caches")
        _notify("RAM Trim", "Reclaimable page cache trimmed.")
        return

    _logger.info("Starting Bonjohr Optimizer %s (port=%s)", APP_VERSION_LABEL, args.port)
    # Prime CPU sample once
    read_cpu_pct()

    # Auto-connect Discord RPC on startup if user enabled it
    start_safe_daemon("discord-rpc-init", lambda: _discord_rpc.set_view("Overview"), _logger)
    start_safe_daemon("auto-clean-check", lambda: (time.sleep(8), _app_settings.maybe_trigger_auto_clean()), _logger)
    start_safe_daemon("auto-game-mode", _auto_game_mode_loop, _logger)
    start_safe_daemon("mic-guard-init", _enforce_persistent_mic_state, _logger)

    server = ThreadingHTTPServer(("127.0.0.1", args.port), BonjohrHandler)
    port = server.server_address[1]
    _server_port_ref[0] = port
    print(f"READY {port} {AUTH_TOKEN}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        window_drag_end()
        _discord_rpc.close()
        server.server_close()


if __name__ == "__main__":
    main()
