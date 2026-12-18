"""Open installed apps by name (from their .desktop launchers) and open links. Never WhatsApp or Telegram."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

from .. import safety

ALIASES = {  # spoken name → launcher ids to try, in order
    "settings": ["org.gnome.Settings", "gnome-control-center"], "system settings": ["org.gnome.Settings", "gnome-control-center"],
    "setting": ["org.gnome.Settings"], "सेटिंग": ["org.gnome.Settings"], "सेटिंग्स": ["org.gnome.Settings"],
    "browser": ["google-chrome", "chromium", "firefox_firefox", "firefox"], "chrome": ["google-chrome", "chromium"],
    "files": ["org.gnome.Nautilus"], "file manager": ["org.gnome.Nautilus"], "nautilus": ["org.gnome.Nautilus"],
    "terminal": ["org.gnome.Ptyxis", "org.gnome.Terminal", "org.gnome.Console"],
    "calculator": ["org.gnome.Calculator"], "text editor": ["org.gnome.TextEditor", "org.gnome.gedit"],
    "notes": ["org.gnome.TextEditor"], "calendar": ["org.gnome.Calendar"], "camera": ["org.gnome.Snapshot"],
    "code": ["code", "code_code"], "vs code": ["code", "code_code"], "devin": ["windsurf"], "windsurf": ["windsurf"],
}


def _dirs() -> list[Path]:
    data = [os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")]
    data += (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    extra = ["/var/lib/flatpak/exports/share", str(Path.home() / ".local/share/flatpak/exports/share")]
    out = [Path(d) / "applications" for d in data + extra] + [Path("/var/lib/snapd/desktop/applications")]
    seen, unique = set(), []
    for d in out:
        if d not in seen and d.is_dir():
            seen.add(d)
            unique.append(d)
    return unique


def launchers() -> dict[str, dict]:
    """Launcher id → {name, exec, path}, first one wins (user's own launchers override system ones)."""
    found: dict[str, dict] = {}
    for d in _dirs():
        for f in d.glob("*.desktop"):
            lid = f.stem
            if lid in found:
                continue
            try:
                text = f.read_text(errors="replace")
            except OSError:
                continue
            entry = text.split("[Desktop Entry]", 1)[-1].split("\n[", 1)[0]
            fields = dict(line.split("=", 1) for line in entry.splitlines() if "=" in line and not line.startswith("#"))
            if fields.get("Type", "Application") != "Application" or fields.get("Hidden") == "true":
                continue
            found[lid] = {"name": fields.get("Name", lid), "exec": fields.get("Exec", ""), "path": f,
                          "hidden": fields.get("NoDisplay") == "true"}
    return found


def _blocked(lid: str, info: dict) -> bool:
    return any(safety.mentions_blocked_app(t) for t in (lid, info["name"], info["exec"]))


def find_launcher(name: str) -> tuple[str, dict] | None:
    all_ = launchers()
    want = name.lower().strip().removesuffix(".desktop")
    for lid in ALIASES.get(want, []):
        if lid in all_:
            return lid, all_[lid]
    if name in all_:
        return name, all_[name]
    ranked = []
    for lid, info in all_.items():
        title = info["name"].lower()
        if want == title or want == lid.lower():
            score = 0
        elif title.startswith(want) or lid.lower().endswith("." + want):
            score = 1
        elif want in title or want in lid.lower():
            score = 2
        else:
            continue
        ranked.append((score, info["hidden"], len(title), lid))
    if not ranked:
        return None
    lid = min(ranked)[3]
    return lid, all_[lid]


def open_app(name: str) -> str:
    if safety.mentions_blocked_app(name):
        return safety.REFUSAL
    hit = find_launcher(name)
    if not hit:
        return f"No installed app called “{name}”."
    lid, info = hit
    if _blocked(lid, info):
        return safety.REFUSAL
    if shutil.which("gio"):
        cmd = ["gio", "launch", str(info["path"])]
    elif shutil.which("gtk-launch"):
        cmd = ["gtk-launch", lid]
    else:
        cmd = [a for a in shlex.split(info["exec"]) if not re.fullmatch(r"%[a-zA-Z]", a)]
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return f"Opened {info['name']}. If it was already open, it may not come to the front yet; read_window with app=“{info['name']}” works either way."


def open_link(url: str) -> str:
    url = url.strip()
    if url.startswith("settings:"):  # a GNOME Settings panel, e.g. settings:bluetooth, settings:display
        panel = url.removeprefix("settings:").strip("/ ")
        if not re.fullmatch(r"[a-z0-9-]{0,40}", panel):
            return "Unknown Settings panel."
        subprocess.Popen(["gnome-control-center", *([panel] if panel else [])], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        return f"Opened Settings{' → ' + panel if panel else ''}."
    if url.startswith(("/", "~")):
        url = "file://" + str(Path(url).expanduser())
    if not safety.allows_url(url):
        return safety.REFUSAL if safety.mentions_blocked_app(url) else "Only web pages (http/https), files and mailto: drafts can be opened."
    opener = "xdg-open" if shutil.which("xdg-open") else "gio"
    subprocess.Popen([opener, url] if opener == "xdg-open" else ["gio", "open", url], stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return f"Opened {url}."
