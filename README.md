# Bonjohr Optimizer (Bazzite & Windows Edition · v1.2)

A lightweight, **zero-dependency** (Python 3 stdlib + shared HTML/CSS/JS UI) desktop optimizer that runs on **both Bazzite (Linux) and Windows**, synced through the same GitHub repository.

## Launch on Bazzite (Linux)

- From your **KDE Application Menu**: search **Bonjohr Optimizer**
- Or from a terminal:
  ```bash
  /var/home/mazen/Projects/bonjohr-optimizer/launch.sh
  ```

## Launch & Sync on Windows

1. Install **Python 3** (e.g. `winget install Python.Python.3.12`) and **Git**.
2. Clone this repo once on Windows:
   ```bat
   git clone https://github.com/Mazen-bonjohr/bonjohr-optimizer.git
   ```
3. Double-click **`launch.bat`** to start Bonjohr Optimizer (uses `app_win.py` + the shared `web/` UI in a sleek Edge/Chrome app window with no console window).
4. Double-click **`sync.bat`** anytime to pull the latest updates from GitHub (`git pull`).

## Features

- **Overview**: Live CPU, RAM, NVIDIA GPU (`nvidia-smi`), disk space, uptime, and top resource consumers (RAM / CPU / GPU).
- **Task Manager**: Real-time per-process monitor showing which apps use CPU %, RAM, GPU %, and VRAM (`nvidia-smi pmon`), with sorting, search, GPU-only filter, and Pause/Resume.
- **Boost & RAM**: Real Linux RAM breakdown (Active / Disk Cache / Available / Swap), optional Page Cache Trim (`drop_caches`), Flush DNS (`resolvectl`), and SSD TRIM (`fstrim`).
- **Temp Cleanup**: Safe scanner for thumbnails, Trash, pip/font/Homebrew caches, unused Flatpak runtimes, old systemd journals, optional Browser Cookies, and optional Steam shader cache.
- **App Remove**: Search and uninstall Flatpak apps and Homebrew formulae with confirmation modals.
- **App Update**: Direct in-app updates for Flatpak, Homebrew, and Bazzite OS (`rpm-ostree`) with live progress in Activity Log (no confirmation popups, no Konsole windows).
- **Startup Apps**: Manage login apps in `~/.config/autostart` (enable/disable, add from installed apps, or remove).
- **Tweaks & Health**: Switch Bazzite `tuned-adm` power profiles, check Secure Boot & Universal Blue MOK status, view kernel VM tunables, failed services, and `rpm-ostree status`.
- **Settings**: Themes, gauge/line meters, Start on Login toggle, Auto RAM Trim (% threshold), Program Updates (`v1.1`), and optional Discord Rich Presence.

## Safety

- Binds strictly to `127.0.0.1` with a random per-session auth token.
- Never uses `dnf` or modifies read-only `/usr`.
- Every modifying action shows the exact command and asks for confirmation first.
- Privileged actions (cache drop, `fstrim`, journal vacuum) prompt via `pkexec`.
