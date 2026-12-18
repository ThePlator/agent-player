"""`python -m vesper_linux hands`: a tool server (MCP over stdio) that gives Vesper's computer agent hands.

Same tool names and arguments as the Mac app's `MacServer.swift`, so the agent instructions carry
over. One call at a time: two presses must never interleave. Run it with the system Python
(`/usr/bin/python3`), which has PyGObject for AT-SPI.
"""

from __future__ import annotations

import json
import sys

from .. import safety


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
    _tool("open_link", "Open a web page in the default browser, a file path, a mailto: draft, or a Settings panel (settings:bluetooth, settings:display, settings:sound).",
          {"url": _s("The link.")}, ("url",)),
    _tool("running_apps", "List open apps and their window titles; * marks the front one.", {}),
]


class Server:
    def __init__(self):
        from .atspi import Hands
        self.hands = Hands()

    def call(self, name: str, a: dict) -> dict:
        def text(s: str, error: bool = False) -> dict:
            return {"content": [{"type": "text", "text": s}], "isError": error}

        # Caught here too in case the words reach a tool by a route the hook didn't see.
        if safety.mentions_blocked_app(json.dumps(a, ensure_ascii=False)):
            return text(safety.REFUSAL, True)
        from . import apps
        from .atspi import Failure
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
                out = apps.open_link(str(a.get("url") or ""))
                return text(out, not out.startswith("Opened"))
            if name == "running_apps":
                return text(self.hands.running_apps())
            return text(f"Unknown tool {name}.", True)
        except Failure as e:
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
    server = Server()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        reply = server.handle(message)
        if reply is not None:
            sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0
