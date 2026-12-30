# Bonjohr Optimizer (Bazzite & Windows Edition · v1.3)

A lightweight, **zero-dependency** (Python 3 stdlib + shared HTML/CSS/JS UI) desktop optimizer built for **both Bazzite (Linux) and Windows**, synced through the same GitHub repository.

## Launch on Bazzite (Linux)

- From your **KDE Application Menu**: search **Bonjohr Optimizer**
- Or from a terminal:
  ```bash
  ./launch.sh
  ```

## Launch & Sync on Windows

1. Install **Python 3** (e.g. `winget install Python.Python.3.12`) and **Git**.
2. Clone this repo once on Windows:
   ```bat
   git clone https://github.com/Mazen-bonjohr/bonjohr-optimizer.git
   ```
3. Double-click **`Bonjohr Optimizer.exe`** (frameless native WebView2 window with embedded icon, single-instance guard, and System Tray support) or **`launch.bat`**.
   - Run **`Bonjohr Optimizer.exe`** as Administrator when you want full cleaning of `C:\Windows\Temp`, `C:\Windows\Prefetch`, `Program Files`, or `HKLM` registry leftovers.
4. Double-click **`sync.bat`** anytime to pull the latest updates from GitHub (`git pull --ff-only`).

## Features

- **Overview**: Live CPU, RAM (including Windows Standby/Cached & Pagefile), NVIDIA GPU (`nvidia-smi`), disk space, Secure Boot status (no Admin required on Windows), uptime, and top resource consumers.
- **Task Manager**: Fast real-time per-process monitor — native Win32 `Toolhelp32` / `psapi` on Windows (zero PowerShell polling) and `/proc` on Linux — with CPU %, RAM, GPU %, and VRAM (`nvidia-smi pmon`).
- **Boost & RAM / Game Mode**: One-click Game Mode Boost (switches to **Ultimate Performance** on Windows / **Gaming Performance** on Bazzite, trims RAM, flushes DNS, optional background app close), DNS switcher (`1.1.1.1`, `8.8.8.8`, Auto + live ping), and SSD TRIM / ReTrim.
- **Storage & Tools**: Unified view with 3 tabs:
  - **Temp Cleanup** (Windows Temp combines `%TEMP%`, `C:\Windows\Temp`, and `C:\Windows\Prefetch`; safe Linux user caches on Bazzite)
  - **Downloads & Duplicates** (SHA-256 duplicate finder with smart **Select All** preserving originals)
  - **Orphan Leftovers** (detects leftover app data from uninstalled apps, with **Select All**)
- **App Remove (Revo Mode)**: Fixed-layout table with always-visible Remove button, deep leftover scanning across install directories (`InstallLocation`), `AppData` / `LocalAppData` / `ProgramData` / `Program Files` / `Documents` / `Saved Games`, shortcuts, and `HKCU` / `HKLM` / `WOW6432Node` registry keys on Windows (and Flatpak/Homebrew leftovers on Bazzite).
- **App Update**: Per-app update table (`winget upgrade --id` / `choco upgrade` on Windows; `flatpak update` / `brew upgrade` / `rpm-ostree upgrade` on Bazzite) with search and live Activity Log streaming.
- **Startup Apps**: Manage login apps in Windows Registry `Run` key & Startup folder (launches minimized to tray with `--minimized`), or `~/.config/autostart` on Linux.
- **Tweaks & Health**: Power plan switching (`powercfg` on Windows with automatic Ultimate Performance GUID resolution/creation; `tuned-adm` on Bazzite), Secure Boot, Defender, Game Mode, HAGS, shader cache size, and OS build info.
- **Settings**: Themes (`Cyan/Emerald`, `Redline`, `Violet`, `Ice`), gauge/line meters, Start on Login, Auto RAM Trim, **Run in Background (System Tray)**, Program Updates, and optional Discord Rich Presence.

## Platform Adaptation

The shared `web/` UI keeps Bazzite-native labels by default and dynamically switches all terminology to Windows-native equivalents via `PLATFORM_META` from `app_win.py`.

## Safety

- Binds strictly to `127.0.0.1` with a random per-session auth token.
- Never uses `dnf` or modifies read-only `/usr` on Linux.
- Protects critical OS processes, Bonjohr Optimizer itself, and user-safe denylist directories during cleanup and leftover removal.
