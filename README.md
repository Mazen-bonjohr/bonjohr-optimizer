# Bonjohr Optimizer (Bazzite & Windows Edition · v1.8.7)

A lightweight, **zero-dependency** (Python 3 stdlib + shared HTML/CSS/JS UI) desktop optimizer built for **both Bazzite (Linux) and Windows**, synced through the same GitHub repository.

## Download & Install

### Bazzite (Linux)

**Requirements:** Python 3 and Git (included on Bazzite). Optional: Chrome Flatpak (`com.google.Chrome`) for a standalone app window — otherwise it opens in your default browser.

1. **Download (clone) the repo:**
   ```bash
   git clone https://github.com/Mazen-bonjohr/bonjohr-optimizer.git ~/Projects/bonjohr-optimizer
   cd ~/Projects/bonjohr-optimizer
   chmod +x launch.sh
   ```
   *(Or open the [GitHub repo](https://github.com/Mazen-bonjohr/bonjohr-optimizer) → **Code** → **Download ZIP**, then extract it.)*

2. **Launch:**
   ```bash
   ./launch.sh
   ```
   Or search **Bonjohr Optimizer** in your **KDE Application Menu** once you add the shortcut below.

3. **Optional — Add to KDE Application Menu:**
   ```bash
   cat > ~/.local/share/applications/bonjohr-optimizer.desktop <<EOF
   [Desktop Entry]
   Type=Application
   Name=Bonjohr Optimizer
   Comment=Bazzite-native performance, cleanup, update, and system tweak dashboard
   Exec=$HOME/Projects/bonjohr-optimizer/launch.sh
   Icon=$HOME/Projects/bonjohr-optimizer/icon-kde.png
   Terminal=false
   Categories=System;Utility;
   StartupNotify=true
   EOF
   ```

4. **Update later:**
   ```bash
   cd ~/Projects/bonjohr-optimizer && git pull --ff-only
   ```

### Windows

#### Option 1: Standalone Download *(No Python or Git needed — Recommended)*
1. Download **`Bonjohr-Optimizer-Windows-v1.8.7.zip`** from [GitHub Releases](https://github.com/Mazen-bonjohr/bonjohr-optimizer/releases/latest) *(bundles portable Python 3.12 inside `runtime\` and `smartctl` 7.5 inside `tools\smartctl\`; always launches as Administrator automatically)*.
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

- **Latest source (v1.8.7):** [github.com/Mazen-bonjohr/bonjohr-optimizer](https://github.com/Mazen-bonjohr/bonjohr-optimizer) → **Code** → **Download ZIP**
- **GitHub Releases:** [github.com/Mazen-bonjohr/bonjohr-optimizer/releases](https://github.com/Mazen-bonjohr/bonjohr-optimizer/releases) *(download source ZIP/tarball for `v1.8.7` or clone `main` for the latest updates)*

## Features

- **Overview**: **System Health Score v2** (7 clickable noise-free checks: Power Plan, DNS / Internet, Temp / Junk Cache, Disk Space, GPU Temp, OS Health, and Pending App Updates) with one-click **Fix All** (greyed out at 100%), live CPU / RAM (including Windows Standby/Cached & Pagefile) / NVIDIA GPU (`nvidia-smi`) meters with **sparkline graphs**, GPU driver version chip + **Check Driver** shortcut, disk space, uptime, top resource consumers, theme-matched Live Memory Breakdown colors, time-of-day welcome toast, and a **Before/After** optimization summary card with **Copy Summary**.
- **Task Manager & Port Killer**: Fast real-time per-process monitor — native Win32 `Toolhelp32` / `psapi` on Windows (zero PowerShell polling) and `/proc` on Linux — with CPU %, RAM, GPU %, VRAM (`nvidia-smi pmon`), and a **Ports** tab showing active listening ports with port-safety guards.
- **Boost & RAM / Game Mode**: One-click Game Mode Boost (switches to **Ultimate Performance** on Windows / **Gaming Performance** on Bazzite, trims RAM, flushes DNS, optional background app close), DNS switcher (`1.1.1.1`, `8.8.8.8`, **Quad9 `9.9.9.9`**, **OpenDNS `208.67.222.222`**, Auto) with **Benchmark Fastest** & **Ping Stability** test, and SSD TRIM / ReTrim.
- **Storage & Tools**: Unified view with 3 tabs:
  - **Temp Cleanup** (Windows Temp combines `%TEMP%`, `C:\Windows\Temp`, and `C:\Windows\Prefetch`; safe Linux user caches on Bazzite)
  - **Duplicates** (SHA-256 duplicate finder with smart **Select All** preserving originals)
  - **Orphan Leftovers** (detects leftover app data from uninstalled apps, with **Select All**)
- **App Remove (Revo Mode)**: Fixed-layout table with always-visible Remove button, deep leftover scanning across install directories (`InstallLocation`), `AppData` / `LocalAppData` / `ProgramData` / `Program Files` / `Documents` / `Saved Games`, shortcuts, and `HKCU` / `HKLM` / `WOW6432Node` registry keys on Windows (and Flatpak/Homebrew leftovers on Bazzite). Includes a Windows-only **Unnecessary Windows Apps** (Bloatware Remover) section for safely removing News, Cortana, Dev Home, Copilot, Clipchamp, Feedback Hub, Solitaire, and more.
- **App Update**: Per-app update table (`winget upgrade --id` / `choco upgrade` on Windows; `flatpak update` / `brew upgrade` / `rpm-ostree upgrade` on Bazzite) with search, sidebar **update count badge**, persistent **Ignore / Restore** per app, live Activity Log streaming, and a Windows-only **Essential Runtimes** section (official Microsoft packages).
- **Startup Apps**: Manage login apps in Windows Registry `Run` key & Startup folder (launches minimized to tray with `--minimized`, with **Add Startup** & startup impact info), or `~/.config/autostart` on Linux.
- **Tweaks & Health**: Power plan switching (`powercfg` on Windows with automatic Ultimate Performance GUID resolution/creation; `tuned-adm` on Bazzite), Secure Boot, Defender, Game Mode, HAGS, shader cache size, **Hardware Specs** card with **Copy Specs**, **Export Snapshot**, **Restart as Admin** (Windows), and OS build info.
- **Settings**: 8 themes (`Cyan / Emerald`, `Redline Racing`, `Neon Violet`, `Ice Stealth`, `Ramadan Gold`, `Midnight OLED`, `Matrix`, `Christmas & Snow`) + optional **Light Snowfall** toggle, **Glass Opacity** slider, **Window Buttons Style** (Default Windows or macOS Traffic Lights), gauge/line meters, **Profile Sync** (Export / Import `bonjohr-profile.json` between Windows & Bazzite), Start on Login, Auto RAM Trim, **Scheduled Auto-Clean** (Daily / Weekly), **Run in Background (System Tray)**, persistent UI settings (`settings.json`), Program Updates (**Check Updates**, **Sync**, and **Update Now** greyed out unless an update is available), and optional Discord Rich Presence.

## Platform Adaptation

The shared `web/` UI keeps Bazzite-native labels by default and dynamically switches all terminology to Windows-native equivalents via `PLATFORM_META` from `app_win.py`.

## Safety

- Binds strictly to `127.0.0.1` with a random per-session auth token.
- Never uses `dnf` or modifies read-only `/usr` on Linux.
- Protects critical OS processes, Bonjohr Optimizer itself, and user-safe denylist directories during cleanup and leftover removal.
