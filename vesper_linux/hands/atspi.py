"""Read any app's window as an outline of its controls, and press, fill or focus them, through AT-SPI.

The Linux side of `MacTools.tree/press/setValue/focus` in the Mac app. Numbers in [brackets] are
handles; they reset on every read. WhatsApp and Telegram are left out entirely: no line, no handle,
and a refusal if one is asked for. Needs PyGObject (`gi`), which the system Python has.
"""

from __future__ import annotations

import os

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, GLib  # noqa: E402

from .. import approval, safety  # noqa: E402

S = Atspi.StateType
LIMIT = 260  # lines per read
VISITS = 5000
SKIP_APPS = {"gnome-shell", "vesper", "ibus-extension-gtk3", "xdg-desktop-portal-gtk", "evolution-alarm-notify", "update-notifier"}

ACTIONABLE = {"push button", "toggle button", "check box", "radio button", "menu item", "check menu item",
              "radio menu item", "link", "page tab", "combo box", "list item", "table row", "tree item", "spin button",
              "slider", "switch", "entry", "password text", "toggle", "menu button", "button"}
EDITABLE = {"entry", "password text", "text", "spin button", "combo box", "terminal", "document text"}
TEXT = {"label", "static", "heading", "paragraph", "caption", "text", "description term", "description value", "image"}
SHOWN_EMPTY = {"frame", "window", "dialog", "alert", "menu", "page tab list", "tool bar", "file chooser"}
SKIP_ROLES = {"scroll bar", "separator", "redundant object"}


_INVISIBLE = {c: None for c in (0x200B, 0x200C, 0x200D, 0x200E, 0x200F, 0x202A, 0x202B, 0x202C, 0x202D, 0x202E, 0x2066, 0x2067, 0x2068, 0x2069, 0xFEFF)}


class Failure(Exception):
    pass


def _safe(fn, default=None):
    try:
        return fn()
    except (GLib.Error, RuntimeError, TypeError, AttributeError):
        return default


def _clip(text: str | None) -> str:
    text = " ".join((text or "").translate(_INVISIBLE).split())
    return text[:90] + "…" if len(text) > 90 else text


def _has(acc, state) -> bool:
    return bool(_safe(lambda: acc.get_state_set().contains(state), False))


def _children(acc) -> list:
    n = _safe(acc.get_child_count, 0) or 0
    return [c for c in (_safe(lambda i=i: acc.get_child_at_index(i)) for i in range(min(n, 400))) if c is not None]


def _text_of(acc, role: str) -> str:
    if role == "password text":
        return ""  # never read a password
    if _safe(acc.get_text_iface) is None:
        return ""
    # Through the interface class: on the object itself, get_text is Accessible's old, different method.
    n = _safe(lambda: Atspi.Text.get_character_count(acc), 0) or 0
    return _clip(_safe(lambda: Atspi.Text.get_text(acc, 0, min(n, 200)), "") or "") if n else ""


def _app_name(acc) -> str:
    app = _safe(acc.get_application)
    return (_safe(app.get_name, "") if app else "") or ""


class Hands:
    def __init__(self):
        self.handles: dict[int, object] = {}
        self.next_id = 1
        self.limit = LIMIT

    # ---- apps and windows ----
    def _apps(self) -> list:
        desktop = Atspi.get_desktop(0)
        return [a for a in _children(desktop) if (_safe(a.get_name, "") or "").lower() not in SKIP_APPS
                and _safe(a.get_process_id, 0) != os.getpid()]

    @staticmethod
    def _windows(app) -> list:
        return [w for w in _children(app) if _safe(w.get_role_name, "") in ("frame", "window", "dialog", "alert", "file chooser")]

    def _front(self) -> tuple[object, object] | None:
        for app in self._apps():
            for w in self._windows(app):
                if _has(w, S.ACTIVE):
                    return app, w
        return None

    def front_names(self) -> list[str]:
        """The front app's name and its active window's title (for the WhatsApp and Telegram check)."""
        found = self._front()
        if not found:
            return []
        app, window = found
        return [_safe(app.get_name, "") or "", _safe(window.get_name, "") or ""]

    def open_window_names(self) -> list[str]:
        """App name and title of every window that isn't minimized."""
        names = []
        for app in self._apps():
            for w in self._windows(app):
                if not _has(w, S.ICONIFIED):
                    names.append(f"{_safe(app.get_name, '') or ''} — {_safe(w.get_name, '') or ''}")
        return names

    def running_apps(self) -> str:
        front = self._front()
        lines = []
        for app in self._apps():
            name = _safe(app.get_name, "") or "?"
            titles = [_safe(w.get_name, "") or "" for w in self._windows(app)]
            if safety.mentions_blocked_app(name) or not titles:
                continue
            shown = [t for t in titles if t and not safety.mentions_blocked_app(t)]
            mark = "* " if front and front[0] == app else "  "
            lines.append(mark + name + (f" — {'; '.join(_clip(t) for t in shown[:3])}" if shown else ""))
        return "\n".join(lines) or "No apps with windows found."

    def _target(self, app_name: str | None):
        if not app_name:
            found = self._front()
            if not found:
                raise Failure("No window is active (Vesper's own card may have focus). Pass `app`, e.g. Google Chrome.")
            return found
        if safety.mentions_blocked_app(app_name):
            raise Failure(safety.REFUSAL)
        want = app_name.lower().strip()
        best = None
        for app in self._apps():
            name = (_safe(app.get_name, "") or "").lower()
            for w in self._windows(app):
                title = (_safe(w.get_name, "") or "").lower()
                if safety.mentions_blocked_app(title):
                    continue
                if want == name or want in name or (want in title):
                    if _has(w, S.ACTIVE):
                        return app, w
                    best = best or (app, w)
        if not best:
            raise Failure(f"No open window for “{app_name}”. running_apps lists them; open_app starts one.")
        return best

    # ---- reading ----
    def read_window(self, app: str | None = None, find: str | None = None) -> str:
        app_acc, window = self._target(app)
        name = _safe(app_acc.get_name, "") or "?"
        title = _safe(window.get_name, "") or ""
        if safety.mentions_blocked_app(name) or safety.mentions_blocked_app(title):
            raise Failure(safety.REFUSAL)
        return self.read_node(window, f"App: {name} — window “{_clip(title)}”", find)

    def read_node(self, node, header: str, find: str | None = None, limit: int = LIMIT) -> str:
        """An outline of node's controls and text; numbered handles reset on every read."""
        self.handles.clear()
        self.next_id = 1
        self.limit = limit
        lines = [header]
        needle = (find or "").lower().strip() or None
        visits = [0]
        self._walk(node, 0, lines, visits, needle)
        if len(lines) >= self.limit:
            lines.append("… (cut; pass `find` to narrow it)")
        if len(lines) == 1:
            lines.append("(nothing readable: the app may not expose accessibility, or `find` matched nothing; try screenshot)")
        return "\n".join(lines)

    def _walk(self, acc, depth: int, lines: list[str], visits: list[int], needle: str | None) -> None:
        if len(lines) >= self.limit or visits[0] >= VISITS or depth > 40:
            return
        visits[0] += 1
        role = _safe(acc.get_role_name, "") or ""
        if role in SKIP_ROLES:
            return
        if depth > 0 and not _has(acc, S.SHOWING) and role not in ("menu", "menu item"):
            return
        name = _clip(_safe(acc.get_name, "") or "")
        desc = _clip(_safe(acc.get_description, "") or "")
        editable = _has(acc, S.EDITABLE)
        actionable = role in ACTIONABLE or (editable and role in EDITABLE)
        text = " · ".join(t for t in (name, desc if desc != name else "") if t)
        value = ""
        if role in EDITABLE or role in TEXT or (actionable and not text):
            value = _text_of(acc, role)
        if not value and role in ("slider", "spin button", "progress bar", "level bar"):
            v = _safe(acc.get_value_iface)
            cur = _safe(v.get_current_value) if v else None
            value = f"{cur:g}" if isinstance(cur, float) else ""
        kids = _children(acc)
        if actionable and not text:
            inner = []
            for k in kids[:6]:
                inner.append(_clip(_safe(k.get_name, "") or "") or _text_of(k, _safe(k.get_role_name, "") or ""))
            text = " · ".join(t for t in inner if t)[:90]
        is_text = role in TEXT and (text or value)
        shown = False
        if actionable or is_text or role in SHOWN_EMPTY or (text and role not in ("panel", "filler", "section", "grouping")):
            haystack = " ".join((role, text, value)).lower()
            if not safety.mentions_blocked_app(haystack) and (needle is None or needle in haystack):
                line = "  " * min(depth, 12)
                if actionable:
                    hid = self.next_id
                    self.next_id += 1
                    self.handles[hid] = acc
                    line += f"[{hid}] "
                line += role
                if text:
                    line += f" “{text}”"
                if value and value != text:
                    line += f" = {value}"
                if role == "password text":
                    line += " (password)"
                states = [("disabled", actionable and not (_has(acc, S.ENABLED) or _has(acc, S.SENSITIVE))), ("focused", _has(acc, S.FOCUSED)),
                          ("checked", _has(acc, S.CHECKED)), ("selected", _has(acc, S.SELECTED) and role != "page tab list"),
                          ("expanded", _has(acc, S.EXPANDED))]
                flags = [s for s, on in states if on]
                if flags:
                    line += " (" + ", ".join(flags) + ")"
                lines.append(line)
                shown = True
            elif safety.mentions_blocked_app(haystack):
                return  # nothing inside a WhatsApp or Telegram tab, row or link is read either
        if actionable and role not in ("combo box", "menu item", "menu", "page tab", "list item", "tree item", "table row"):
            return  # a button's inner text is already on its line
        for k in kids:
            if len(lines) >= self.limit:
                return
            self._walk(k, depth + (1 if shown else 0), lines, visits, needle)

    # ---- acting ----
    def _element(self, hid: int):
        acc = self.handles.get(hid)
        if acc is None:
            raise Failure(f"No element [{hid}]. Read the window again.")
        app = _app_name(acc)
        if safety.mentions_blocked_app(app):
            raise Failure(safety.REFUSAL)
        return acc

    def _label(self, acc) -> str:
        role = _safe(acc.get_role_name, "") or ""
        name = _safe(acc.get_name, "") or ""
        desc = _safe(acc.get_description, "") or ""
        inner = " ".join(_safe(k.get_name, "") or _text_of(k, _safe(k.get_role_name, "") or "") for k in _children(acc)[:6])
        parts: list[str] = []
        for t in (name, desc, inner):
            if t and t not in parts:
                parts.append(t)
        return " ".join(parts).strip() or role

    def press(self, hid: int, reason: str = "") -> str:
        acc = self._element(hid)
        label = _clip(self._label(acc))
        if safety.mentions_blocked_app(label):
            raise Failure(safety.REFUSAL)
        if safety.consequential_press(label):
            ok, why = approval.request(reason.strip() or f"Press “{label}” in {_app_name(acc) or 'the app'}")
            if not ok:
                raise Failure(f"Not pressed: {why} Don't try another way; tell the user it wasn't done.")
        action = _safe(acc.get_action_iface)
        n = (_safe(action.get_n_actions, 0) or 0) if action else 0
        if n:
            names = [(_safe(lambda i=i: action.get_action_name(i), "") or "").lower() for i in range(n)]
            pick = next((names.index(w) for w in ("click", "press", "activate", "toggle", "jump", "select", "open") if w in names), 0)
            if _safe(lambda: action.do_action(pick), None) is None:
                raise Failure(f"[{hid}] didn't respond to “{names[pick]}”. Read the window again, or click it from a screenshot.")
            return f"Pressed [{hid}] “{label}”. Read the window again to see the result."
        parent = _safe(acc.get_parent)
        sel = _safe(parent.get_selection_iface) if parent else None
        index = _safe(acc.get_index_in_parent, -1)
        if sel is not None and index >= 0 and _safe(lambda: sel.select_child(index), False):
            return f"Selected [{hid}] “{label}”."
        comp = _safe(acc.get_component_iface)
        if comp is not None and _safe(comp.grab_focus, False):
            return f"[{hid}] has no press action; focused it instead. Press return with press_keys if that's what you meant."
        raise Failure(f"[{hid}] “{label}” can't be pressed through accessibility.")

    def set_value(self, hid: int, value: str) -> str:
        acc = self._element(hid)
        role = _safe(acc.get_role_name, "") or ""
        if role in ("slider", "spin button", "scroll bar"):
            v = _safe(acc.get_value_iface)
            try:
                number = float(value)
            except ValueError:
                raise Failure(f"[{hid}] is a {role}; give a number.") from None
            if v is not None and _safe(lambda: v.set_current_value(number), False):
                return f"Set [{hid}] to {number:g}."
        edit = _safe(acc.get_editable_text_iface)
        if edit is not None and _safe(lambda: edit.set_text_contents(value), False):
            return f"Set [{hid}]{'' if role == 'password text' else ' to “' + _clip(value) + '”'}."
        raise Failure(f"[{hid}] ({role}) can't be set through accessibility. Focus it and type instead.")

    def focus(self, hid: int) -> str:
        acc = self._element(hid)
        comp = _safe(acc.get_component_iface)
        if comp is not None and _safe(comp.grab_focus, False):
            return f"Focused [{hid}]."
        raise Failure(f"[{hid}] can't take focus.")
