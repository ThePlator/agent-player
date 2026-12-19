"""Windows on GNOME Wayland, through the Vesper Windows Shell extension (vesper_linux/gnome-extension/).

Wayland lets no app list or raise another app's windows; GNOME Shell can, so the extension offers
two calls on the session bus: List and Activate. Without it (not installed, or not loaded until the
next login) everything here returns None and the agent falls back to clicking a window or dock icon.
"""

from __future__ import annotations

import json

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

from .. import safety  # noqa: E402

BUS_NAME = "org.agentplayer.VesperWindows"
PATH = "/org/agentplayer/VesperWindows"
UUID = "vesper-windows@agent-player"
NOT_READY = ("Switching windows needs the Vesper Windows GNOME extension, which isn't running. "
             "It's installed by ./vesper.sh install and starts after the user logs out and back in. "
             "Until then, take a screenshot and click the window or its dock icon.")


def _call(method: str, args: GLib.Variant | None = None, timeout_ms: int = 3000):
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        return bus.call_sync(BUS_NAME, PATH, BUS_NAME, method, args, None, Gio.DBusCallFlags.NO_AUTO_START, timeout_ms, None).unpack()
    except GLib.Error:
        return None


def state() -> dict | None:
    """{"windows": [...], "monitors": [...]}, bottom to top, or None without the extension."""
    out = _call("List")
    if not out:
        return None
    try:
        return json.loads(out[0])
    except ValueError:
        return None


def is_blocked(w: dict) -> bool:
    return any(safety.mentions_blocked_app(str(w.get(k) or "")) for k in ("title", "app", "app_id", "wm_class"))


def visible(w: dict) -> bool:
    return not w.get("minimized") and w.get("on_active_workspace", True)


def listing() -> str | None:
    s = state()
    if s is None:
        return None
    lines = []
    for w in reversed(s["windows"]):  # top first
        if w.get("skip_taskbar") or is_blocked(w):
            continue  # WhatsApp and Telegram are left out entirely
        flags = [f for f, on in (("in front", w.get("focused")), ("minimized", w.get("minimized")),
                                 (f"workspace {w.get('workspace', 0) + 1}", not w.get("on_active_workspace", True))) if on]
        lines.append(f"[{w['id']}] {w.get('app') or w.get('wm_class') or '?'} — {w.get('title') or ''}" + (f" ({', '.join(flags)})" if flags else ""))
    return "\n".join(lines) or "No windows."


def find(target: str, windows: list[dict]) -> dict | None:
    """The window the user means: by id, app name or title words; the topmost match wins."""
    t = " ".join(target.lower().split())
    if not t:
        return None
    if t.isdigit():
        return next((w for w in windows if str(w["id"]) == t), None)
    aliases = {"chrome": "google chrome", "browser": "chrome", "terminal": "ptyxis", "files": "nautilus", "code": "visual studio code"}
    wants = {t, aliases.get(t, t)}
    for w in reversed(windows):  # topmost first
        hay = " ".join(str(w.get(k) or "") for k in ("app", "title", "app_id", "wm_class")).lower()
        if any(x in hay for x in wants) or all(word in hay for word in t.split()):
            return w
    return None


def activate(window_id: int) -> bool:
    out = _call("Activate", GLib.Variant("(u)", (int(window_id),)))
    return bool(out and out[0])
