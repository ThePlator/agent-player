"""The Agent Player server on 127.0.0.1:7777: sessions, live events, answers and moves."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from typing import Iterator

from .config import SERVER


class ServerError(Exception):
    def __init__(self, status: int, detail: str = ""):
        self.status = status
        self.detail = detail
        super().__init__(self.explanation)

    @property
    def explanation(self) -> str:
        if self.status == 0:
            return "I couldn't reach Agent Player. Start it with ./run.sh (port 7777)."
        if self.detail:
            return self.detail
        return {403: "That's off-limits.", 404: "There's no previous window to go back to.",
                502: "Agent Player couldn't answer just now."}.get(self.status, f"Agent Player answered {self.status}.")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # loopback requests never follow redirects
        return None


_opener = urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({}))


class AgentPlayer:
    def __init__(self, base: str = SERVER):
        self.base = base

    def _req(self, path: str, body: dict | None = None, timeout: float = 12):
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode()
            headers.update({"Content-Type": "application/json", "X-Agent-Player": "1"})
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method="POST" if body is not None else "GET")
        try:
            with _opener.open(req, timeout=timeout) as r:
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read() or b"{}").get("detail") or ""
            except ValueError:
                detail = ""
            raise ServerError(e.code, detail if isinstance(detail, str) else "") from None
        except (urllib.error.URLError, OSError, ValueError):
            raise ServerError(0) from None

    def sessions(self) -> list[dict]:
        res = self._req("/api/sessions")
        return res.get("items", []) if isinstance(res, dict) else res or []

    def ask(self, question: str, history: list[dict]) -> dict:
        return self._req("/api/vesper/ask", {"q": question[:2000], "history": history[-10:], "computer": True, "watch": True}, timeout=100)

    def watching(self) -> dict:
        """{"projects": [{cwd, name}], "recent": [{cwd, name}]}: what Vesper watches, and recent projects to pick from."""
        return self._req("/api/vesper/watch") or {}

    def set_watch(self, cwd: str, name: str, on: bool) -> dict:
        return self._req("/api/vesper/watch", {"cwd": cwd, "name": name, "on": on}) or {}

    def focus(self, cwd: str) -> dict:
        return self._req("/api/focus", {"cwd": cwd})

    def back(self) -> dict:
        return self._req("/api/back", {})

    def reply(self, sid: str, text: str, fork: bool) -> dict:
        return self._req(f"/api/sessions/{sid}/command", {"prompt": text, "mode": "build", "fork": fork})

    def page(self, route: str = "") -> str:
        return f"{self.base}/{route}"

    def events(self, stop: threading.Event) -> Iterator[dict]:
        """The server's live stream (SSE). Returns when the connection drops or stop is set."""
        req = urllib.request.Request(self.base + "/api/events", headers={"Accept": "text/event-stream"})
        try:
            with _opener.open(req, timeout=40) as r:  # the server pings every 15 s
                for raw in r:
                    if stop.is_set():
                        return
                    line = raw.decode("utf-8", "replace").rstrip("\r\n")
                    if line.startswith("data: "):
                        try:
                            yield json.loads(line[6:])
                        except ValueError:
                            continue
        except (urllib.error.URLError, OSError, ValueError):
            return
