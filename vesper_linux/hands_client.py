"""Vesper's own line to the hands: the same tool server the computer agent uses, without the agent.

The fast path (reflex.py) runs simple commands through it in about a second. It runs the server with
the system Python (which has AT-SPI and GTK) and speaks the same MCP protocol Claude Code does, so every
safety check in the hands (WhatsApp and Telegram, approvals, the front-window check) applies here too.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading

from .config import ROOT

SYSTEM_PYTHON = "/usr/bin/python3"


class HandsClient:
    def __init__(self):
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()
        self.next_id = 1

    def _start(self) -> None:
        env = {**os.environ, "PYTHONPATH": str(ROOT)}
        self.proc = subprocess.Popen([SYSTEM_PYTHON, "-W", "ignore", "-m", "vesper_linux", "hands"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=str(ROOT), text=True, bufsize=1)
        self._rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "vesper-reflex", "version": "1"}})
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _send(self, message: dict) -> None:
        assert self.proc and self.proc.stdin
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def _rpc(self, method: str, params: dict) -> dict:
        mid = self.next_id
        self.next_id += 1
        self._send({"jsonrpc": "2.0", "id": mid, "method": method, "params": params})
        assert self.proc and self.proc.stdout
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise OSError("the hands server stopped")
            reply = json.loads(line)
            if reply.get("id") == mid:
                return reply.get("result") or {}

    def warm(self) -> None:
        with self.lock:
            if not self.proc or self.proc.poll() is not None:
                self._start()

    def call(self, tool: str, arguments: dict) -> tuple[bool, str]:
        """(ok, text) from one hands tool."""
        with self.lock:
            for attempt in range(2):
                try:
                    if not self.proc or self.proc.poll() is not None:
                        self._start()
                    result = self._rpc("tools/call", {"name": tool, "arguments": arguments})
                    text = " ".join(c.get("text", "") for c in result.get("content") or [] if c.get("type") == "text").strip()
                    return not result.get("isError"), text
                except (OSError, ValueError, AssertionError):
                    self.proc = None  # restart once
            return False, "The hands didn't respond."

    def close(self) -> None:
        with self.lock:
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
            self.proc = None
