"""Which sessions deserve a card: the same rules as the Mac app's Models.swift, for watched projects only."""

from __future__ import annotations

import os
import time

DONE, NEEDS, STUCK, WORKING, UPDATE, IDLE = "done", "needs", "stuck", "working", "update", "idle"
BRIEFING = (DONE, NEEDS, STUCK)
ACTIVE_MS = 48 * 3600 * 1000


def norm(status: str | None) -> str:
    s = (status or "").lower().replace("-", "_")
    if s == "done":
        return DONE
    if s in ("permission", "needs_you"):
        return NEEDS
    if s in ("stalled", "blocked", "stuck", "failed"):
        return STUCK
    if s in ("running", "working"):
        return WORKING
    if s == "idle":
        return IDLE
    return UPDATE


def brief(s: dict) -> dict:
    b = s.get("brief") or {}
    return {} if b.get("stale") else b


def signal(s: dict) -> str:
    if norm((s.get("attention") or {}).get("kind")) == NEEDS:
        return NEEDS
    live = norm(s.get("status"))
    if live in BRIEFING:
        return live
    summary = norm(brief(s).get("status"))
    # "waiting" means the terminal went quiet; it doesn't mean it succeeded.
    return live if summary == UPDATE else summary


def permission(s: dict) -> str | None:
    att = s.get("attention") or {}
    return (att.get("text") or "a tool") if att.get("kind") == "permission" else None


def card_for(s: dict) -> dict:
    """What a card says about a session: its state, one line, the ask and options."""
    b = brief(s)
    sig = signal(s)
    need = b.get("needs_you") or {}
    perm = permission(s)
    if sig == NEEDS:
        line = f"Waiting for you to allow {perm}. Approve it in your editor." if perm else (need.get("ask") or b.get("headline") or "It's waiting for you.")
    elif sig == DONE:
        line = b.get("headline") or "Finished."
    else:
        line = b.get("headline") or "It's stuck."
    return dict(kind=sig, sid=s["id"], project=s.get("projectName") or "", task=b.get("task") or s.get("title") or "",
                line=line, review=b.get("review") if sig == DONE else None,
                options=[o for o in (need.get("options") or []) if isinstance(o, str)][:4] if sig == NEEDS and not perm else [],
                cwd=s.get("cwd"), updatedAt=s.get("updatedAt") or 0)


def spoken(card: dict) -> str:
    who = card["project"] or "An agent"
    if card["kind"] == NEEDS:
        return f"{who} needs you. {card['line']}"
    if card["kind"] == DONE:
        return f"{who} is done. {card['line']}"
    return f"{who} is stuck. {card['line']}"


def covers(project_cwd: str, session_cwd: str) -> bool:
    """A watched project folder covers its own sessions and those in its subfolders."""
    a, b = os.path.normpath(project_cwd or "."), os.path.normpath(session_cwd or ".")
    return bool(project_cwd and session_cwd) and (b == a or b.startswith(a.rstrip("/") + "/"))


class Watcher:
    """Holds the live sessions and reports the ones that just started needing a briefing.
    Only sessions in watched projects count: the rest are the user's own work, not Vesper's to raise."""

    def __init__(self):
        self.sessions: dict[str, dict] = {}
        self.last: dict[str, str] = {}
        self.seeded = False
        self.watched: list[dict] = []  # [{cwd, name}], from Agent Player; empty means stay quiet

    def is_watched(self, s: dict) -> bool:
        return any(covers(p.get("cwd") or "", s.get("cwd") or "") for p in self.watched)

    def relevant(self, s: dict, now: float) -> bool:
        return (bool(s.get("id")) and not s.get("headless") and not s.get("owner")
                and now - (s.get("updatedAt") or 0) < ACTIVE_MS and self.is_watched(s))

    def update(self, items: list[dict], full: bool = False) -> list[dict]:
        now = time.time() * 1000
        if full:
            self.sessions.clear()  # in place: the brain holds this same dict
        raised = []
        for s in items:
            if not s.get("id"):
                continue
            self.sessions[s["id"]] = s
            if not self.relevant(s, now):
                continue
            sig = signal(s)
            before = self.last.get(s["id"])
            self.last[s["id"]] = sig
            if self.seeded and sig in BRIEFING and sig != before:
                raised.append(card_for(s))
        self.seeded = True
        return raised

    def waiting(self) -> list[dict]:
        now = time.time() * 1000
        live = [s for s in self.sessions.values() if self.relevant(s, now) and signal(s) == NEEDS]
        return [card_for(s) for s in sorted(live, key=lambda s: -(s.get("updatedAt") or 0))]

    def still_needs(self, sid: str) -> bool:
        s = self.sessions.get(sid)
        return bool(s) and signal(s) == NEEDS and self.is_watched(s)
