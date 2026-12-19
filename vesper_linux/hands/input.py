"""Typing, keys, clicks, scrolling and screenshots for Vesper's hands, on top of the desktop portals.

Every action first checks the window in front: nothing is typed, pressed or clicked into WhatsApp or
Telegram. A screenshot is refused while one of their windows is open and not minimized (their windows
can't be blacked out until Vesper can see window positions, #15). Keys and clicks that send, post, buy
or delete come with a `reason`, and then wait for the user's yes like the press tool does.
"""

from __future__ import annotations

import base64
import io
import os
import time
from pathlib import Path

from .. import approval, safety
from .budget import PerRequest

SHOT_WIDTH = 1024  # an overview is scaled to this width: about 800 tokens of the agent's context, not 1,900
ZOOM_WIDTH = 1024  # a zoomed region keeps full detail up to this width
SHOTS_PER_REQUEST = 6  # then the agent must read text or ask, instead of looking again and again
SAVE_DIR = Path.home() / "Pictures" / "Screenshots"

KEYS = {
    "return": 0xFF0D, "enter": 0xFF0D, "tab": 0xFF09, "esc": 0xFF1B, "escape": 0xFF1B, "backspace": 0xFF08,
    "delete": 0xFFFF, "del": 0xFFFF, "space": 0x20, "up": 0xFF52, "down": 0xFF54, "left": 0xFF51, "right": 0xFF53,
    "home": 0xFF50, "end": 0xFF57, "pageup": 0xFF55, "pagedown": 0xFF56, "insert": 0xFF63, "menu": 0xFF67,
    "printscreen": 0xFF61, "print": 0xFF61, "capslock": 0xFFE5,
    "ctrl": 0xFFE3, "control": 0xFFE3, "cmd": 0xFFE3, "command": 0xFFE3,  # cmd from Mac habits means Ctrl here
    "shift": 0xFFE1, "alt": 0xFFE9, "option": 0xFFE9, "super": 0xFFEB, "win": 0xFFEB, "meta": 0xFFEB,
    "volumeup": 0x1008FF13, "volumedown": 0x1008FF11, "mute": 0x1008FF12, "playpause": 0x1008FF14,
    "next": 0x1008FF17, "previous": 0x1008FF16, "brightnessup": 0x1008FF02, "brightnessdown": 0x1008FF03,
    **{f"f{n}": 0xFFBE + n - 1 for n in range(1, 13)},
}
MODIFIERS = {0xFFE3, 0xFFE1, 0xFFE9, 0xFFEB}
# Keys that act on the desktop rather than a window, so they need no target app.
DESKTOP_KEYS = {"super", "win", "meta", "volumeup", "volumedown", "mute", "playpause", "next", "previous",
                "brightnessup", "brightnessdown", "printscreen", "print", "alt+tab", "alt+shift+tab", "super+a", "super+v"}
APP_ALIASES = {"chrome": "google chrome", "browser": "chrome", "terminal": "ptyxis", "calculator": "gnome-calculator",
               "files": "nautilus", "settings": "gnome-control-center", "claude": "claude-desktop", "vs code": "code"}


def matches_front(want: str, front: list[str]) -> bool:
    """Is the app or window the agent means ("Google Chrome", "Calculator", "YouTube") the one in front?"""
    want = " ".join(want.lower().split())
    if not want or not front:
        return False
    haystack = " ".join(front).lower()
    names = {want, APP_ALIASES.get(want, want)}
    return any(n in haystack for n in names) or all(w in haystack for w in want.split())


class InputError(Exception):
    pass


def keysym(char: str) -> int:
    code = ord(char)
    if char == "\n":
        return KEYS["return"]
    if char == "\t":
        return KEYS["tab"]
    if 0x20 <= code <= 0x7E or 0xA0 <= code <= 0xFF:
        return code
    return 0x01000000 + code  # X keysyms for any other Unicode character


def parse_keys(combo: str) -> list[int]:
    """"ctrl+shift+t" → keysyms, modifiers first."""
    out = []
    for part in [p.strip().lower() for p in combo.replace(" ", "").split("+") if p.strip()]:
        if part in KEYS:
            out.append(KEYS[part])
        elif len(part) == 1:
            out.append(keysym(part))
        else:
            raise InputError(f"Unknown key “{part}”. Use names like return, esc, tab, up, f5, ctrl+t, alt+tab, super.")
    if not out:
        raise InputError("No keys given.")
    return out


class Input:
    def __init__(self, hands):
        self.hands = hands  # the AT-SPI Hands: tells which window is in front
        self._portal = None
        self.shot_size: tuple[int, int] | None = None  # size of the last screenshot the agent saw
        self.screen_size: tuple[int, int] | None = None  # the screen in physical pixels, from that screenshot
        self.shot_budget = PerRequest(SHOTS_PER_REQUEST)

    @property
    def portal(self):
        if self._portal is None:
            from .portal import Portal, PortalError
            try:
                self._portal = Portal()
            except PortalError as e:
                raise InputError(str(e)) from e
        return self._portal

    def _call(self, fn, *args):
        from .portal import PortalError
        try:
            return fn(*args)
        except PortalError as e:
            raise InputError(str(e)) from e

    # ---- safety ----
    def _front_is_blocked(self) -> bool:
        front = self.hands.front_names()
        return any(safety.mentions_blocked_app(t) for t in front)

    def _target(self, app: str) -> None:
        """Keys go to whichever window is in front, so check it's the one the agent means before typing.
        On Wayland, opening an app or a link often leaves its window behind the current one."""
        front = self.hands.front_names()
        if matches_front(app, front):
            return
        shown = " — ".join(t for t in front if t) or "no window Vesper can see"
        raise InputError(f"Nothing typed: “{app}” isn't the front window ({shown} is), so the keys would have gone there. "
                         f"Bring {app} forward first with switch_window (or, without it, click its window or dock icon in a screenshot), then try again.")

    def _guard(self, reason: str, what: str) -> None:
        if self._front_is_blocked():
            raise InputError(safety.REFUSAL)
        if reason.strip():
            ok, why = approval.request(reason.strip())
            if not ok:
                raise InputError(f"Not done: {why} Don't try another way; tell the user it wasn't done.")

    # ---- keyboard ----
    def type_text(self, text: str, app: str = "") -> str:
        if safety.mentions_blocked_app(text):
            raise InputError(safety.REFUSAL)
        self._guard("", "type")
        self._target(app)
        for char in text:
            sym = keysym(char)
            self._call(self.portal.key, sym, True)
            self._call(self.portal.key, sym, False)
            time.sleep(0.004)
        return f"Typed {len(text)} characters. Read the window or take a screenshot to check."

    def press_keys(self, combo: str, reason: str = "", app: str = "") -> str:
        syms = parse_keys(combo)
        if self._front_is_blocked():
            raise InputError(safety.REFUSAL)
        if combo.replace(" ", "").lower() not in DESKTOP_KEYS:
            self._target(app)
        self._guard(reason, f"press {combo}")
        mods = [s for s in syms if s in MODIFIERS]
        rest = [s for s in syms if s not in MODIFIERS] or mods[-1:]
        mods = [m for m in mods if m not in rest]
        for m in mods:
            self._call(self.portal.key, m, True)
        try:
            for s in rest:
                self._call(self.portal.key, s, True)
                self._call(self.portal.key, s, False)
        finally:
            for m in reversed(mods):
                self._call(self.portal.key, m, False)
        return f"Pressed {combo}."

    # ---- mouse ----
    def _to_desktop(self, x: float, y: float) -> tuple[float, float, float]:
        """Screenshot coordinates → (x, y) in desktop logical pixels, and the display scale."""
        width, height = self._call(self.portal.desktop_size)
        if not self.shot_size or not self.screen_size:
            self.screenshot()  # x, y can only mean a point in a screenshot; take one to know the scale
        scale = self.screen_size[0] / width
        return x * width / self.shot_size[0], y * height / self.shot_size[1], scale

    def click(self, x: float, y: float, count: int = 1, right: bool = False, reason: str = "") -> str:
        self._guard(reason, "click")
        dx, dy, scale = self._to_desktop(x, y)
        self._call(self.portal.move, dx, dy, scale)
        time.sleep(0.05)
        button = 0x111 if right else 0x110
        for _ in range(max(1, min(int(count), 3))):
            self._call(self.portal.button, button, True)
            self._call(self.portal.button, button, False)
            time.sleep(0.06)
        return f"Clicked at ({x:.0f}, {y:.0f}). Take a screenshot or read the window to see the result."

    def drag(self, x1: float, y1: float, x2: float, y2: float, app: str = "") -> str:
        """Press at one point, move to another, release: draw a shape, move a box, resize, select an area."""
        self._guard("", "drag")
        if app:
            self._target(app)
        sx, sy, scale = self._to_desktop(x1, y1)
        ex, ey, _ = self._to_desktop(x2, y2)
        self._call(self.portal.move, sx, sy, scale)
        time.sleep(0.05)
        self._call(self.portal.button, 0x110, True)
        try:
            steps = 12
            for n in range(1, steps + 1):  # in steps, so apps see a real drag, not a jump
                self._call(self.portal.move, sx + (ex - sx) * n / steps, sy + (ey - sy) * n / steps, scale)
                time.sleep(0.015)
        finally:
            self._call(self.portal.button, 0x110, False)
        return f"Dragged from ({x1:.0f}, {y1:.0f}) to ({x2:.0f}, {y2:.0f})."

    def paste_text(self, text: str, app: str) -> str:
        """Put text on the clipboard and paste it into the front app: any language, any length, in one go."""
        from .clipboard import ClipboardError, set_text
        if safety.mentions_blocked_app(text):
            raise InputError(safety.REFUSAL)
        self._guard("", "paste")
        self._target(app)
        try:
            set_text(text)
        except ClipboardError as e:
            raise InputError(str(e)) from e
        time.sleep(0.2)
        self.press_keys("ctrl+v", app=app)
        return f"Pasted {len(text)} characters into {app}."

    def draw_diagram(self, boxes: list, arrows: list, direction: str = "right", colors: dict | None = None, app: str = "Excalidraw",
                     at: list | None = None) -> str:
        """Lay out boxes and arrows and paste them into Excalidraw as one diagram.
        `at`: [x, y] in the latest screenshot where the diagram should be centred (Excalidraw pastes at the pointer)."""
        from . import diagram
        try:
            scene, n_boxes, n_arrows = diagram.build(boxes, arrows, direction, colors)
        except ValueError as e:
            raise InputError(str(e)) from e
        self._target(app)
        self.press_keys("esc", app=app)  # leave any drawing tool, so the paste lands as a diagram
        if at:
            try:
                x, y = float(at[0]), float(at[1])
            except (TypeError, ValueError, IndexError):
                raise InputError("at is [x, y] from the latest screenshot.") from None
            dx, dy, scale = self._to_desktop(x, y)
            self._call(self.portal.move, dx, dy, scale)
        self.paste_text(scene, app)
        return (f"Pasted a diagram: {n_boxes} boxes, {n_arrows} arrows. Take one screenshot to check it; "
                "move things with drag, or paste again to replace (select all with ctrl+a and delete first).")

    def switch_window(self, target: str) -> str:
        """Bring a window to the front by app name, title words or id from list_windows."""
        from . import windows
        if safety.mentions_blocked_app(target):
            raise InputError(safety.REFUSAL)
        layout = windows.state()
        if layout is None:
            raise InputError(windows.NOT_READY)
        allowed = [w for w in layout["windows"] if not w.get("skip_taskbar") and not windows.is_blocked(w)]
        w = windows.find(target, allowed)
        if not w:
            raise InputError(f"No window matches “{target}”. list_windows shows them; open_app starts an app that isn't open.")
        if not windows.activate(w["id"]):
            raise InputError("GNOME didn't bring that window forward. Try list_windows again.")
        time.sleep(0.3)
        return f"{w.get('app') or 'The window'} — {w.get('title') or ''} is in front now."

    def show_app(self, target: str) -> str:
        """Bring an app's window to the front, opening the app first if it isn't open."""
        from . import apps, windows
        if safety.mentions_blocked_app(target):
            raise InputError(safety.REFUSAL)
        layout = windows.state()
        if layout is not None:
            allowed = [w for w in layout["windows"] if not w.get("skip_taskbar") and not windows.is_blocked(w)]
            if windows.find(target, allowed):
                return self.switch_window(target)
        hit = apps.find_launcher(target)
        if not hit:
            raise InputError(f"No open window or installed app called “{target}”.")
        name = hit[1]["name"]
        out = apps.open_app(target)
        if out == safety.REFUSAL:
            raise InputError(out)
        if layout is None:
            return out
        before = {w["id"] for w in layout["windows"]}
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:  # wait for its window, then bring it forward (Wayland opens it behind)
            time.sleep(0.4)
            now = windows.state() or {"windows": []}
            fresh = [w for w in now["windows"] if w["id"] not in before and not windows.is_blocked(w)]
            w = windows.find(name, fresh) or windows.find(target, fresh) or (fresh[-1] if len(fresh) == 1 else None)
            if w:
                windows.activate(w["id"])
                return f"Opened {name}; it's in front now."
        return f"Opened {name}, but its window hasn't appeared yet."

    def scroll(self, amount: int, x: float | None = None, y: float | None = None) -> str:
        self._guard("", "scroll")
        if x is not None and y is not None:
            dx, dy, scale = self._to_desktop(x, y)
            self._call(self.portal.move, dx, dy, scale)
        self._call(self.portal.scroll, int(amount))
        return f"Scrolled {'down' if amount > 0 else 'up'} {abs(int(amount))}."

    # ---- seeing ----
    def _count_shot(self) -> None:
        """Up to SHOTS_PER_REQUEST screenshots per request; the count restarts with each new request."""
        if not self.shot_budget.take():
            raise InputError(f"That's {SHOTS_PER_REQUEST} screenshots for this request, the limit. Each one fills your memory fast. "
                             "Use read_window to read text, or stop and tell the user in one sentence what you couldn't see.")

    def screenshot(self, save: bool = False, region: list | None = None) -> tuple[str, str]:
        """(base64 JPEG, note). `save`: the user asked for a screenshot, so keep the full-size file.
        `region`: [x, y, width, height] in the latest overview's coordinates, returned at full detail."""
        if region is not None:
            if not self.shot_size or not self.screen_size:
                raise InputError("Take a full screenshot first; region is in its coordinates.")
            try:
                rx, ry, rw, rh = (float(v) for v in region)
            except (TypeError, ValueError):
                raise InputError("region is [x, y, width, height].") from None
            if rw <= 0 or rh <= 0:
                raise InputError("region needs a positive width and height.")
        from . import windows
        layout = windows.state()  # with the Shell extension: where each window is, so blocked ones can be blacked out
        if layout is None and any(safety.mentions_blocked_app(t) for t in self.hands.open_window_names()):
            raise InputError("A WhatsApp or Telegram window is open, and Vesper never looks at those. "
                             "Ask the user to minimize it, then take the screenshot again.")
        hide = [w for w in (layout or {}).get("windows", []) if windows.is_blocked(w) and windows.visible(w)]
        self._count_shot()
        from PIL import Image

        path = self._call(self.portal.screenshot)
        zoom = None
        try:
            with Image.open(path) as img:
                img = img.convert("RGB")
                full = img.size
                if hide:  # WhatsApp and Telegram windows become black boxes before anything else sees the image
                    from PIL import ImageDraw
                    mons = layout.get("monitors") or [{"x": 0, "y": 0, "width": full[0], "height": full[1]}]
                    logical_w = max(m["x"] + m["width"] for m in mons)
                    logical_h = max(m["y"] + m["height"] for m in mons)
                    kx, ky = full[0] / logical_w, full[1] / logical_h
                    draw = ImageDraw.Draw(img)
                    for w in hide:
                        draw.rectangle([w["x"] * kx - 2, w["y"] * ky - 2, (w["x"] + w["width"]) * kx + 2, (w["y"] + w["height"]) * ky + 2], fill="black")
                if region is not None:  # crop from the full-detail screen; clicks keep the overview's coordinates
                    k = full[0] / self.shot_size[0]
                    box = (max(0, round(rx * k)), max(0, round(ry * k)), min(full[0], round((rx + rw) * k)), min(full[1], round((ry + rh) * k)))
                    if box[2] <= box[0] or box[3] <= box[1]:
                        raise InputError("That region is off the screen.")
                    img = img.crop(box)
                    if img.width > ZOOM_WIDTH:
                        img = img.resize((ZOOM_WIDTH, round(img.height * ZOOM_WIDTH / img.width)), Image.LANCZOS)
                    zoom = (box[0] / k, box[1] / k, (box[2] - box[0]) / k / img.width)
                else:
                    self.screen_size = full
                    if img.width > SHOT_WIDTH:
                        img = img.resize((SHOT_WIDTH, round(img.height * SHOT_WIDTH / img.width)), Image.LANCZOS)
                    self.shot_size = img.size
                buf = io.BytesIO()
                img.save(buf, "JPEG", quality=80)
                size = img.size
        finally:
            kept = None
            if save:
                SAVE_DIR.mkdir(parents=True, exist_ok=True)
                kept = SAVE_DIR / time.strftime("Vesper screenshot %Y-%m-%d %H-%M-%S.png")
                path.replace(kept)
            else:
                path.unlink(missing_ok=True)
        left = self.shot_budget.left
        if zoom:
            ox, oy, step = zoom
            note = (f"Zoom of [{rx:.0f}, {ry:.0f}, {rw:.0f}, {rh:.0f}] at {size[0]}×{size[1]}. Clicks still use the overview's coordinates: "
                    f"a point (a, b) here is ({ox:.0f} + a×{step:.3f}, {oy:.0f} + b×{step:.3f}) there.")
        else:
            note = (f"Screenshot {size[0]}×{size[1]} (screen {full[0]}×{full[1]}). click and scroll take x, y in this image's "
                    "coordinates. For small text, zoom with region=[x, y, width, height] instead of guessing.")
        note += f" {left} screenshot{'s' if left != 1 else ''} left for this request."
        if hide:
            note += " WhatsApp/Telegram windows are blacked out; never try to look at them."
        if kept:
            note += f" Saved for the user as {kept.name} in Pictures/Screenshots."
        return base64.b64encode(buf.getvalue()).decode(), note

    def idle(self) -> None:
        if self._portal is not None:
            self._portal.close_if_idle()
