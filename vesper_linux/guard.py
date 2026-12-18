"""`python -m vesper_linux guard`: the Claude Code PreToolUse hook for Vesper's computer agent.

It reads the hook event from stdin and exits 2 to refuse (the reason goes to Claude on stderr):
- anything mentioning WhatsApp or Telegram is refused outright;
- irreversible system commands (sudo, mkfs, dd, rm -rf /…) are refused outright;
- shell commands that delete, install, send or deploy, and writes over existing files, wait for the
  user's yes through Vesper (`approval.request`).
Pressing Send or Buy in an app is gated in the hands server, which knows the button's name.
Give this hook a timeout above `approval.WAIT_SECONDS` in the agent's settings.
"""

from __future__ import annotations

import json
import os
import sys

from . import approval, safety

BLOCKED = "Blocked by Vesper: WhatsApp and Telegram are off limits. Don't open, read, search or control them in any way, and tell the user you can't."
DANGEROUS = "Blocked by Vesper: this command can't be undone or changes system security. Tell the user what you wanted to run and why, and stop."


def verdict(tool: str, data: dict) -> tuple[str, str] | None:
    """None allows the call. ("block", reason) refuses it. ("ask", summary) waits for the user's yes."""
    text = json.dumps(data, ensure_ascii=False).replace("\\/", "/") + " " + tool
    if safety.mentions_blocked_app(text):
        return "block", BLOCKED
    if tool == "Bash":
        command = str(data.get("command") or "")
        if safety.dangerous_command(command):
            return "block", DANGEROUS
        if safety.consequential_command(command):
            why = str(data.get("description") or "").strip()
            return "ask", (why + ": " if why else "Run ") + command[:200]
    if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        path = str(data.get("file_path") or data.get("notebook_path") or "")
        if tool != "Write" or os.path.exists(path):
            return "ask", f"Change the existing file {path}"
    return None


def run() -> int:
    try:
        event = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        print("Blocked by Vesper: unreadable tool call.", file=sys.stderr)
        return 2
    found = verdict(str(event.get("tool_name") or ""), event.get("tool_input") or {})
    if not found:
        return 0
    kind, text = found
    if kind == "block":
        print(text, file=sys.stderr)
        return 2
    ok, why = approval.request(text)
    if ok:
        return 0
    print(f"Not approved by the user: {why} Don't try another way; tell the user it wasn't done.", file=sys.stderr)
    return 2
