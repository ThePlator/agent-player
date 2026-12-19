"""Vesper in the user's own Chrome: tabs, page text and navigation, through Chrome's accessibility view.

Chrome shows its tab strip and each page to accessibility tools when it runs with
--force-renderer-accessibility (Vesper's Chrome launcher adds it). Everything happens in the Chrome
the user already uses, with their logins: no second profile and no remote debugging. Tabs and pages
of WhatsApp and Telegram are never listed, switched to or read.
"""

from __future__ import annotations

from .. import safety
from .atspi import Failure, Hands, _children, _has, _safe, _text_of, S

BROWSERS = ("google chrome", "chromium", "brave", "microsoft edge", "vivaldi", "opera")
NOT_EXPOSED = ("Chrome isn't showing its pages to Vesper: it was started without the accessibility flag (for example, "
               "WhatsApp Web opened Chrome first). Ask the user to quit Chrome (Ctrl+Shift+Q) and open it again from the dock.")


def _descendants(node, role: str, stop_at: str | None = None, depth: int = 0, out: list | None = None) -> list:
    """Every `role` below node, not looking inside `stop_at` (a web page, so page widgets aren't browser tabs)."""
    out = [] if out is None else out
    if depth > 80:
        return out
    for c in _children(node):
        r = _safe(c.get_role_name, "")
        if r == role:
            out.append(c)
        elif r != stop_at:
            _descendants(c, role, stop_at, depth + 1, out)
    return out


class Browser:
    def __init__(self, hands: Hands):
        self.hands = hands

    def _frames(self) -> list[tuple[object, object]]:
        """(app, window) for every browser window that isn't WhatsApp or Telegram, the active one first."""
        found = []
        for app in self.hands._apps():
            if (_safe(app.get_name, "") or "").lower() not in BROWSERS:
                continue
            for w in self.hands._windows(app):
                if not safety.mentions_blocked_app(_safe(w.get_name, "") or ""):
                    found.append((app, w))
        found.sort(key=lambda aw: not _has(aw[1], S.ACTIVE))
        return found

    def _tabs(self, frame) -> list:
        lists = _descendants(frame, "page tab list", stop_at="document web")
        return [t for tl in lists for t in _descendants(tl, "page tab", stop_at="document web")]

    def tabs(self) -> str:
        frames = self._frames()
        if not frames:
            raise Failure("No Chrome window is open. open_app Chrome, or open_link a page.")
        lines, n = [], 0
        for _, frame in frames:
            tabs = self._tabs(frame)
            if not tabs:
                continue
            lines.append(f"Window “{(_safe(frame.get_name, '') or '').removesuffix(' - Google Chrome')[:60]}”:")
            for t in tabs:
                title = _safe(t.get_name, "") or ""
                n += 1
                if safety.mentions_blocked_app(title):
                    continue  # WhatsApp and Telegram tabs are left out entirely
                lines.append(f"  [{n}] {title[:90]}" + (" (active)" if _has(t, S.SELECTED) else ""))
        if not lines:
            raise Failure(NOT_EXPOSED)
        return "\n".join(lines)

    def _find_tab(self, target: str):
        t = " ".join(target.lower().split())
        n = 0
        for _, frame in self._frames():
            for tab in self._tabs(frame):
                n += 1
                title = (_safe(tab.get_name, "") or "")
                if safety.mentions_blocked_app(title):
                    continue
                if t == str(n) or (t and (t in title.lower() or all(w in title.lower() for w in t.split()))):
                    return frame, tab, title
        return None

    def switch_tab(self, target: str) -> str:
        if safety.mentions_blocked_app(target):
            raise Failure(safety.REFUSAL)
        hit = self._find_tab(target)
        if not hit:
            raise Failure(f"No Chrome tab matches “{target}”. browser_tabs lists them.")
        frame, tab, title = hit
        self._raise(frame)
        action = _safe(tab.get_action_iface)
        if not action or not _safe(lambda: action.do_action(0), False):
            raise Failure("Chrome didn't switch to that tab.")
        return f"Switched to “{title[:80]}”."

    def close_tab(self, target: str) -> str:
        hit = self._find_tab(target)
        if not hit:
            raise Failure(f"No Chrome tab matches “{target}”. browser_tabs lists them.")
        _, tab, title = hit
        close = next((b for b in _descendants(tab, "push button") if "close" in (_safe(b.get_name, "") or "").lower()), None)
        action = _safe(close.get_action_iface) if close else None
        if not action or not _safe(lambda: action.do_action(0), False):
            raise Failure("That tab has no close button Vesper can press. Switch to it and press ctrl+w (app=Google Chrome).")
        return f"Closed “{title[:80]}”."

    def _raise(self, frame) -> None:
        """Bring this Chrome window to the front through the Vesper Windows extension, when it's running."""
        from . import windows
        layout = windows.state()
        if not layout:
            return
        title = (_safe(frame.get_name, "") or "").lower()
        w = next((w for w in layout["windows"] if (w.get("title") or "").lower() == title and not windows.is_blocked(w)), None)
        if w and not w.get("focused"):
            windows.activate(w["id"])

    def address(self, frame) -> str:
        bar = next((e for e in _descendants(frame, "entry", stop_at="document web")
                    if "address" in (_safe(e.get_name, "") or "").lower()), None)
        return _text_of(bar, "entry") if bar else ""

    def read_page(self, find: str | None = None, tab: str | None = None) -> str:
        """The active tab's page as text, with [handles] for press, set_value and focus."""
        if tab:
            self.switch_tab(tab)
        frames = self._frames()
        if not frames:
            raise Failure("No Chrome window is open.")
        _, frame = frames[0]
        url = self.address(frame)
        docs = [d for d in _descendants(frame, "document web") if _has(d, S.SHOWING)]
        if not docs:
            raise Failure(NOT_EXPOSED)
        doc = docs[0]
        title = _safe(doc.get_name, "") or ""
        if safety.mentions_blocked_app(title) or safety.mentions_blocked_app(url):
            raise Failure(safety.REFUSAL)
        return self.hands.read_node(doc, f"Page “{title[:80]}” — {url[:120]}", find, limit=450)

    def go(self, url: str, input_, new_tab: bool = False) -> str:
        """Open url in the user's Chrome: in the current tab, or a new one. Uses the address bar like a person."""
        url = url.strip()
        if url and "://" not in url and "." in url.split("/")[0]:
            url = "https://" + url
        if not safety.allows_url(url) or not url.lower().startswith(("http://", "https://")):
            raise Failure(safety.REFUSAL if safety.mentions_blocked_app(url) else "Only web pages (https://…) can be opened.")
        frames = self._frames()
        if not frames:
            raise Failure("No Chrome window is open: use open_link for the first page.")
        self._raise(frames[0][1])
        app = "Google Chrome"
        input_.press_keys("ctrl+t" if new_tab else "ctrl+l", app=app)
        input_.paste_text(url, app=app)
        input_.press_keys("return", app=app)
        return f"Opening {url} in {'a new tab' if new_tab else 'the current tab'}. read_page in a moment to see it."
