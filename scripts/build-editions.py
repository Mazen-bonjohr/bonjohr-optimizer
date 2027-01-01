#!/usr/bin/env python3
"""Parity checker and edition packager for Bonjohr Optimizer (Bazzite & Windows).

Keeps a single source of truth on `main` while producing two clean, OS-specific
packages with zero cross-OS clutter and guaranteed version/changelog parity.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import io
import py_compile
import re
import sys
import tarfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = ROOT / "dist"

BAZZITE_FILES = (
    "app.py",
    "tray_helper.py",
    "launch.sh",
    "icon-512.png",
    "icon-kde.png",
    "icon.svg",
    "README.md",
)

WINDOWS_FILES = (
    "app_win.py",
    "Bonjohr Optimizer.exe",
    "Start Bonjohr Optimizer.bat",
    "launch.bat",
    "launch_win.ps1",
    "sync.bat",
    "icon.ico",
    "icon-512.png",
    "icon.svg",
    "README.md",
)

EXECUTABLE_NAMES = {"launch.sh", "tray_helper.py", "install.sh"}

INSTALL_SH = """#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
chmod +x "$APP_DIR/launch.sh" "$APP_DIR/tray_helper.py"

DESKTOP_FILE="$HOME/.local/share/applications/bonjohr-optimizer.desktop"
mkdir -p "$(dirname "$DESKTOP_FILE")"
cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Type=Application
Name=Bonjohr Optimizer
Comment=Bazzite-native performance, cleanup, update, and system tweak dashboard
Exec=$APP_DIR/launch.sh
Icon=$APP_DIR/icon-kde.png
Terminal=false
Categories=System;Utility;
StartupNotify=true
EOF

command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$HOME/.local/share/applications" || true
echo "Installed Bonjohr Optimizer desktop entry -> $DESKTOP_FILE"
echo "Run it from your KDE menu or with: $APP_DIR/launch.sh"
"""


def _extract_constants(py_path: Path) -> dict[str, object]:
    tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
    wanted = {"APP_VERSION", "APP_VERSION_LABEL", "APP_CHANGELOG"}
    out: dict[str, object] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id in wanted:
                    out[tgt.id] = ast.literal_eval(node.value)
    return out


LINUX_ONLY_ROUTES = {
    "/api/app/restart",
}
WINDOWS_ONLY_ROUTES = {
    "/api/antivirus/enable-realtime",
    "/api/antivirus/scan",
    "/api/antivirus/status",
    "/api/antivirus/update",
    "/api/app/relaunch-admin",
    "/api/app/update-stage",
    "/api/runtimes/install",
    "/api/runtimes/status",
    "/api/telemetry/consent",
    "/api/telemetry/status",
    "/api/tweaks/winutil",
    "/api/vpn/creds/delete",
    "/api/vpn/import-dialog",
    "/api/vpn/install-openvpn",
    "/api/win/bloat/remove",
    "/api/win/bloat/status",
    "/api/win/repair",
}


def check_parity() -> str:
    app_py = ROOT / "app.py"
    win_py = ROOT / "app_win.py"
    tray_py = ROOT / "tray_helper.py"

    py_targets = [app_py, win_py, tray_py] + _iter_tree("core")
    for p in py_targets:
        py_compile.compile(str(p), doraise=True)

    lin = _extract_constants(app_py)
    win = _extract_constants(win_py)

    errors: list[str] = []
    for key in ("APP_VERSION", "APP_VERSION_LABEL", "APP_CHANGELOG"):
        if lin.get(key) != win.get(key):
            errors.append(f"Mismatch in {key}: app.py={lin.get(key)!r} vs app_win.py={win.get(key)!r}")

    if not lin.get("APP_VERSION"):
        errors.append("Missing APP_VERSION in app.py")

    lin_routes = set(re.findall(r'path\s*==\s*["\'](/api/[^"\']+)["\']', app_py.read_text(encoding="utf-8", errors="ignore")))
    win_routes = set(re.findall(r'path\s*==\s*["\'](/api/[^"\']+)["\']', win_py.read_text(encoding="utf-8", errors="ignore")))
    only_lin = sorted((lin_routes - win_routes) - LINUX_ONLY_ROUTES)
    only_win = sorted((win_routes - lin_routes) - WINDOWS_ONLY_ROUTES)
    if only_lin:
        errors.append(f"Routes only in app.py (add to app_win.py or LINUX_ONLY_ROUTES): {only_lin}")
    if only_win:
        errors.append(f"Routes only in app_win.py (add to app.py or WINDOWS_ONLY_ROUTES): {only_win}")

    if errors:
        for e in errors:
            print(f"[PARITY ERROR] {e}", file=sys.stderr)
        raise SystemExit(1)

    version = str(lin["APP_VERSION"])
    print(f"[PARITY OK] app.py and app_win.py match (version {version}, {len(lin_routes & win_routes)} shared API routes)")
    return version


def _iter_tree(rel_dir: str) -> list[Path]:
    base = ROOT / rel_dir
    if not base.is_dir():
        return []
    out: list[Path] = []
    for p in sorted(base.rglob("*")):
        if not p.is_file():
            continue
        if "__pycache__" in p.parts or p.suffix in (".pyc", ".pyo"):
            continue
        out.append(p)
    return out


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def build_bazzite(tag: str) -> Path:
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    out_path = DIST_DIR / f"Bonjohr-Optimizer-Bazzite-{tag}.tar.gz"
    prefix = "Bonjohr-Optimizer-Bazzite"
    now = int(time.time())

    with tarfile.open(out_path, "w:gz") as tf:
        def add_bytes(arcname: str, data: bytes, mode: int = 0o644) -> None:
            ti = tarfile.TarInfo(name=f"{prefix}/{arcname}")
            ti.size = len(data)
            ti.mode = mode
            ti.mtime = now
            tf.addfile(ti, io.BytesIO(data))

        for name in BAZZITE_FILES:
            p = ROOT / name
            if not p.is_file():
                raise SystemExit(f"Missing required Bazzite file: {name}")
            mode = 0o755 if name in EXECUTABLE_NAMES else 0o644
            add_bytes(name, p.read_bytes(), mode=mode)

        for rel_dir in ("core", "web"):
            for p in _iter_tree(rel_dir):
                rel = p.relative_to(ROOT).as_posix()
                add_bytes(rel, p.read_bytes(), mode=0o644)

        add_bytes("install.sh", INSTALL_SH.encode("utf-8"), mode=0o755)
        add_bytes("VERSION.txt", f"{tag}\nedition=bazzite\n".encode("utf-8"), mode=0o644)

    print(f"[BUILT] {out_path} ({out_path.stat().st_size // 1024} KiB)")
    return out_path


def build_windows(tag: str) -> Path:
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    out_path = DIST_DIR / f"Bonjohr-Optimizer-Windows-{tag}-src.zip"
    prefix = "Bonjohr-Optimizer-Windows"

    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for name in WINDOWS_FILES:
            p = ROOT / name
            if not p.is_file():
                raise SystemExit(f"Missing required Windows file: {name}")
            zf.write(p, arcname=f"{prefix}/{name}")

        for rel_dir in ("core", "web", "tools"):
            for p in _iter_tree(rel_dir):
                rel = p.relative_to(ROOT).as_posix()
                zf.write(p, arcname=f"{prefix}/{rel}")

        zf.writestr(f"{prefix}/VERSION.txt", f"{tag}\nedition=windows\n")

    print(f"[BUILT] {out_path} ({out_path.stat().st_size // 1024} KiB)")
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Check parity and build Bazzite & Windows editions.")
    parser.add_argument("--edition", choices=("all", "bazzite", "windows"), default="all")
    parser.add_argument("--tag", default="", help="Version tag for filenames (defaults to v<APP_VERSION>)")
    parser.add_argument("--check-only", action="store_true", help="Only run parity and syntax checks")
    args = parser.parse_args()

    version = check_parity()
    if args.check_only:
        return

    tag = args.tag.strip() or f"v{version}"
    built: list[Path] = []
    if args.edition in ("all", "bazzite"):
        built.append(build_bazzite(tag))
    if args.edition in ("all", "windows"):
        built.append(build_windows(tag))

    sums_path = DIST_DIR / ("SHA256SUMS.txt" if args.edition == "all" else f"SHA256SUMS-{args.edition}.txt")
    lines = [f"{_sha256(p)}  {p.name}" for p in built]
    sums_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[CHECKSUMS] {sums_path}")


if __name__ == "__main__":
    main()
