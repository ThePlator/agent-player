"""Screenshots and keyboard/mouse input on Wayland, through the desktop's official permission dialogs.

GNOME on Wayland lets no app watch or drive another without the user's consent. The portals
(org.freedesktop.portal.Screenshot and .RemoteDesktop, the same ones screen sharing and remote help use)
ask once; Vesper keeps the remote-desktop permission's restore token in ~/.config/vesper/, so later
sessions start without asking. While Vesper is typing or clicking, GNOME shows its "remote control"
indicator in the top bar; the session closes after two idle minutes.
"""

from __future__ import annotations

import os
import time
import uuid
from pathlib import Path
from urllib.parse import unquote, urlparse

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

BUS_NAME = "org.freedesktop.portal.Desktop"
PATH = "/org/freedesktop/portal/desktop"
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "vesper"


def app_id(cgroup: str | None = None) -> str:
    """The app identity GNOME's portal sees for this process: an app's systemd scope ("app-gnome-com.example.App-42.scope"),
    or "" for anything started from a terminal. A saved remote-desktop permission only works for the identity that saved it."""
    import re
    if cgroup is None:
        try:
            cgroup = Path("/proc/self/cgroup").read_text()
        except OSError:
            return ""
    for unit in reversed(re.findall(r"/(app-[^/\s]+\.(?:scope|service))", cgroup)):
        name = unit[4:].rsplit(".", 1)[0]
        name = name.split("@", 1)[0] if unit.endswith(".service") else name.rsplit("-", 1)[0]
        name = name.replace("\\x2d", "-")
        parts = name.split("-", 1)
        if len(parts) == 2 and parts[0] in ("gnome", "kde", "flatpak", "dbus", "snap", "Hyprland", "sway"):
            name = parts[1]  # the launcher that started it
        if re.fullmatch(r"[A-Za-z_][\w-]*(\.[A-Za-z_][\w-]*)+", name):
            return name
    return ""


def token_file(identity: str | None = None) -> Path:
    """One saved permission per app identity, so Vesper and other launchers don't overwrite each other's."""
    identity = app_id() if identity is None else identity
    return CONFIG / f"remote-desktop-token{'-' + identity if identity else ''}"


TOKEN_FILE = token_file()
IDLE_SECONDS = 120
KEYBOARD, POINTER = 1, 2
BTN_LEFT, BTN_RIGHT, BTN_MIDDLE = 0x110, 0x111, 0x112


class PortalError(Exception):
    pass


class Portal:
    def __init__(self):
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except GLib.Error as e:
            raise PortalError(f"No desktop session bus: {e.message}") from e
        self.sender = self.bus.get_unique_name().lstrip(":").replace(".", "_")
        self.session: str | None = None
        self.streams: list[tuple[int, int, int, int, int]] = []  # (node, x, y, w, h) in logical pixels
        self.last_used = 0.0

    # ---- the request/response dance every portal call uses ----
    def _call(self, iface: str, method: str, signature: str, leading: tuple, opts: dict | None = None, timeout: float = 120) -> dict:
        """Call a portal method whose last argument is an options dict, and wait for its Response signal."""
        token = "vesper" + uuid.uuid4().hex[:12]
        options = dict(opts or {})
        options["handle_token"] = GLib.Variant("s", token)
        request_path = f"/org/freedesktop/portal/desktop/request/{self.sender}/{token}"
        result: dict = {}
        loop = GLib.MainLoop()

        def on_response(_conn, _sender, _path, _iface, _signal, params):
            code, results = params.unpack()
            result["code"], result["results"] = code, results
            loop.quit()

        sub = self.bus.signal_subscribe(BUS_NAME, "org.freedesktop.portal.Request", "Response", request_path,
                                        None, Gio.DBusSignalFlags.NO_MATCH_RULE, on_response)
        timer = None
        try:
            self.bus.call_sync(BUS_NAME, PATH, f"org.freedesktop.portal.{iface}", method,
                               GLib.Variant(f"({signature}a{{sv}})", (*leading, options)), None, Gio.DBusCallFlags.NONE, -1, None)
            timer = GLib.timeout_add_seconds(int(timeout), loop.quit)
            loop.run()
        except GLib.Error as e:
            raise PortalError(f"{iface}.{method}: {e.message}") from e
        finally:
            self.bus.signal_unsubscribe(sub)
            if timer and "code" in result:
                GLib.source_remove(timer)
        if "code" not in result:
            raise PortalError("The permission dialog wasn't answered in time.")
        if result["code"] == 1:
            raise PortalError("You declined the permission, so Vesper can't do that.")
        if result["code"] != 0:
            raise PortalError(f"The desktop refused {iface}.{method}.")
        return result["results"]

    def _direct(self, method: str, args: GLib.Variant) -> None:
        from ..activity import mark
        mark()  # Vesper's own input: not the user taking over
        try:
            self.bus.call_sync(BUS_NAME, PATH, "org.freedesktop.portal.RemoteDesktop", method, args,
                               None, Gio.DBusCallFlags.NONE, 5000, None)
        except GLib.Error as e:
            self.session = None  # the user may have stopped it from the top bar
            raise PortalError(f"Remote control stopped ({e.message}). Try again to restart it.") from e

    # ---- screenshots ----
    def screenshot(self) -> Path:
        """A full-desktop PNG, without any dialog once the user has allowed Vesper (GNOME asks the first time)."""
        res = self._call("Screenshot", "Screenshot", "s", ("",), {"interactive": GLib.Variant("b", False)})
        uri = res.get("uri") or ""
        path = Path(unquote(urlparse(uri).path))
        if not path.is_file():
            raise PortalError("The desktop didn't return a screenshot.")
        return path

    # ---- remote control (keyboard and mouse) ----
    def _start(self) -> None:
        res = self._call("RemoteDesktop", "CreateSession", "", (), {"session_handle_token": GLib.Variant("s", "vesper" + uuid.uuid4().hex[:8])})
        session = res.get("session_handle")
        if not session:
            raise PortalError("The desktop didn't open a remote-control session.")
        devices = {"types": GLib.Variant("u", KEYBOARD | POINTER), "persist_mode": GLib.Variant("u", 2)}
        try:
            token = TOKEN_FILE.read_text().strip()
            if token:
                devices["restore_token"] = GLib.Variant("s", token)
        except OSError:
            pass
        self._call("RemoteDesktop", "SelectDevices", "o", (session,), devices)
        # A screen-cast stream gives clicks absolute positions (the pointer can't be placed without one).
        self._call("ScreenCast", "SelectSources", "o", (session,), {"types": GLib.Variant("u", 1), "multiple": GLib.Variant("b", True)})
        res = self._call("RemoteDesktop", "Start", "os", (session, ""), timeout=180)
        token = res.get("restore_token")
        if token:
            CONFIG.mkdir(parents=True, exist_ok=True)
            TOKEN_FILE.write_text(token)
            os.chmod(TOKEN_FILE, 0o600)
        self.streams = []
        for node, props in res.get("streams") or []:
            x, y = props.get("position") or (0, 0)
            w, h = props.get("size") or (0, 0)
            self.streams.append((node, x, y, w, h))
        self.session = session

    def _ready(self) -> str:
        if not self.session:
            self._start()
        self.last_used = time.monotonic()
        return self.session  # type: ignore[return-value]

    def close_if_idle(self) -> None:
        if self.session and time.monotonic() - self.last_used > IDLE_SECONDS:
            self.close()

    def close(self) -> None:
        if not self.session:
            return
        try:
            self.bus.call_sync(BUS_NAME, self.session, "org.freedesktop.portal.Session", "Close", None, None,
                               Gio.DBusCallFlags.NONE, 3000, None)
        except GLib.Error:
            pass
        self.session = None

    def desktop_size(self) -> tuple[int, int]:
        """The whole desktop in logical pixels (all monitors)."""
        self._ready()
        if not self.streams:
            raise PortalError("The desktop shared no screen, so clicks can't be placed.")
        return max(x + w for _, x, y, w, h in self.streams), max(y + h for _, x, y, w, h in self.streams)

    def key(self, keysym: int, down: bool) -> None:
        self._direct("NotifyKeyboardKeysym", GLib.Variant("(oa{sv}iu)", (self._ready(), {}, keysym, 1 if down else 0)))

    def move(self, x: float, y: float, scale: float = 1.0) -> None:
        """To a point on the desktop, in logical pixels. `scale`: the display scale (physical ÷ logical).

        GNOME places an absolute move in the stream's physical pixels, but the portal only accepts values
        inside the stream's logical size. With 125 % scaling that leaves the right and bottom fifth of the
        screen out of reach, so there the pointer goes to the nearest accepted point and the rest is a
        relative move, which GNOME takes in logical pixels."""
        self._ready()
        for node, sx, sy, w, h in self.streams:
            if not (sx <= x < sx + w and sy <= y < sy + h):
                continue
            px, py = (x - sx) * scale, (y - sy) * scale
            ax, ay = min(px, w - 1), min(py, h - 1)
            self._direct("NotifyPointerMotionAbsolute", GLib.Variant("(oa{sv}udd)", (self.session, {}, node, float(ax), float(ay))))
            if (ax, ay) != (px, py):
                landed_x, landed_y = sx + ax / scale, sy + ay / scale
                self._direct("NotifyPointerMotion", GLib.Variant("(oa{sv}dd)", (self.session, {}, float(x - landed_x), float(y - landed_y))))
            return
        raise PortalError(f"({x:.0f}, {y:.0f}) is off the screen.")

    def button(self, button: int, down: bool) -> None:
        self._direct("NotifyPointerButton", GLib.Variant("(oa{sv}iu)", (self._ready(), {}, button, 1 if down else 0)))

    def scroll(self, steps: int) -> None:
        """Positive scrolls down."""
        self._direct("NotifyPointerAxisDiscrete", GLib.Variant("(oa{sv}ui)", (self._ready(), {}, 0, int(steps))))
