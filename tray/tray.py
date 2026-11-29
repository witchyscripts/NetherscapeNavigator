#!/usr/bin/env python3
"""System tray icon for Netherscape Navigator (StatusNotifierItem via Ayatana AppIndicator).

Shows whether the map is live, and offers: open the map, restart the
service, quit the tray icon. Polls the local server every 2 seconds.
"""
import json
import os
import subprocess
import urllib.request

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("AyatanaAppIndicator3", "0.1")
from gi.repository import AyatanaAppIndicator3 as AppIndicator, GLib, Gtk  # noqa: E402

URL = "http://127.0.0.1:8777/"
ICONS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons")


def status():
    """(live, text) for the menu's status line."""
    try:
        with urllib.request.urlopen(URL + "state", timeout=1) as r:
            s = json.load(r)
    except Exception:
        return False, "Netherscape Navigator isn't running"
    if not s.get("ok"):
        msg = s.get("status", "")
        if "not visible" in msg:
            return False, "Waiting for WoW"
        if "strip not found" in msg:
            return False, "WoW open, strip not found"
        return False, msg[:60] or "Not live"
    where = s.get("zone") or "Unknown"
    if s.get("hasPos"):
        where += f"  {s['x'] * 100:.1f}, {s['y'] * 100:.1f}"
    return True, f"Live: {where}"


class Tray:
    def __init__(self):
        self.ind = AppIndicator.Indicator.new_with_path(
            "netherscape-navigator", "netherscape-idle", AppIndicator.IndicatorCategory.APPLICATION_STATUS, ICONS)
        self.ind.set_status(AppIndicator.IndicatorStatus.ACTIVE)
        self.ind.set_title("Netherscape Navigator")

        menu = Gtk.Menu()
        self.status_item = Gtk.MenuItem(label="Starting…")
        self.status_item.set_sensitive(False)
        menu.append(self.status_item)
        menu.append(Gtk.SeparatorMenuItem())
        open_item = Gtk.MenuItem(label="Open map")
        open_item.connect("activate", lambda *_: subprocess.Popen(["xdg-open", URL]))
        menu.append(open_item)
        restart = Gtk.MenuItem(label="Restart Netherscape Navigator")
        restart.connect("activate", lambda *_: subprocess.Popen(
            ["systemctl", "--user", "restart", "netherscape-navigator.service"]))
        menu.append(restart)
        menu.append(Gtk.SeparatorMenuItem())
        quit_item = Gtk.MenuItem(label="Quit tray icon")
        quit_item.connect("activate", lambda *_: Gtk.main_quit())
        menu.append(quit_item)
        menu.show_all()
        self.ind.set_menu(menu)
        self.ind.set_secondary_activate_target(open_item)   # middle-click opens the map

        self.live = None
        self.refresh()
        GLib.timeout_add_seconds(2, self.refresh)

    def refresh(self):
        live, text = status()
        self.status_item.set_label(text)
        if live != self.live:
            self.live = live
            self.ind.set_icon_full("netherscape-live" if live else "netherscape-idle", "Netherscape Navigator " + ("live" if live else "idle"))
        return True


if __name__ == "__main__":
    Tray()
    Gtk.main()
