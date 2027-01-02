# Bonjohr Optimizer (Bazzite & Windows Edition · v1.9.6)

A lightweight, **zero-dependency** (Python 3 stdlib + shared HTML/CSS/JS UI) desktop optimizer built for **both Bazzite (Linux) and Windows**, kept in sync from a single GitHub repository and automatically packaged into two clean OS-specific editions on every release.

## Download & Install

### Bazzite (Linux)

**Requirements:** Python 3 (included on Bazzite). Optional: Chrome Flatpak (`com.google.Chrome`) for a standalone app window — otherwise it opens in your default browser.

#### Option 1: Standalone Release Package *(Bazzite-only files — Recommended)*
```bash
mkdir -p ~/Projects && cd ~/Projects
curl -fLO https://github.com/Mazen-bonjohr/bonjohr-optimizer/releases/download/v1.9.6/Bonjohr-Optimizer-Bazzite-v1.9.6.tar.gz
tar -xzf Bonjohr-Optimizer-Bazzite-v1.9.6.tar.gz
cd Bonjohr-Optimizer-Bazzite
./install.sh
```
`./install.sh` adds **Bonjohr Optimizer** straight to your **KDE Application Menu**. You can also launch it anytime with `./launch.sh`.

#### Option 2: Git Clone *(Easy updates via `git pull` / Sync)*
```bash
git clone https://github.com/Mazen-bonjohr/bonjohr-optimizer.git ~/Projects/bonjohr-optimizer
cd ~/Projects/bonjohr-optimizer
chmod +x launch.sh
./launch.sh
```

Update later:
```bash
cd ~/Projects/bonjohr-optimizer && git pull --ff-only
```
*(Or click **Sync** in Settings and press **F6** to reload.)*

### Windows

#### Option 1: Standalone Download *(No Python or Git needed — Recommended)*
1. Download **`Bonjohr-Optimizer-Windows-v1.9.6.zip`** from [GitHub Releases](https://github.com/Mazen-bonjohr/bonjohr-optimizer/releases/latest) *(bundles portable Python 3.12 inside `runtime\`, `smartctl` 7.5 inside `tools\smartctl\`, and WireGuard + OpenVPN MSIs inside `tools\vpn\`; always launches as Administrator automatically)*.
2. Extract the ZIP anywhere.
3. Double-click **`Start Bonjohr Optimizer.bat`** — launches the frameless native WebView2 window with System Tray support, zero installation required!
   - Right-click **`Start Bonjohr Optimizer.bat`** → **Run as administrator** when you want full cleaning of `C:\Windows\Temp`, `C:\Windows\Prefetch`, `Program Files`, or `HKLM` registry leftovers.

#### Option 2: Git Clone *(Auto-downloads portable Python if missing)*
1. Clone the repo (only Git needed — **`launch.bat`** skips the Microsoft Store stub and automatically fetches portable Python into `runtime\` if Python isn't installed):
   ```bat
   git clone https://github.com/Mazen-bonjohr/bonjohr-optimizer.git
   cd bonjohr-optimizer
   ```
2. Double-click **`Start Bonjohr Optimizer.bat`** (if Python is already installed or bundled) or **`launch.bat`** (auto-fetches portable Python if missing).
3. Double-click **`sync.bat`** anytime (or click **Sync** in Settings) to pull the latest updates from GitHub (`git pull --ff-only`).

### Direct ZIP / Releases

- **Latest release (`v1.9.6`):** [github.com/Mazen-bonjohr/bonjohr-optimizer/releases/latest](https://github.com/Mazen-bonjohr/bonjohr-optimizer/releases/latest)
  - Bazzite: `Bonjohr-Optimizer-Bazzite-v1.9.6.tar.gz` + `SHA256SUMS-bazzite.txt`
  - Windows: `Bonjohr-Optimizer-Windows-v1.9.6.zip` (standalone with embedded Python 3.12, `smartctl`, WireGuard & OpenVPN)
- **Source (`main`):** [github.com/Mazen-bonjohr/bonjohr-optimizer](https://github.com/Mazen-bonjohr/bonjohr-optimizer) → **Code** → **Download ZIP**

## Features

- **Overview**: **System Health Score v2** (7 clickable noise-free checks: Power Plan, DNS / Internet, Temp / Junk Cache, Disk Space, GPU Temp, OS Health, and Pending App Updates) with one-click **Fix All** (greyed out at 100%), live CPU / RAM (including Windows Standby/Cached & Pagefile) / NVIDIA GPU (**NVML `ctypes`** on both Bazzite & Windows, with `nvidia-smi` fallback) meters with **sparkline graphs**, live **Auto Game Mode** topbar badge, GPU driver version chip + **Check Driver** shortcut, disk space, uptime, top resource consumers, theme-matched Live Memory Breakdown colors, time-of-day welcome toast, and a **Before/After** optimization summary card with **Copy Summary**.
- **Task Manager & Port Killer**: Fast real-time per-process monitor — native Win32 `Toolhelp32` / `psapi` on Windows and direct `/proc` reader + `30s` cmdline cache on Linux (zero `ps` / `nvidia-smi` polling) — with flicker-free **in-place DOM row updates**, CPU %, RAM, GPU %, VRAM, and a **Ports** tab showing active listening ports with port-safety guards.
- **Boost & Auto Game Mode**: One-click Game Mode Boost (adds/activates **Ultimate Performance** automatically on Windows desktops, skips laptops, never falls back to High Performance; **Gaming Performance** on Bazzite), **Auto Game Mode** watcher (never reverts Ultimate/Performance plans; skips Wallpaper Engine/launchers; one-shot RAM trim on Windows when RAM ≥ 75%; boost log at `/api/boost/log`), **Game Mode Boost** tray shortcut, DNS switcher (`1.1.1.1`, `8.8.8.8`, **Quad9 `9.9.9.9`**, **OpenDNS `208.67.222.222`**, Auto) with **Benchmark Fastest** & **Ping Stability** test, and SSD TRIM / ReTrim.
- **Protection**: System Health Score summary, antivirus / OS security status (Microsoft Defender on Windows, Linux security checks on Bazzite), and live Camera & Microphone privacy monitor.
- **Storage & Tools**: Unified view with 3 tabs:
  - **Temp Cleanup** (Windows Temp combines `%TEMP%`, `C:\Windows\Temp`, and `C:\Windows\Prefetch`; safe Linux user caches on Bazzite)
  - **Duplicates** (SHA-256 duplicate finder with smart **Select All** preserving originals)
  - **Orphan Leftovers** (detects leftover app data from uninstalled apps, with **Select All**)
- **App Manager**: 4 tabs — **App Remove** (Revo-style deep leftover scanning + Windows bloatware remover), **App Update** (`winget` / `choco` / `flatpak` / `brew` / `rpm-ostree` with search, badge, ignore/restore, and Windows Essential Runtimes), **Essentials** installer, and **Startup Apps** (Windows Registry `Run` key & Startup folder, or `~/.config/autostart` on Linux).
- **Tweaks & Health**: Power plan switching (`powercfg` on Windows; `tuned-adm` on Bazzite), Secure Boot, Defender, Game Mode, HAGS, shader cache size, Bazzite checks (`zram`, PipeWire realtime priority, NVIDIA shader cache), **Hardware Specs** card with **Copy Specs**, **Export Snapshot**, **Restart as Admin** (Windows), and OS build info.
- **Settings**: 8 themes (`Cyan / Emerald`, `Redline Racing`, `Neon Violet`, `Ice Stealth`, `Ramadan Gold`, `Midnight OLED`, `Matrix`, `Christmas & Snow`) + optional **Light Snowfall** toggle, **Glass Opacity** slider, **Window Buttons Style** (Default Windows or macOS Traffic Lights), gauge/line meters, **Profile Sync** (Export / Import `bonjohr-profile.json` between Windows & Bazzite), Start on Login, Auto RAM Trim, **Auto Game Mode**, **Scheduled Auto-Clean** (Daily / Weekly), **Run in Background (System Tray)** (on Bazzite, minimizing/closing closes Chrome to free `~700 MB` RAM while keeping the backend alive at `~29 MB`), persistent UI settings (`settings.json`), Program Updates (**Check Updates**, **Sync**, and **Update Now**), and optional Discord Rich Presence.

## Single Source, Two Synced Editions

`main` is the single source of truth so every edit stays in both editions. On every release tag push, GitHub Actions runs parity checks (`scripts/build-editions.py`) ensuring `APP_VERSION`, `APP_VERSION_LABEL`, and `APP_CHANGELOG` match between `app.py` and `app_win.py`, then publishes both clean OS-specific archives to the same release:
- `build-bazzite.yml` → `Bonjohr-Optimizer-Bazzite-<tag>.tar.gz` + `SHA256SUMS-bazzite.txt`
- `build-windows.yml` → `Bonjohr-Optimizer-Windows-<tag>.zip` (standalone with embedded Python 3.12)

Run locally anytime:
```bash
python3 scripts/build-editions.py
```

## Platform Adaptation

The shared `web/` UI keeps Bazzite-native labels by default and dynamically switches all terminology to Windows-native equivalents via `PLATFORM_META` from `app_win.py`.

## Safety

- Binds strictly to `127.0.0.1` with a random per-session auth token.
- Never uses `dnf` or modifies read-only `/usr` on Linux.
- Protects critical OS processes, Bonjohr Optimizer itself, and user-safe denylist directories during cleanup and leftover removal.
