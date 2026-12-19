"""`./vesper.sh setup`: everything Vesper for Linux needs on this computer, in one guided pass.

Each step checks itself and, when something is missing, fixes it (asking first in a terminal), or prints
the one command to run when it needs sudo or the user's own sign-in. `./vesper.sh check` shows the same
steps without changing anything. Run it again any time: steps already done are skipped.
"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import config

APPS = Path.home() / ".local" / "share" / "applications"
FLAG = "--force-renderer-accessibility"
SYSTEM_PYTHON = "/usr/bin/python3"


@dataclass
class Step:
    title: str
    check: Callable[[], tuple[bool, str]]
    fix: Callable[[], str] | None = None  # does it, returns what happened
    hint: str = ""  # the command to run yourself, when Vesper can't
    after: str = ""  # what the user does afterwards for it to take effect


def _run(*cmd: str, timeout: float = 10) -> subprocess.CompletedProcess:
    return subprocess.run(list(cmd), capture_output=True, text=True, timeout=timeout)


# ---- system packages ----
def _packages() -> tuple[bool, str]:
    missing = []
    if _run(SYSTEM_PYTHON, "-c", "import gi; gi.require_version('Atspi', '2.0'); gi.require_version('Gtk', '3.0')").returncode:
        missing.append("python3-gi gir1.2-atspi-2.0 gir1.2-gtk-3.0")
    try:
        import sounddevice  # noqa: F401
    except OSError:
        missing.append("libportaudio2")
    if missing:
        return False, "missing: " + " ".join(missing)
    return True, "AT-SPI, GTK and PortAudio are installed"


def _package_hint() -> str:
    ok, detail = _packages()
    return "" if ok else "sudo apt install " + detail.removeprefix("missing: ")


# ---- Claude Code ----
def _claude() -> tuple[bool, str]:
    if not shutil.which("claude"):
        return False, "the claude command isn't installed"
    try:
        status = json.loads(_run("claude", "auth", "status", timeout=20).stdout or "{}")
    except (ValueError, subprocess.SubprocessError, OSError):
        return False, "couldn't ask Claude Code whether it's signed in"
    return (True, "signed in") if status.get("loggedIn") else (False, "signed out")


# ---- speech ----
def _speech() -> tuple[bool, str]:
    keys = config.keys()
    have = [name for k, name in (("DEEPGRAM_API_KEY", "Deepgram"), ("ELEVENLABS_API_KEY", "ElevenLabs")) if k in keys]
    return (True, " and ".join(have) + " key in .env") if have else (False, f"no speech key in {config.env_file()}")


# ---- the desktop accessibility switch ----
def _a11y() -> tuple[bool, str]:
    on = _run("gsettings", "get", "org.gnome.desktop.interface", "toolkit-accessibility").stdout.strip() == "true"
    return (True, "on") if on else (False, "off: apps don't show their buttons and text to Vesper")


def _a11y_fix() -> str:
    _run("gsettings", "set", "org.gnome.desktop.interface", "toolkit-accessibility", "true")
    return "Turned on the desktop accessibility switch."


# ---- Chrome launchers ----
def chrome_launchers() -> list[Path]:
    """Vesper's copy of Chrome's launcher, and every Chrome web app (WhatsApp Web, …) in the user's app folder."""
    found = [p for p in APPS.glob("chrome-*.desktop")]
    own = APPS / "google-chrome.desktop"
    if own.exists() or Path("/usr/share/applications/google-chrome.desktop").exists():
        found.insert(0, own)
    return found


def _without_flag(path: Path) -> list[str]:
    try:
        text = path.read_text()
    except OSError:
        return ["missing"]
    return [line for line in text.splitlines() if line.startswith("Exec=") and FLAG not in line]


def _chrome() -> tuple[bool, str]:
    launchers = chrome_launchers()
    if not launchers:
        return True, "Chrome isn't installed"
    bad = [p.name for p in launchers if _without_flag(p)]
    if bad:
        return False, "no accessibility flag in " + ", ".join(bad)
    main = [l for l in _run("pgrep", "-af", "/opt/google/chrome/chrome").stdout.splitlines() if "--type=" not in l and "crashpad" not in l]
    if main and not any(FLAG in l for l in main):
        return False, f"all {len(launchers)} launchers have the flag, but the Chrome that's running was started without it"
    return True, f"all {len(launchers)} Chrome launchers have the flag"


def add_flag(text: str) -> str:
    """Put the flag right after the Chrome command on every Exec line that lacks it."""
    def patch(m: re.Match) -> str:
        line = m.group(0)
        if FLAG in line:
            return line
        return re.sub(r"^(Exec=\S+)", r"\1 " + FLAG, line)  # right after the program, whatever its name
    return re.sub(r"^Exec=.*$", patch, text, flags=re.M)


def _chrome_fix() -> str:
    changed = []
    for path in chrome_launchers():
        if path.name == "google-chrome.desktop" and not path.exists():
            APPS.mkdir(parents=True, exist_ok=True)
            shutil.copy("/usr/share/applications/google-chrome.desktop", path)
        text = path.read_text()
        new = add_flag(text)
        if new != text:
            path.write_text(new)
            changed.append(path.name)
    return ("Added the accessibility flag to " + ", ".join(changed) + "." if changed else "Nothing to change.")


# ---- the GNOME extension, shortcuts, app menu ----
def _extension() -> tuple[bool, str]:
    from .__main__ import extension_state
    state = extension_state()
    return state == "running", {"running": "Vesper Windows extension running", "installed": "installed; starts after you log in again",
                                "missing": "not installed"}[state]


def _extension_fix() -> str:
    from .__main__ import install_extension
    install_extension()
    return "Installed the Vesper Windows extension."


def _custom_bindings() -> list[str]:
    raw = _run("gsettings", "get", "org.gnome.settings-daemon.plugins.media-keys", "custom-keybindings").stdout.strip()
    try:
        return ast.literal_eval(raw.removeprefix("@as ")) if raw else []
    except (ValueError, SyntaxError):
        return []


def _shortcuts() -> tuple[bool, str]:
    have = _custom_bindings()
    missing = [n for n in ("vesper-talk", "vesper-stop") if not any(n in p for p in have)]
    return (False, "missing: " + ", ".join(missing)) if missing else (True, "Ctrl+Alt+Space talks, Ctrl+Alt+Esc stops")


def _shortcuts_fix() -> str:
    from .__main__ import shortcut
    shortcut()
    return "Added the shortcuts."


def _menu() -> tuple[bool, str]:
    return ((APPS / "vesper.desktop").exists(), "in your app menu" if (APPS / "vesper.desktop").exists() else "not in your app menu")


def _menu_fix() -> str:
    from .__main__ import menu_entry
    menu_entry(autostart=False)
    return "Added Vesper to your app menu."


# ---- permissions (one dialog each, remembered) ----
def _permissions() -> tuple[bool, str]:
    shot = _run("gdbus", "call", "--session", "--dest", "org.freedesktop.impl.portal.PermissionStore", "--object-path",
                "/org/freedesktop/impl/portal/PermissionStore", "--method", "org.freedesktop.impl.portal.PermissionStore.Lookup",
                "screenshot", "screenshot").stdout
    identity = _run(SYSTEM_PYTHON, "-W", "ignore", "-c", "from vesper_linux.hands.portal import app_id; print(app_id())").stdout.strip()
    screenshots = f"'{identity}': ['yes']" in shot
    token = (config.CONFIG_DIR / f"remote-desktop-token{'-' + identity if identity else ''}").exists()
    missing = [n for n, ok in (("screenshots", screenshots), ("typing and clicking", token)) if not ok]
    return (False, "not yet allowed: " + ", ".join(missing)) if missing else (True, "screenshots and typing/clicking allowed")


def _permissions_fix() -> str:
    print("   GNOME will show a dialog now, maybe two: allow screenshots, and choose your screen and click Share.")
    code = ("from vesper_linux.hands.portal import Portal\n"
            "p = Portal()\n"
            "p.screenshot().unlink(missing_ok=True)\n"
            "p._start()\n"
            "p.close()\n")
    out = _run(SYSTEM_PYTHON, "-W", "ignore", "-c", code, timeout=200)
    return "Permissions saved." if out.returncode == 0 else f"Not saved: {(out.stderr.strip().splitlines() or ['declined'])[-1]}"


def steps() -> list[Step]:
    return [
        Step("System packages", _packages, hint=_package_hint()),
        Step("Claude Code", _claude, hint="claude auth login"),
        Step("Speech keys", _speech, hint=f"add ELEVENLABS_API_KEY=… (or DEEPGRAM_API_KEY) to {config.env_file()}"),
        Step("Desktop accessibility switch", _a11y, _a11y_fix),
        Step("Chrome pages readable", _chrome, _chrome_fix, after="quit Chrome (Ctrl+Shift+Q) and open it again"),
        Step("Switching windows", _extension, _extension_fix, after="log out and back in once"),
        Step("Shortcuts", _shortcuts, _shortcuts_fix),
        Step("App menu", _menu, _menu_fix),
        Step("Screenshot and typing permissions", _permissions, _permissions_fix),
    ]


def _ask(question: str, yes: bool) -> bool:
    if yes or not sys.stdin.isatty():
        return yes
    try:
        return input(f"   {question} [Y/n] ").strip().lower() in ("", "y", "yes", "haan", "ha")
    except EOFError:
        return False


def report() -> list[tuple[Step, bool, str]]:
    out = []
    for step in steps():
        try:
            ok, detail = step.check()
        except (OSError, subprocess.SubprocessError) as e:
            ok, detail = False, f"couldn't check: {e}"
        out.append((step, ok, detail))
    return out


def run(yes: bool = False) -> int:
    print("Vesper setup: what this computer needs\n")
    todo_after, todo_yourself = [], []
    for step, ok, detail in report():
        print(f"{'✓' if ok else '✗'} {step.title}: {detail}")
        if ok:
            continue
        if step.fix and _ask(f"Fix it now?", yes):
            print("   " + step.fix())
            ok_now, detail_now = step.check()
            print(f"   {'✓' if ok_now else '…'} {detail_now}")
            if not ok_now and step.after:
                todo_after.append(f"{step.title}: {step.after}")
        elif step.hint:
            todo_yourself.append(f"{step.title}: {step.hint}")
        elif step.fix:
            todo_yourself.append(f"{step.title}: run ./vesper.sh setup again and answer yes")
    print()
    if todo_yourself:
        print("Do these yourself:")
        for line in todo_yourself:
            print("  • " + line)
    if todo_after:
        print("Then, to finish:")
        for line in todo_after:
            print("  • " + line)
    if not todo_yourself and not todo_after:
        print("All set. Start Agent Player (./run.sh) and Vesper (./vesper.sh).")
    return 0
