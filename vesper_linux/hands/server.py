"""`python -m vesper_linux hands`: a tool server (MCP over stdio) that gives Vesper's computer agent hands.

Same tool names and arguments as the Mac app's `MacServer.swift`, so the agent instructions carry
over. One call at a time: two presses must never interleave. Run it with the system Python
(`/usr/bin/python3`), which has PyGObject for AT-SPI.
"""

from __future__ import annotations

import json
import sys

from .. import safety
from .budget import PerRequest

TABS_PER_REQUEST = 2  # every open_link of a web page is a new Chrome tab; research shouldn't pile them up


def _tool(name: str, description: str, props: dict, required: tuple = ()) -> dict:
    return {"name": name, "description": description, "inputSchema": {"type": "object", "properties": props, "required": list(required)}}


def _s(d: str) -> dict:
    return {"type": "string", "description": d}


def _i(d: str) -> dict:
    return {"type": "integer", "description": d}


TOOLS = [
    _tool("read_window", "Read the active window of the front app (or of a named running app) as an outline of its controls and text. "
          "Numbers in [brackets] are handles for press, set_value and focus; they reset on every read, so read again after anything changes. "
          "Use `find` to list only lines containing a word.",
          {"app": _s("Running app name or window title, e.g. Google Chrome, Settings. Default: the active window."),
           "find": _s("Only lines containing this text, case-insensitive.")}),
    _tool("press", "Press a button, checkbox, switch, tab, menu item or link, or select a row, by its [handle] from read_window. "
          "Pressing Send, Buy, Delete, Install, Sign out and similar asks the user first and waits for their yes.",
          {"id": _i("Handle from the latest read_window."),
           "reason": _s("What this press does, in plain words the user will hear when asked to approve, e.g. "
                        "“Send the email to Nisha saying we meet at 5”. Required for send, buy, delete and similar.")}, ("id",)),
    _tool("set_value", "Set the text of a text field or search box, or a slider's number, by its [handle].",
          {"id": _i("Handle."), "value": _s("New value.")}, ("id", "value")),
    _tool("focus", "Put keyboard focus on an element by its [handle].", {"id": _i("Handle.")}, ("id",)),
    _tool("open_app", "Open an installed app by name, e.g. Settings, Chrome, Files, Terminal, Calculator.",
          {"name": _s("App name or launcher id.")}, ("name",)),
    _tool("open_link", "Open a web page in the default browser (always a NEW tab; at most 2 per request), a file path, a mailto: draft, or a Settings panel (settings:bluetooth, settings:display, settings:sound). Only to show the user something; to look things up use WebSearch, WebFetch or gh, which open no tabs.",
          {"url": _s("The link.")}, ("url",)),
    _tool("running_apps", "List open apps and their window titles; * marks the front one.", {}),
    _tool("browser_tabs", "List the tabs in the user's Chrome windows: [n] title, (active) marks the one showing.", {}),
    _tool("switch_tab", "Show a Chrome tab: by title words (\"Gmail\", \"pull request\") or [n] from browser_tabs. Brings Chrome to the front.",
          {"target": _s("Tab title words or number.")}, ("target",)),
    _tool("read_page", "Read the web page in Chrome's active tab as text, with [handles] for press (links, buttons), focus and set_value. "
          "Much cheaper and more exact than a screenshot for any web page.",
          {"find": _s("Only lines containing this text."), "tab": _s("Switch to this tab first (title words or number).")}),
    _tool("browser_go", "Open a web address in the user's Chrome, in the current tab (default) or a new tab, through the address bar. "
          "Prefer this to open_link once Chrome is open: it doesn't pile up tabs.",
          {"url": _s("https://… address, or a search URL."), "new_tab": {"type": "boolean", "description": "Open in a new tab instead of the current one."}}, ("url",)),
    _tool("close_tab", "Close a Chrome tab by title words or [n] from browser_tabs.", {"target": _s("Tab title words or number.")}, ("target",)),
    _tool("list_windows", "List every window, top first: [id] app — title, with which is in front and which are minimized or on another workspace.", {}),
    _tool("show_app", "Bring an app to the front: switch to its window if it's open, otherwise open it and bring its new window forward. "
          "The quickest way to answer \"open X\" / \"X dikhao\".", {"target": _s("App name or window title words, e.g. Chrome, Terminal, Calculator.")}, ("target",)),
    _tool("switch_window", "Bring a window to the front (unminimizing it and switching workspace if needed): by app name (Chrome, Terminal), "
          "title words (\"Gmail\", \"agent-player\") or [id] from list_windows. Do this before typing into an app that isn't in front.",
          {"target": _s("App name, title words, or window id.")}, ("target",)),
    _tool("type_text", "Type text into whatever has keyboard focus (click or focus the field first). Works in any app, Chrome included.",
          {"text": _s("Text to type. \\n presses Return."),
           "app": _s("The app or window you're typing into, as running_apps names it (e.g. Google Chrome, Calculator). "
                     "If it isn't the front window, nothing is typed.")}, ("text", "app")),
    _tool("press_keys", "Press a key or shortcut in the front app, e.g. return, esc, tab, ctrl+t, ctrl+l, alt+tab, ctrl+shift+n, down, f5, super, volumeup. "
          "If the key sends, posts, buys or deletes something (Return in a message box, ctrl+enter to send), give `reason`: the user is asked first.",
          {"keys": _s("Keys joined with +."), "reason": _s("Only when the key sends, posts, buys or deletes: what will happen, in words the user will hear."),
           "app": _s("The app or window the keys are for (e.g. Google Chrome). If it isn't the front window, nothing is pressed. "
                     "Not needed for desktop keys: super, alt+tab, volume, brightness, media keys.")}, ("keys",)),
    _tool("click", "Click at a point from the latest screenshot (x, y in that image's pixels). "
          "If the click sends, posts, buys or deletes something, give `reason`: the user is asked first.",
          {"x": {"type": "number", "description": "X in the screenshot."}, "y": {"type": "number", "description": "Y in the screenshot."},
           "count": _i("1 for a click, 2 for a double click."), "right": {"type": "boolean", "description": "Right click."},
           "reason": _s("Only when the click sends, posts, buys or deletes: what will happen, in words the user will hear.")}, ("x", "y")),
    _tool("drag", "Press at one point, move to another and release (x, y from the latest screenshot): draw or move a shape, resize, select an area.",
          {"x1": {"type": "number"}, "y1": {"type": "number"}, "x2": {"type": "number"}, "y2": {"type": "number"},
           "app": _s("The app you're dragging in; if given, it must be the front window.")}, ("x1", "y1", "x2", "y2")),
    _tool("paste_text", "Put text on the clipboard and paste it (ctrl+v) into the front app. Faster than type_text for long text, and works for any language (Hindi, emoji).",
          {"text": _s("Text to paste."), "app": _s("The app you're pasting into; it must be the front window.")}, ("text", "app")),
    _tool("draw_diagram", "Draw an architecture or flow diagram in Excalidraw in one step: give box names and arrows; it lays them out, "
          "builds Excalidraw's own format and pastes it. Excalidraw must be the front window. Prefer this to drawing with drag.",
          {"boxes": {"type": "array", "items": {"type": "string"}, "description": "Box labels, e.g. [\"Client\", \"API Gateway\", \"Backend\", \"Database\"]."},
           "arrows": {"type": "array", "items": {"type": "object", "properties": {"from": {"type": "string"}, "to": {"type": "string"}, "label": {"type": "string"}}},
                      "description": "Arrows between boxes by label, with an optional label on the arrow."},
           "direction": {"type": "string", "enum": ["right", "down"], "description": "Flow left-to-right (default) or top-to-bottom."},
           "colors": {"type": "object", "description": "Optional fill per box label, e.g. {\"Database\": \"#ffec99\"}."},
           "app": _s("Window title to expect in front. Default: Excalidraw."),
           "at": {"type": "array", "items": {"type": "number"}, "description": "[x, y] in the latest screenshot to centre the diagram on: pick empty canvas, or it lands under the pointer."}}, ("boxes", "arrows")),
    _tool("scroll", "Scroll the front window, or at a point from the latest screenshot. Positive amount scrolls down.",
          {"amount": _i("Steps; negative scrolls up."), "x": {"type": "number", "description": "Optional X."},
           "y": {"type": "number", "description": "Optional Y."}}, ("amount",)),
    _tool("screenshot", "See the screen (1024 px wide). Costly: read_window first; at most 6 per request. Use when read_window can't describe something visual, or before clicking by position. "
          "Set save when the user asked for a screenshot, so it's kept in their Pictures/Screenshots.",
          {"save": {"type": "boolean", "description": "Keep the screenshot for the user."},
           "region": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4,
                      "description": "Zoom: [x, y, width, height] in the latest full screenshot's coordinates, returned at full detail."}}),
]


class Server:
    def __init__(self):
        from .atspi import Hands
        from .input import Input
        from .browser import Browser
        self.hands = Hands()
        self.input = Input(self.hands)
        self.browser = Browser(self.hands)
        self.tabs = PerRequest(TABS_PER_REQUEST)

    def call(self, name: str, a: dict) -> dict:
        def text(s: str, error: bool = False) -> dict:
            return {"content": [{"type": "text", "text": s}], "isError": error}

        # Caught here too in case the words reach a tool by a route the hook didn't see.
        if safety.mentions_blocked_app(json.dumps(a, ensure_ascii=False)):
            return text(safety.REFUSAL, True)
        from . import apps
        from .atspi import Failure
        from .input import InputError

        def num(key: str):
            try:
                return float(a[key]) if a.get(key) is not None else None
            except (TypeError, ValueError):
                return None
        try:
            hid = int(a.get("id", -1)) if str(a.get("id", "")).lstrip("-").isdigit() else -1
            if name == "read_window":
                return text(self.hands.read_window(a.get("app"), a.get("find")))
            if name == "press":
                return text(self.hands.press(hid, str(a.get("reason") or "")))
            if name == "set_value":
                return text(self.hands.set_value(hid, str(a.get("value") or "")))
            if name == "focus":
                return text(self.hands.focus(hid))
            if name == "open_app":
                out = apps.open_app(str(a.get("name") or ""))
                return text(out, out == safety.REFUSAL or out.startswith("No installed"))
            if name == "open_link":
                url = str(a.get("url") or "").strip()
                if url.lower().startswith(("http://", "https://")) and not self.tabs.take():
                    return text(f"Not opened: that would be more than {TABS_PER_REQUEST} new browser tabs for this request, and every link opens "
                                "a new tab. Navigate in the tab you already opened (press_keys ctrl+l with app=Google Chrome, type_text "
                                "the URL, press return), or read the page with WebFetch, which opens no tab.", True)
                out = apps.open_link(url)
                return text(out, not out.startswith("Opened"))
            if name == "running_apps":
                return text(self.hands.running_apps())
            if name == "browser_tabs":
                return text(self.browser.tabs())
            if name == "switch_tab":
                return text(self.browser.switch_tab(str(a.get("target") or "")))
            if name == "read_page":
                return text(self.browser.read_page(a.get("find"), a.get("tab")))
            if name == "close_tab":
                return text(self.browser.close_tab(str(a.get("target") or "")))
            if name == "browser_go":
                new_tab = bool(a.get("new_tab"))
                if new_tab and not self.tabs.take():
                    return text(f"Not opened: that's more than {TABS_PER_REQUEST} new tabs for this request. Open it in the current tab (new_tab false).", True)
                return text(self.browser.go(str(a.get("url") or ""), self.input, new_tab))
            if name == "list_windows":
                from . import windows
                out = windows.listing()
                return text(out if out is not None else windows.NOT_READY, out is None)
            if name == "show_app":
                return text(self.input.show_app(str(a.get("target") or "")))
            if name == "switch_window":
                return text(self.input.switch_window(str(a.get("target") or "")))
            if name == "type_text":
                return text(self.input.type_text(str(a.get("text") or ""), str(a.get("app") or "")))
            if name == "press_keys":
                return text(self.input.press_keys(str(a.get("keys") or ""), str(a.get("reason") or ""), str(a.get("app") or "")))
            if name == "click":
                x, y = num("x"), num("y")
                if x is None or y is None:
                    return text("x and y are required.", True)
                return text(self.input.click(x, y, int(num("count") or 1), bool(a.get("right")), str(a.get("reason") or "")))
            if name == "drag":
                pts = [num(k) for k in ("x1", "y1", "x2", "y2")]
                if None in pts:
                    return text("x1, y1, x2 and y2 are required.", True)
                return text(self.input.drag(*pts, app=str(a.get("app") or "")))
            if name == "paste_text":
                return text(self.input.paste_text(str(a.get("text") or ""), str(a.get("app") or "")))
            if name == "draw_diagram":
                return text(self.input.draw_diagram(a.get("boxes") or [], a.get("arrows") or [], str(a.get("direction") or "right"),
                                                    a.get("colors") if isinstance(a.get("colors"), dict) else None, str(a.get("app") or "Excalidraw"), a.get("at")))
            if name == "scroll":
                return text(self.input.scroll(int(num("amount") or 5), num("x"), num("y")))
            if name == "screenshot":
                image, note = self.input.screenshot(bool(a.get("save")), a.get("region"))
                return {"content": [{"type": "image", "data": image, "mimeType": "image/jpeg"}, {"type": "text", "text": note}], "isError": False}
            return text(f"Unknown tool {name}.", True)
        except (Failure, InputError) as e:
            return text(str(e), True)
        except Exception as e:  # a dead window or a broken app must not take the server down
            return text(f"{type(e).__name__}: {e}", True)

    def handle(self, message: dict) -> dict | None:
        method, mid, params = message.get("method"), message.get("id"), message.get("params") or {}
        if method == "initialize":
            result = {"protocolVersion": params.get("protocolVersion") or "2025-06-18", "capabilities": {"tools": {}},
                      "serverInfo": {"name": "vesper-linux", "version": "1.0"}}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            result = self.call(str(params.get("name") or ""), params.get("arguments") or {})
        elif method == "ping":
            result = {}
        else:
            if mid is None:
                return None  # a notification, e.g. notifications/initialized
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Unknown method"}}
        return None if mid is None else {"jsonrpc": "2.0", "id": mid, "result": result}


def run() -> int:
    import os
    import select

    server = Server()
    fd = sys.stdin.fileno()
    pending = b""
    while True:
        while b"\n" in pending:  # every complete line first: select can't see what's already read
            raw, pending = pending.split(b"\n", 1)
            try:
                message = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                continue
            reply = server.handle(message)
            if reply is not None:
                sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
                sys.stdout.flush()
        ready, _, _ = select.select([fd], [], [], 10)
        if not ready:  # quiet: end an idle remote-control session, which takes GNOME's indicator away
            server.input.idle()
            continue
        chunk = os.read(fd, 65536)
        if not chunk:
            return 0
        pending += chunk
