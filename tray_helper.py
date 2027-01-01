#!/usr/bin/env python3
"""Optional lightweight KDE/GTK system tray icon for Bonjohr Optimizer (uses system /usr/bin/python3)."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.request

try:
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("AppIndicator3", "0.1")
    from gi.repository import AppIndicator3, GLib, Gtk
except Exception as exc:
    print(f"Tray unavailable: {exc}", file=sys.stderr)
    sys.exit(1)


def api_post(port: int, token: str, path: str, body: dict | None = None) -> dict:
    data = json.dumps(body or {}).encode("utf-8")
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=data,
        headers={"Content-Type": "application/json", "X-Bonjohr-Token": token},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read().decode("utf-8"))


def api_get(port: int, token: str, path: str) -> bool:
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}",
            headers={"X-Bonjohr-Token": token},
        )
        with urllib.request.urlopen(req, timeout=3) as r:
            return r.status == 200
    except Exception:
        return False


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--token", required=True)
    parser.add_argument("--icon", required=True)
    parser.add_argument("--launcher", required=True)
    args = parser.parse_args()

    indicator = AppIndicator3.Indicator.new(
        "bonjohr-optimizer",
        args.icon,
        AppIndicator3.IndicatorCategory.APPLICATION_STATUS,
    )
    indicator.set_status(AppIndicator3.IndicatorStatus.ACTIVE)
    indicator.set_title("Bonjohr Optimizer")

    menu = Gtk.Menu()

    item_open = Gtk.MenuItem(label="Open Bonjohr Optimizer")
    def on_open(_widget):
        try:
            subprocess.Popen([args.launcher, "--reopen"], start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass
    item_open.connect("activate", on_open)
    menu.append(item_open)

    item_trim = Gtk.MenuItem(label="Trim RAM Now")
    def on_trim(_widget):
        try:
            api_post(args.port, args.token, "/api/boost/action", {"action": "drop_caches"})
        except Exception:
            pass
    item_trim.connect("activate", on_trim)
    menu.append(item_trim)

    item_gm = Gtk.MenuItem(label="Game Mode Boost")
    def on_gm(_widget):
        try:
            api_post(
                args.port,
                args.token,
                "/api/gamemode/run",
                {"power_profile": True, "trim_ram": True, "flush_dns": True, "close_pids": []},
            )
        except Exception:
            pass
    item_gm.connect("activate", on_gm)
    menu.append(item_gm)

    menu.append(Gtk.SeparatorMenuItem())

    item_quit = Gtk.MenuItem(label="Quit Bonjohr Optimizer")
    def on_quit(_widget):
        try:
            api_post(args.port, args.token, "/api/shutdown", {})
        except Exception:
            pass
        Gtk.main_quit()
    item_quit.connect("activate", on_quit)
    menu.append(item_quit)

    menu.show_all()
    indicator.set_menu(menu)

    def heartbeat() -> bool:
        if not api_get(args.port, args.token, "/api/settings/app"):
            Gtk.main_quit()
            return False
        return True

    GLib.timeout_add_seconds(5, heartbeat)
    Gtk.main()


if __name__ == "__main__":
    main()
