"""When Vesper's hands last typed, clicked or moved the pointer, so Vesper can tell its own input from yours.

GNOME reports how long ago the last keyboard or mouse input was (any input, Vesper's included). The hands
write the time of every synthetic event here; input that comes well after it is the user taking over.
"""

from __future__ import annotations

import time

FILE = "vesper-synthetic-input"


def _path():
    from .control import socket_path
    return socket_path().parent / FILE


def mark() -> None:
    try:
        _path().write_text(f"{time.time():.3f}")
    except OSError:
        pass


def last() -> float:
    try:
        return float(_path().read_text().strip() or 0)
    except (OSError, ValueError):
        return 0.0
