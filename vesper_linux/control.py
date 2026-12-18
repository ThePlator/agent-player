"""The Unix socket that lets `./vesper.sh talk` reach the running Vesper. No Qt here, so it starts fast."""

from __future__ import annotations

import os
import socket
from pathlib import Path


def socket_path() -> Path:
    run = os.environ.get("XDG_RUNTIME_DIR")
    return Path(run) / "vesper.sock" if run else Path(f"/tmp/vesper-{os.getuid()}.sock")


def send_command(command: str) -> bool:
    """Tell a running Vesper to do something. False when none is running."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(2)
            s.connect(str(socket_path()))
            s.sendall(command.encode()[:4096] + b"\n")
        return True
    except OSError:
        return False
