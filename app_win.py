#!/usr/bin/env python3
"""Bonjohr Optimizer — Windows-native local backend (stdlib only, shares web/ with Linux)."""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes
import hashlib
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
import threading
import time
import urllib.parse
import urllib.request
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

# Safe optional import for Windows Registry
try:
    import winreg  # type: ignore
except ImportError:  # Allows syntax/unit testing on Linux
    winreg = None  # type: ignore

HOME = Path.home().resolve()
BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = (BASE_DIR / "web").resolve()
AUTH_TOKEN = secrets.token_urlsafe(24)

APP_VERSION = "1.3.0"
APP_VERSION_LABEL = "v1.3"
APP_CHANGELOG = [
    "Added One-Click Game Mode Boost (Gaming profile, RAM trim, DNS flush, optional background app close)",
    "Added Optimize Internet & DNS Switcher (Cloudflare 1.1.1.1, Google 8.8.8.8, Auto + quick latency check)",
    "Added Storage Analyzer (largest folders/files, Downloads installers, SHA-256 duplicate finder, Orphan leftovers)",
    "Added One-Click GitHub Update Now button (git pull + automatic relaunch)",
    "Added Close to System Tray option",
    "Added Bonjohr profile safety warning when deep-removing Google Chrome",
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
    "win_temp": "Windows User Temp Files",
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
    "trim_note": "Apps stay open and reload needed pages automatically.",
    "flush_cmd": "ipconfig /flushdns",
    "fstrim_cmd": "Optimize-Volume -DriveLetter C -ReTrim",
    "upd_title_1": "Winget Apps",
    "upd_btn_1": "Update Winget Apps",
    "upd_title_2": "Chocolatey",
    "upd_btn_2": "Update Chocolatey",
    "upd_title_3": "Windows Update",
    "upd_btn_3": "Open Windows Update",
    "apps_tab_1": "Winget Apps",
    "apps_tab_2": "Chocolatey",
    "tweaks_sub": "Windows power plans (powercfg), Secure Boot & system health",
    "startup_sub": "Manage apps in Windows Registry Run key & Startup folder.",
}

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_cache_lock = threading.Lock()
_static_cache: dict[str, Any] = {}
_jobs_lock = threading.Lock()
_jobs: dict[str, dict[str, Any]] = {}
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
    temp_env = os.environ.get("TEMP")
    if temp_env:
        allowed_roots.append(Path(temp_env).resolve())
    if resolved in allowed_roots or not any(r in resolved.parents for r in allowed_roots):
        raise ValueError(f"Refusing to clear unsafe path: {resolved}")
    if not resolved.exists() or path.is_symlink():
        return 0
    freed = 0
    for entry in list(resolved.iterdir()):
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
        st = MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
        total = int(st.ullTotalPhys)
        avail = int(st.ullAvailPhys)
        used = max(0, total - avail)
        swap_total = max(0, int(st.ullTotalPageFile) - total)
        swap_avail = max(0, int(st.ullAvailPageFile) - avail)
        return {
            "total": total,
            "available": avail,
            "used": used,
            "cached": 0,
            "buffers": 0,
            "swap_total": swap_total,
            "swap_used": max(0, swap_total - swap_avail),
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


def read_gpu() -> dict[str, Any] | None:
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


def _parse_pmon_int(val: str) -> int:
    val = (val or "").strip()
    if not val or val == "-":
        return 0
    try:
        return int(float(val))
    except ValueError:
        return 0


def get_gpu_processes() -> dict[int, dict[str, Any]]:
    def _load() -> dict[int, dict[str, Any]]:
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


def _collect_all_processes() -> list[dict[str, Any]]:
    if os.name != "nt":
        return []
    gpu_map = get_gpu_processes()
    mem = read_meminfo()
    total_mb = (mem["total"] / (1024 * 1024)) or 1.0
    ncpu = os.cpu_count() or 1
    now = time.time()

    ps_script = (
        "Get-Process | Select-Object Id,ProcessName,WorkingSet64,CPU | ConvertTo-Json -Compress"
    )
    rc, out, _ = run_ps(ps_script, timeout=8)
    rows: list[dict[str, Any]] = []
    seen_pids: set[int] = set()
    if rc == 0 and out:
        try:
            data = json.loads(out)
            if isinstance(data, dict):
                data = [data]
            for item in data:
                pid = int(item.get("Id") or 0)
                if pid <= 0:
                    continue
                name = str(item.get("ProcessName") or f"pid-{pid}")
                ws = float(item.get("WorkingSet64") or 0)
                rss_mb = round(ws / (1024 * 1024), 1)
                mem_pct = round((rss_mb / total_mb) * 100, 1)
                cpu_s = float(item.get("CPU") or 0.0)
                prev = _prev_proc_cpu.get(pid)
                cpu_pct = 0.0
                if prev is not None:
                    dt = now - prev[1]
                    if dt > 0.2:
                        cpu_pct = round(max(0.0, min(100.0 * ncpu, ((cpu_s - prev[0]) / dt) * 100.0 / ncpu)), 1)
                _prev_proc_cpu[pid] = (cpu_s, now)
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
        except Exception:
            pass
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
    rc, out, _ = run_ps("try { if (Confirm-SecureBootUEFI) { 'Enabled' } else { 'Disabled' } } catch { 'Unknown' }", timeout=6)
    return out.strip() if rc == 0 and out else "unknown"


def get_active_power_profile() -> str:
    rc, out, _ = run_cmd(["powercfg", "/getactivescheme"], timeout=5)
    if rc == 0 and out:
        m = re.search(r"([0-9a-fA-F\-]{36})", out)
        if m:
            return m.group(1).lower()
    return "unknown"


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
        "cpu_pct": cpu_pct,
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
}


def _is_protected_process(pid: int, name: str, cmdline: str = "") -> bool:
    if pid <= 4 or pid == os.getpid():
        return True
    low_name = (name or "").strip().lower().removesuffix(".exe")
    low_cmd = (cmdline or "").lower()
    if low_name in _WIN_PROTECTED_NAMES:
        return True
    if "bonjohr-optimizer" in low_cmd or "bonjohroptimizer" in low_cmd or "bonjohr-profile" in low_cmd or "app_win.py" in low_cmd:
        return True
    if "digitalzen" in low_name or "digitalzen" in low_cmd:
        return True
    return False


def force_stop_process(pid: int, force: bool = True) -> tuple[bool, int, str]:
    if not isinstance(pid, int) or pid <= 4:
        return False, 400, "Invalid PID."
    name = ""
    cmdline = ""
    rc, out, _ = run_ps(f"$p = Get-CimInstance Win32_Process -Filter 'ProcessId={pid}'; if ($p) {{ @{{name=$p.Name; cmd=$p.CommandLine}} | ConvertTo-Json -Compress }}", timeout=6)
    if rc == 0 and out:
        try:
            d = json.loads(out)
            name = str(d.get("name") or "")
            cmdline = str(d.get("cmd") or "")
        except Exception:
            pass
    if _is_protected_process(pid, name, cmdline):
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
    "python", "pythonw", "powershell", "cmd", "digitalzen",
}


def _group_win_processes_into_apps(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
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
    rows = _collect_all_processes()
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


def get_health() -> dict[str, Any]:
    is_admin = False
    if os.name == "nt":
        try:
            is_admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            pass
    shader = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam" / "steamapps" / "shadercache"
    rc, ver_out, _ = run_ps("(Get-ItemProperty 'HKLM:\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion') | Select-Object ProductName,DisplayVersion,CurrentBuild | Out-String", timeout=8)
    rc2, def_out, _ = run_ps("try { $s = Get-MpComputerStatus; \"RealTimeProtection: $($s.RealTimeProtectionEnabled)`nSignaturesUpdated: $($s.AntivirusSignatureLastUpdated)\" } catch { 'Windows Defender status unavailable' }", timeout=8)
    return {
        "rpm_ostree": ver_out or platform.platform(),
        "failed_services": f"Running as Admin: {'Yes' if is_admin else 'No'}\n{def_out or ''}".strip(),
        "secure_boot": get_secure_boot_state(),
        "ublue_mok_enrolled": True,
        "swappiness": "N/A",
        "dirty_ratio": "N/A",
        "vfs_cache_pressure": "N/A",
        "thp": "Windows",
        "steam_shader_bytes": dir_size(shader),
        "steam_shader_human": format_bytes(dir_size(shader)),
    }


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


def scan_cleanup() -> list[dict[str, Any]]:
    temp_dir = Path(os.environ.get("TEMP") or (LOCALAPPDATA / "Temp"))
    pip_dir = LOCALAPPDATA / "pip" / "Cache"
    dx_dir = LOCALAPPDATA / "D3DSCache"
    steam_shader = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam" / "steamapps" / "shadercache"
    explorer_dir = LOCALAPPDATA / "Microsoft" / "Windows" / "Explorer"
    thumb_b = sum(f.stat().st_size for f in explorer_dir.glob("thumbcache_*.db") if f.is_file()) if explorer_dir.is_dir() else 0
    cookie_files, cookie_browsers = find_browser_cookie_files()
    cookie_b = sum(fp.stat().st_size for _, fp in cookie_files if fp.exists())
    browser_note = f"Found: {', '.join(cookie_browsers)}." if cookie_browsers else "No browser cookie files found."

    return [
        {"id": "win_temp", "name": "Windows User Temp Files", "desc": "Clears temporary files inside %TEMP%.", "size_bytes": dir_size(temp_dir), "size_human": format_bytes(dir_size(temp_dir)), "safe": True, "needs_admin": False, "default": True},
        {"id": "win_thumbnails", "name": "Thumbnail Cache", "desc": "Windows Explorer thumbcache_*.db files (rebuilt automatically).", "size_bytes": thumb_b, "size_human": format_bytes(thumb_b), "safe": True, "needs_admin": False, "default": thumb_b > 0},
        {"id": "recycle_bin", "name": "Recycle Bin", "desc": "Permanently deletes files in the Recycle Bin.", "size_bytes": 0, "size_human": "Check on run", "safe": True, "needs_admin": False, "default": False},
        {"id": "pip_cache", "name": "Pip Cache", "desc": "Cached Python package downloads.", "size_bytes": dir_size(pip_dir), "size_human": format_bytes(dir_size(pip_dir)), "safe": True, "needs_admin": False, "default": dir_size(pip_dir) > 0},
        {"id": "dx_shader", "name": "DirectX Shader Cache", "desc": "Compiled DirectX shaders (rebuilt automatically when needed).", "size_bytes": dir_size(dx_dir), "size_human": format_bytes(dir_size(dx_dir)), "safe": True, "needs_admin": False, "default": False},
        {"id": "browser_cookies", "name": "Browser Cookies (Optional)", "desc": f"Removes website cookies only (will sign you out of sites; leaves extensions untouched). Close browsers first. {browser_note}", "size_bytes": cookie_b, "size_human": format_bytes(cookie_b), "safe": False, "needs_admin": False, "default": False},
        {"id": "steam_shader", "name": "Steam Shader Cache (Optional)", "desc": "Only clear if low on space — games may stutter briefly while rebuilding shaders.", "size_bytes": dir_size(steam_shader), "size_human": format_bytes(dir_size(steam_shader)), "safe": False, "needs_admin": False, "default": False},
    ]


def execute_cleanup_job(job_id: str, targets: list[str]) -> None:
    total_freed = 0
    errors = 0
    for tid in targets:
        append_job_log(job_id, f"\n--- {ALLOWED_CLEANUP_TARGETS[tid]} ---")
        try:
            if tid == "win_temp":
                freed = safe_clear_dir(Path(os.environ.get("TEMP") or (LOCALAPPDATA / "Temp")))
                total_freed += freed
                append_job_log(job_id, f"Cleared temp files: {format_bytes(freed)}")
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

    roots = [
        ("data", APPDATA),
        ("data", LOCALAPPDATA),
        ("install", LOCALAPPDATA / "Programs"),
        ("data", Path(os.environ.get("ProgramData", r"C:\ProgramData"))),
        ("install", Path(os.environ.get("ProgramFiles", r"C:\Program Files"))),
        ("install", Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))),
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

    # Shortcuts
    for root in (
        HOME / "Desktop",
        APPDATA / "Microsoft/Windows/Start Menu/Programs",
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

    # HKCU\Software\<App> registry keys
    if winreg is not None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Software", 0, winreg.KEY_READ) as sk:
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
                        found.append({"kind": "registry", "path": f"HKCU\\Software\\{sub}", "size_bytes": 0, "size_human": "Registry key", "default": True})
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


def list_installed_apps() -> dict[str, Any]:
    wingets: list[dict[str, Any]] = []
    if shutil.which("winget"):
        rc, out, _ = run_cmd(["winget", "list", "--accept-source-agreements"], timeout=25)
        if rc == 0 and out:
            for line in out.splitlines():
                if "---" in line or not line.strip() or line.startswith("Name "):
                    continue
                cols = re.split(r"\s{2,}", line.strip())
                if len(cols) >= 2 and not _is_excluded_app(cols[0], cols[1]):
                    wingets.append({
                        "manager": "flatpak",
                        "name": cols[0],
                        "id": cols[1],
                        "version": cols[2] if len(cols) > 2 else "",
                        "origin": "winget",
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


def execute_app_remove_job(
    job_id: str,
    manager: str,
    app_id: str,
    app_name: str = "",
    deep: bool = False,
    leftover_paths: list[str] | None = None,
) -> None:
    if manager == "flatpak":
        args = ["winget", "uninstall", "--id", app_id, "--silent", "--accept-source-agreements"]
    else:
        args = ["choco", "uninstall", app_id, "-y"]
    rc = run_cmd_streaming(job_id, args, timeout=180)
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
                if match["kind"] == "registry" and winreg is not None and match["path"].startswith("HKCU\\"):
                    sub = match["path"][5:]
                    _delete_reg_tree(winreg.HKEY_CURRENT_USER, sub)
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
                append_job_log(job_id, f"Skipped {match['path']}: {exc}")
    if rc == 0:
        extra = f" Deep-cleaned {removed} leftover item(s) ({format_bytes(freed_total)})." if deep else ""
        append_job_log(job_id, f"\nRemoved {app_id} successfully.{extra}")
    finish_job(job_id, "done" if rc == 0 else "error", {"removed": app_id, "leftovers_removed": removed, "exit_code": rc})


def check_updates() -> dict[str, Any]:
    fp_updates: list[dict[str, Any]] = []
    fp_err = ""
    if shutil.which("winget"):
        rc, out, err = run_cmd(["winget", "upgrade", "--accept-source-agreements"], timeout=35)
        if rc == 0 and out:
            for line in out.splitlines():
                if "---" in line or not line.strip() or line.startswith(("Name ", "No installed")):
                    continue
                cols = re.split(r"\s{2,}", line.strip())
                if len(cols) >= 4:
                    fp_updates.append({"name": cols[0], "id": cols[1], "version": cols[3]})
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
                    brew_updates.append({"name": parts[0], "current": parts[1], "latest": parts[2]})
    else:
        brew_err = "Chocolatey is not installed (optional)."

    return {
        "flatpak": fp_updates,
        "flatpak_error": fp_err,
        "brew": brew_updates,
        "brew_error": brew_err,
        "system_check": "Click Update to open Windows Update settings.",
        "system_has_update": False,
    }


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


def trim_windows_working_sets(job_id: str) -> int:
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
        PROCESS_QUERY_INFORMATION = 0x0400
        rc, out, _ = run_ps("Get-Process | ForEach-Object { $_.Id }", timeout=10)
        if rc == 0 and out:
            for line in out.splitlines():
                line = line.strip()
                if not line.isdigit():
                    continue
                pid = int(line)
                h = k32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_QUERY_INFORMATION, False, pid)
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
    return 0


def execute_boost_job(job_id: str, action: str) -> None:
    if action == "drop_caches":
        rc = trim_windows_working_sets(job_id)
        finish_job(job_id, "done" if rc == 0 else "error")
    elif action == "flush_dns":
        rc = run_cmd_streaming(job_id, ["ipconfig", "/flushdns"], timeout=20)
        finish_job(job_id, "done" if rc == 0 else "error")
    elif action == "fstrim":
        rc = run_cmd_streaming(job_id, ["powershell", "-NoProfile", "-Command", "Optimize-Volume -DriveLetter C -ReTrim -Verbose"], timeout=180)
        finish_job(job_id, "done" if rc == 0 else "error")


def _is_excluded_startup_entry(name: str, value: str) -> bool:
    return "digitalzen" in f"{name}\n{value}".lower()


def _autostart_cmd() -> str:
    bat = str((BASE_DIR / "launch.bat").resolve())
    return f'"{bat}"'


def is_self_autostart_enabled() -> bool:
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
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH) as k:
        if enabled:
            winreg.SetValueEx(k, AUTOSTART_VALUE_NAME, 0, winreg.REG_SZ, _autostart_cmd())
            return True
        try:
            winreg.DeleteValue(k, AUTOSTART_VALUE_NAME)
        except FileNotFoundError:
            pass
    return False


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
            items.append(
                {
                    "file": f"dir:{fp.name}",
                    "name": fp.name.replace(".disabled", ""),
                    "comment": "Windows Startup Folder",
                    "exec": str(fp),
                    "enabled": enabled,
                    "is_self": False,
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


def _normalize_update_url(raw_url: str) -> str:
    url = str(raw_url or "").strip()[:300]
    if not url:
        return ""
    if re.fullmatch(r"[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+", url):
        return f"https://api.github.com/repos/{url}/releases/latest"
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
        defaults = {"auto_ram_trim": False, "auto_ram_threshold": 85, "auto_ram_cooldown_sec": 300, "close_to_tray": False, "update_url": ""}
        try:
            if APP_CFG_PATH.exists():
                raw = json.loads(APP_CFG_PATH.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    defaults["auto_ram_trim"] = bool(raw.get("auto_ram_trim", False))
                    defaults["auto_ram_threshold"] = max(50, min(95, int(raw.get("auto_ram_threshold", 85))))
                    defaults["auto_ram_cooldown_sec"] = max(60, min(3600, int(raw.get("auto_ram_cooldown_sec", 300))))
                    defaults["close_to_tray"] = bool(raw.get("close_to_tray", False))
                    defaults["update_url"] = str(raw.get("update_url", "")).strip()[:300]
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
                "github_repo": _detect_git_github_repo(),
                "app_version": APP_VERSION,
                "app_version_label": APP_VERSION_LABEL,
                "changelog": APP_CHANGELOG,
                "last_auto_trim_ts": self._last_auto_trim_ts,
                "last_auto_trim_job_id": self._last_auto_trim_job_id,
                "auto_trim_running": self._auto_trim_running,
            }

    def update(self, body: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if "auto_ram_trim" in body:
                self._config["auto_ram_trim"] = bool(body["auto_ram_trim"])
            if "close_to_tray" in body:
                self._config["close_to_tray"] = bool(body["close_to_tray"])
            if "auto_ram_threshold" in body:
                try:
                    self._config["auto_ram_threshold"] = max(50, min(95, int(body["auto_ram_threshold"])))
                except (TypeError, ValueError):
                    pass
            if "update_url" in body:
                self._config["update_url"] = _normalize_update_url(body["update_url"])
            self._save()
        return self.get()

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
        gh_repo = _detect_git_github_repo()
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
            data = None
            gh_match = re.match(r"^https://api\.github\.com/repos/([A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+)/releases/latest/?$", url)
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
            latest_label = latest if latest.startswith("v") else f"v{latest}"
            avail = _parse_version_tuple(latest) > _parse_version_tuple(APP_VERSION)
            base["latest_version"] = latest.lstrip("v")
            base["latest_label"] = latest_label
            base["update_available"] = avail
            base["message"] = f"Update available: {latest_label} (installed: {APP_VERSION_LABEL})" if avail else f"You are on the latest version ({APP_VERSION_LABEL})."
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


def get_dns_status() -> dict[str, Any]:
    return {"connection": "Active Adapter", "dns_servers": [], "preset": "auto", "cloudflare_ms": _win_ping_ms("1.1.1.1"), "google_ms": _win_ping_ms("8.8.8.8")}


def execute_dns_switch_job(job_id: str, preset: str) -> None:
    if preset == "auto":
        script = "Get-NetAdapter | Where-Object {$_.Status -eq 'Up'} | Set-DnsClientServerAddress -ResetServerAddresses"
    elif preset == "cloudflare":
        script = "Get-NetAdapter | Where-Object {$_.Status -eq 'Up'} | Set-DnsClientServerAddress -ServerAddresses ('1.1.1.1','1.0.0.1')"
    else:
        script = "Get-NetAdapter | Where-Object {$_.Status -eq 'Up'} | Set-DnsClientServerAddress -ServerAddresses ('8.8.8.8','8.8.4.4')"
    rc = run_cmd_streaming(job_id, ["powershell", "-NoProfile", "-Command", script], timeout=20)
    run_cmd_streaming(job_id, ["ipconfig", "/flushdns"], timeout=15)
    finish_job(job_id, "done" if rc == 0 else "error")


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
        run_cmd_streaming(job_id, ["powercfg", "/setactive", "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"], timeout=15)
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
                by_hash.setdefault(_file_sha256(p), []).append({"name": p.name, "path": str(p), "mtime": int(p.stat().st_mtime)})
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


def execute_self_update_job(job_id: str) -> None:
    rc = run_cmd_streaming(job_id, ["git", "-C", str(BASE_DIR), "pull", "--ff-only"], timeout=60)
    if rc == 0:
        append_job_log(job_id, "\nUpdate complete! Close and reopen launch.bat to reload.")
        finish_job(job_id, "done", {"restarting": False})
    else:
        finish_job(job_id, "error", {"exit_code": rc})


# Native Windows window controls for frameless --app mode
_drag_lock = threading.Lock()
_drag_state: dict[str, Any] | None = None


def _find_win_hwnd() -> int:
    if os.name != "nt":
        return 0
    u32 = ctypes.windll.user32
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
    server_version = f"BonjohrOptimizer-Win/{APP_VERSION_LABEL.lstrip('v')}"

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
        path = urllib.parse.urlparse(self.path).path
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
            self.send_json({"apps": []})
        elif path == "/api/settings/app":
            self.send_json(_app_settings.get())
        elif path == "/api/app/update-check":
            self.send_json(_app_settings.check_program_update())
        elif path == "/api/network/dns-status":
            self.send_json(get_dns_status())
        elif path == "/api/storage/downloads-scan":
            self.send_json(scan_downloads_and_dupes())
        elif path == "/api/cleanup/orphans":
            items = scan_orphan_leftovers()
            self.send_json({"items": items, "total_human": format_bytes(sum(i["size_bytes"] for i in items))})
        elif path == "/api/health":
            self.send_json(get_health())
        elif path == "/api/cleanup/scan":
            self.send_json({"items": scan_cleanup()})
        elif path == "/api/apps":
            self.send_json(list_installed_apps())
        elif path == "/api/updates/check":
            self.send_json(check_updates())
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
            if mgr not in ("flatpak", "brew") or not re.fullmatch(r"[A-Za-z0-9._+\-@/: ]+", app_id) or _is_excluded_app(app_name, app_id):
                self.send_json({"error": "Invalid package identifier."}, status=400)
                return
            cmd_preview = f"{'winget uninstall' if mgr == 'flatpak' else 'choco uninstall'} {app_id}" + (" + clean leftovers" if deep else "")
            job_id = create_job(f"{'Deep ' if deep else ''}Uninstall {app_name}", cmd_preview)
            threading.Thread(target=execute_app_remove_job, args=(job_id, mgr, app_id, app_name, deep, [str(x) for x in leftover_paths]), daemon=True).start()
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
            job_id = create_job("Switch Power Plan", f"powercfg /setactive {profile}")
            def run_pwr() -> None:
                rc = run_cmd_streaming(job_id, ["powercfg", "/setactive", profile], timeout=20)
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
        elif path == "/api/shutdown" or path == "/api/window/close":
            _discord_rpc.close()
            self.send_json({"ok": True, "mode": "quit"})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
        elif path == "/api/gamemode/run":
            raw_pids = body.get("close_pids", [])
            close_pids = [int(x) for x in raw_pids if str(x).isdigit()] if isinstance(raw_pids, list) else []
            job_id = create_job("Game Mode Boost", "High Performance + RAM trim + Flush DNS")
            threading.Thread(target=execute_gamemode_job, args=(job_id, bool(body.get("power_profile", True)), bool(body.get("trim_ram", True)), bool(body.get("flush_dns", True)), close_pids), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/network/dns":
            preset = str(body.get("preset", ""))
            if preset not in ("cloudflare", "google", "auto"):
                self.send_json({"error": "Invalid DNS preset."}, status=400)
                return
            job_id = create_job(f"Switch DNS ({preset.capitalize()})", f"Set DNS ({preset}) + flush")
            threading.Thread(target=execute_dns_switch_job, args=(job_id, preset), daemon=True).start()
            self.send_json({"job_id": job_id})
        elif path == "/api/network/optimize":
            job_id = create_job("Optimize Internet", "ipconfig /flushdns + latency check")
            threading.Thread(target=execute_optimize_internet_job, args=(job_id,), daemon=True).start()
            self.send_json({"job_id": job_id})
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
            freed, removed, errors = 0, 0, []
            for raw in paths if isinstance(paths, list) else []:
                p = Path(str(raw))
                if "digitalzen" in str(p).lower() or "bonjohr" in str(p).lower():
                    errors.append(f"Protected: {p}")
                    continue
                try:
                    sz = dir_size(p) if p.exists() else 0
                    if p.is_file():
                        p.unlink(missing_ok=True)
                    elif p.is_dir():
                        shutil.rmtree(p)
                    freed += sz
                    removed += 1
                except OSError as exc:
                    errors.append(str(exc))
            self.send_json({"ok": not errors, "removed": removed, "freed_human": format_bytes(freed), "errors": errors})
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
        elif path == "/api/app/self-update":
            job_id = create_job("Update Bonjohr Optimizer", "git pull --ff-only")
            threading.Thread(target=execute_self_update_job, args=(job_id,), daemon=True).start()
            self.send_json({"job_id": job_id})
        else:
            self.send_json({"error": "Not found"}, status=404)


def main() -> None:
    parser = argparse.ArgumentParser(description="Bonjohr Optimizer Windows server")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    read_cpu_pct()
    threading.Thread(target=lambda: _discord_rpc.set_view("Overview"), daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), BonjohrWinHandler)
    print(f"READY {server.server_address[1]} {AUTH_TOKEN}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        _discord_rpc.close()
        server.server_close()


if __name__ == "__main__":
    main()
