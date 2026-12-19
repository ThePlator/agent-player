"""./vesper.sh [command]

  (none)     start Vesper (the orb in the corner of your screen)
  talk       start or finish a spoken question (bind this to a keyboard shortcut)
  type       open the box to type a question
  ask TEXT   ask a question from the terminal
  stop       stop listening or speaking
  waiting    show every agent that is waiting for you
  quit       quit Vesper
  setup      set up everything Vesper needs, step by step (asks before each change; --yes to accept all)
  check      show what works on this laptop: server, keys, microphone, speech, desktop, and the setup steps
  shortcut   add Ctrl+Alt+Space → talk and Ctrl+Alt+Esc → stop (GNOME; prints the steps for other desktops)
  install    add Vesper to your app menu (--autostart also starts it when you log in) and install the
             Vesper Windows GNOME extension (switching windows on Wayland; active after the next login)
  hands      the computer agent's tool server (MCP on stdio; run with /usr/bin/python3 for AT-SPI)
  guard      the computer agent's safety hook (Claude Code PreToolUse, reads the event on stdin)
"""

from __future__ import annotations

import ast
import os
import shutil
import subprocess
import sys

from . import config

SCRIPT = config.ROOT / "vesper.sh"


def prefer_xwayland() -> None:
    """On Wayland, apps can't keep a window on top or place it. Under XWayland they can."""
    if os.environ.get("WAYLAND_DISPLAY") and os.environ.get("DISPLAY") and not os.environ.get("QT_QPA_PLATFORM") \
            and os.environ.get("VESPER_NATIVE_WAYLAND") != "1":
        os.environ["QT_QPA_PLATFORM"] = "xcb"


def check() -> int:
    from .hear import whisper_available
    from .server import AgentPlayer, ServerError

    ok = lambda b: "✓" if b else "✗"
    print("Vesper for Linux: what works here\n")
    try:
        n = len(AgentPlayer().sessions())
        print(f"{ok(True)} Agent Player at {config.SERVER} ({n} sessions)")
    except ServerError as e:
        print(f"{ok(False)} Agent Player: {e.explanation}")
    keys = config.keys()
    print(f"  .env read from {config.env_file()}")
    for k in config.KEY_NAMES:
        print(f"{ok(k in keys)} {k}{'' if k in keys else ' (not set)'}")
    try:
        import sounddevice as sd
        inputs = [d["name"] for d in sd.query_devices() if d["max_input_channels"] > 0]
        print(f"{ok(bool(inputs))} microphone: {inputs[0] if inputs else 'none found'}")
    except OSError:
        print(f"{ok(False)} microphone: PortAudio missing (sudo apt install libportaudio2)")
    hear = ("Deepgram Nova-3" if "DEEPGRAM_API_KEY" in keys else "ElevenLabs Scribe" if "ELEVENLABS_API_KEY" in keys
            else "Whisper (offline)" if whisper_available() else None)
    print(f"{ok(bool(hear))} speech in: {hear or 'none. Add DEEPGRAM_API_KEY or ELEVENLABS_API_KEY to .env, or: .venv/bin/pip install faster-whisper'}")
    out = [n for n, have in (("ElevenLabs", "ELEVENLABS_API_KEY" in keys), ("Deepgram Aura", "DEEPGRAM_API_KEY" in keys),
                             ("espeak-ng", bool(shutil.which("espeak-ng") or shutil.which("spd-say")))) if have]
    print(f"{ok(bool(out))} speech out: {', '.join(out) or 'none. sudo apt install espeak-ng'}")
    session = os.environ.get("XDG_SESSION_TYPE") or ("wayland" if os.environ.get("WAYLAND_DISPLAY") else "x11" if os.environ.get("DISPLAY") else "none")
    print(f"{ok(session != 'none')} desktop: {session}" + (" (Vesper runs through XWayland so it can stay on top)" if session == "wayland" and os.environ.get("DISPLAY") else ""))
    print(f"{ok(bool(shutil.which('xdotool')))} Take me back: {'xdotool found' if shutil.which('xdotool') else 'sudo apt install xdotool (X11 windows only)'}")
    hands = subprocess.run(["/usr/bin/python3", "-c", "import gi; gi.require_version('Atspi', '2.0')"], capture_output=True).returncode == 0
    print(f"{ok(hands)} computer hands (AT-SPI): {'ready' if hands else 'sudo apt install python3-gi gir1.2-atspi-2.0'}")
    from .setup import report
    print("\nSetup (./vesper.sh setup fixes these):")
    for step, done, detail in report():
        print(f"{ok(done)} {step.title}: {detail}")
    print()
    print(f"{ok(bool(shutil.which('notify-send')))} notifications: {'notify-send found' if shutil.which('notify-send') else 'sudo apt install libnotify-bin'}")
    return 0


def shortcut() -> int:
    command = f"{SCRIPT} talk"
    desktop = (os.environ.get("XDG_CURRENT_DESKTOP") or "").lower()
    if "gnome" in desktop or "unity" in desktop or "cinnamon" in desktop:
        if not shutil.which("gsettings"):
            print("gsettings not found.")
            return 1
        base = "org.gnome.settings-daemon.plugins.media-keys"
        raw = subprocess.run(["gsettings", "get", base, "custom-keybindings"], capture_output=True, text=True).stdout.strip()
        current = ast.literal_eval(raw.removeprefix("@as ")) if raw else []
        bindings = (("vesper-talk", "Vesper: talk", command, "<Control><Alt>space"),
                    ("vesper-stop", "Vesper: stop", f"{SCRIPT} stop", "<Control><Alt>Escape"))
        paths = [f"/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/{slug}/" for slug, *_ in bindings]
        if any(p not in current for p in paths):
            subprocess.run(["gsettings", "set", base, "custom-keybindings", str([*current, *[p for p in paths if p not in current]])], check=True)
        for path, (_, name, cmd, keys) in zip(paths, bindings):
            schema = f"{base}.custom-keybinding:{path}"
            for key, value in (("name", name), ("command", cmd), ("binding", keys)):
                subprocess.run(["gsettings", "set", schema, key, value], check=True)
        print("Done: Ctrl+Alt+Space talks to Vesper, Ctrl+Alt+Esc stops whatever it's doing. "
              "Change them in Settings → Keyboard → Custom Shortcuts.")
        return 0
    print("Add a custom keyboard shortcut in your desktop's settings:")
    print(f"  command:  {command}")
    print("  keys:     Ctrl+Alt+Space (or any you like)")
    print(f"And one to stop Vesper: command {SCRIPT} stop, keys Ctrl+Alt+Esc.")
    print("KDE: System Settings → Shortcuts → Add New → Command or Script.")
    return 0


EXTENSION = "vesper-windows@agent-player"


def extension_state() -> str:
    """running, installed (waiting for the next login), or missing."""
    try:
        probe = subprocess.run(["gdbus", "introspect", "--session", "--dest", "org.agentplayer.VesperWindows",
                                "--object-path", "/org/agentplayer/VesperWindows"], capture_output=True, timeout=3)
        if probe.returncode == 0:
            return "running"
    except (OSError, subprocess.SubprocessError):
        pass
    target = config.Path.home() / ".local/share/gnome-shell/extensions" / EXTENSION
    return "installed" if target.is_dir() else "missing"


def install_extension() -> None:
    """Copy the Vesper Windows extension into GNOME Shell's folder and enable it (GNOME loads it at the next login)."""
    if "gnome" not in (os.environ.get("XDG_CURRENT_DESKTOP") or "").lower():
        print("Not GNOME: skipped the Vesper Windows extension (window switching uses clicks instead).")
        return
    source = config.ROOT / "vesper_linux" / "gnome-extension" / EXTENSION
    target = config.Path.home() / ".local/share/gnome-shell/extensions" / EXTENSION
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(source, target)
    # GNOME refuses `gnome-extensions enable` for an extension it hasn't loaded yet, and on Wayland it loads new
    # ones only at login. So turn it on in the settings GNOME reads at login, as well as live.
    subprocess.run(["gnome-extensions", "enable", EXTENSION], capture_output=True)
    for key, present in (("enabled-extensions", True), ("disabled-extensions", False)):
        raw = subprocess.run(["gsettings", "get", "org.gnome.shell", key], capture_output=True, text=True).stdout.strip()
        try:
            current = ast.literal_eval(raw.removeprefix("@as ")) if raw else []
        except (ValueError, SyntaxError):
            continue
        wanted = [u for u in current if u != EXTENSION] + ([EXTENSION] if present else [])
        if wanted != current:
            subprocess.run(["gsettings", "set", "org.gnome.shell", key, str(wanted)], capture_output=True)
    if extension_state() == "running":
        print("Vesper Windows extension: running.")
    else:
        print("Installed the Vesper Windows GNOME extension. Log out and back in once to start it "
              "(GNOME on Wayland loads new extensions only at login).")


def menu_entry(autostart: bool) -> None:
    entry = f"""[Desktop Entry]
Type=Application
Name=Vesper
Comment=Voice companion for your Claude Code agents
Exec={SCRIPT}
Icon={config.ROOT / 'web' / 'brand' / 'icon-512.png'}
Terminal=false
Categories=Development;Utility;
StartupWMClass=vesper
"""
    apps = config.Path.home() / ".local" / "share" / "applications"
    apps.mkdir(parents=True, exist_ok=True)
    (apps / "vesper.desktop").write_text(entry)
    print(f"Added Vesper to your app menu ({apps / 'vesper.desktop'}).")
    if autostart:
        auto = config.Path(os.environ.get("XDG_CONFIG_HOME") or config.Path.home() / ".config") / "autostart"
        auto.mkdir(parents=True, exist_ok=True)
        (auto / "vesper.desktop").write_text(entry)
        print(f"Vesper will start when you log in ({auto / 'vesper.desktop'}).")


def install(autostart: bool) -> int:
    menu_entry(autostart)
    install_extension()
    return 0


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "run"
    if cmd in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    if cmd == "check":
        return check()
    if cmd == "setup":
        from .setup import run as setup
        return setup(yes="--yes" in argv or "-y" in argv)
    if cmd == "shortcut":
        return shortcut()
    if cmd == "install":
        return install("--autostart" in argv)
    if cmd == "hands":
        from .hands.server import run as hands
        return hands()
    if cmd == "guard":
        from .guard import run as guard
        return guard()
    if cmd in ("talk", "type", "stop", "waiting", "quit", "ask"):
        from .control import send_command
        line = cmd if cmd != "ask" else "ask " + " ".join(argv[1:])
        if send_command(line):
            return 0
        if cmd in ("talk", "type"):  # not running yet: start it, then do what was asked
            prefer_xwayland()
            subprocess.Popen([sys.executable, "-m", "vesper_linux"], cwd=config.ROOT, start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            import time
            for _ in range(40):
                time.sleep(0.25)
                if send_command(line):
                    return 0
        print("Vesper isn't running. Start it with ./vesper.sh")
        return 1
    if cmd != "run":
        print(__doc__)
        return 2
    prefer_xwayland()
    # Ubuntu's desktop portal refuses a second app id for the same connection. Harmless, but it reads like a crash.
    rules = os.environ.get("QT_LOGGING_RULES", "")
    # With the desktop accessibility switch on, screen-reader tools query Vesper's own window, and Qt logs each optional
    # request it doesn't answer ("does not implement GetApplicationBusAddress"). And for Hindi text Qt notes that Jost
    # has no Devanagari ("OpenType support missing for "Jost", script 11") before using Noto Sans Devanagari. Both harmless.
    quiet = ("qt.qpa.services=false", "qt.accessibility.atspi=false", "qt.text.font.db=false")
    os.environ["QT_LOGGING_RULES"] = ";".join(r for r in (rules, *quiet) if r)
    from .app import run
    return run()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
