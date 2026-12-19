"""Per-request limits for Vesper's hands: screenshots (they fill the agent's memory) and new browser tabs.

The computer agent writes a fresh id to $XDG_RUNTIME_DIR/vesper-agent-turn at the start of each request,
so every count starts again with the user's next request. Without an agent marking requests (a tool
run by hand), a quiet gap of five minutes starts a new count.
"""

from __future__ import annotations

import time

TURN_FILE = "vesper-agent-turn"


def current_turn() -> str | None:
    try:
        from ..control import socket_path
        return (socket_path().parent / TURN_FILE).read_text().strip() or None
    except OSError:
        return None


class PerRequest:
    def __init__(self, limit: int):
        self.limit = limit
        self.turn: str | None = None
        self.used = 0
        self.last = 0.0

    def take(self) -> bool:
        """Use one; False when this request has used them all (nothing is used then)."""
        turn = current_turn()
        if turn is None and time.monotonic() - self.last > 300:
            turn = f"idle-{time.monotonic():.0f}"
        if turn is not None and turn != self.turn:
            self.turn, self.used = turn, 0
        if self.used >= self.limit:
            return False
        self.used += 1
        self.last = time.monotonic()
        return True

    @property
    def left(self) -> int:
        return self.limit - self.used
