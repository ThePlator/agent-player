"""Put text on the clipboard so the agent can paste it, without wl-clipboard installed.

A small GTK 3 helper owns the clipboard through XWayland (GNOME passes it on to Wayland apps such
as Chrome). It keeps the text until something else is copied, or five minutes pass, then exits.
"""

from __future__ import annotations

import os
import subprocess

SYSTEM_PYTHON = "/usr/bin/python3"
HELPER = r'''
import sys
import gi
gi.require_version("Gdk", "3.0")  # GDK 4 is installed too (without GTK 4): pin 3 or the import fails
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk

text = sys.stdin.read()
board = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
board.set_text(text, -1)
armed = []
board.connect("owner-change", lambda *a: Gtk.main_quit() if armed else None)  # someone copied something else
GLib.timeout_add(600, lambda: armed.append(1) and False)
GLib.timeout_add_seconds(300, Gtk.main_quit)
print("ready", flush=True)
Gtk.main()
'''


class ClipboardError(Exception):
    pass


_helper: subprocess.Popen | None = None


def set_text(text: str) -> None:
    global _helper
    if _helper and _helper.poll() is None:
        _helper.terminate()
    if not os.environ.get("DISPLAY"):
        raise ClipboardError("No XWayland display, so Vesper can't use the clipboard here.")
    env = {**os.environ, "GDK_BACKEND": "x11"}
    _helper = subprocess.Popen([SYSTEM_PYTHON, "-W", "ignore", "-c", HELPER], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, env=env, text=True, start_new_session=True)
    assert _helper.stdin and _helper.stdout
    _helper.stdin.write(text)
    _helper.stdin.close()
    if _helper.stdout.readline().strip() != "ready":
        err = (_helper.stderr.read() if _helper.stderr else "").strip().splitlines()
        raise ClipboardError("The clipboard helper didn't start" + (f": {err[-1]}" if err else "."))
    _helper.stderr.close()  # from here on it only waits; nothing should block on its output
