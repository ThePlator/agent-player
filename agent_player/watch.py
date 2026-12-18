"""The projects the user asked Vesper to watch. Vesper reports only on these; other sessions stay quiet.

A project is a folder: watching it covers every session started there, including later ones (and
sessions in its subfolders). Kept in data/vesper-watch.json. It starts empty, so Vesper says nothing
about any session until the user names a project ("watch agent-player").
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path


def _norm(cwd: str) -> str:
    return os.path.normpath(cwd) if cwd else ""


def covers(project_cwd: str, session_cwd: str) -> bool:
    a, b = _norm(project_cwd), _norm(session_cwd)
    return bool(a and b) and (b == a or b.startswith(a.rstrip("/") + "/"))


class WatchList:
    def __init__(self, path: Path):
        self.path = path

    def projects(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return []
        return [p for p in data.get("projects") or [] if isinstance(p, dict) and p.get("cwd")]

    def _save(self, projects: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"projects": projects}, indent=2))
        tmp.replace(self.path)

    def watches(self, session: dict, projects: list[dict] | None = None) -> bool:
        cwd = session.get("cwd") or ""
        return any(covers(p["cwd"], cwd) for p in (self.projects() if projects is None else projects))

    def set(self, cwd: str, name: str, on: bool) -> list[dict]:
        cwd = _norm(cwd)
        projects = [p for p in self.projects() if _norm(p["cwd"]) != cwd]
        if on:
            projects.append({"cwd": cwd, "name": name or Path(cwd).name})
        self._save(projects)
        return projects


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def recent_projects(sessions: list[dict], limit: int = 15) -> list[dict]:
    """Distinct project folders, most recently used first."""
    seen: dict[str, dict] = {}
    for s in sorted(sessions, key=lambda s: -(s.get("updatedAt") or 0)):
        cwd = _norm(s.get("cwd") or "")
        if cwd and cwd not in seen and not s.get("headless") and not s.get("owner"):
            seen[cwd] = {"cwd": cwd, "name": s.get("projectName") or Path(cwd).name}
    return list(seen.values())[:limit]


def resolve(name: str, sessions: list[dict], watched: list[dict] = ()) -> dict | None:
    """The project the user means by a spoken name ("JobRadar", "agent player"), or None."""
    want = _key(name)
    if not want:
        return None
    candidates = list(watched) + recent_projects(sessions, limit=200)
    for exact in (True, False):
        for p in candidates:
            k = _key(p["name"]) or _key(Path(p["cwd"]).name)
            if (k == want) if exact else (want in k or (k and k in want)):
                return {"cwd": p["cwd"], "name": p["name"]}
    return None
