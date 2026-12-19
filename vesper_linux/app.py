"""Vesper's controller: wires the server, the watcher, speech in and out, and the windows.

Threads do the slow work (network, microphone, speech); Qt signals bring their results to the
UI thread. A Unix socket lets `./vesper.sh talk` (bound to a keyboard shortcut) reach the
running app, which is how push-to-talk works on Wayland, where apps can't grab global keys.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
import time

from PyQt6.QtCore import QObject, QTimer, pyqtSignal
from PyQt6.QtWidgets import QApplication

from . import approval, config
from .agent import Cancelled, ComputerAgent, Unavailable
from . import activity, reflex, safety, takeover
from .brain import Brain, Reply, is_stop, requests_app_control
from .hands_client import HandsClient
from .control import send_command, socket_path
from .hear import HearError, Hearing
from .server import AgentPlayer, ServerError
from .signals import NEEDS, Watcher, spoken
from .speak import Speaker
from .ui import AskBox, Card, CardStack, Orb, build_menu, load_fonts, tray_icon


class Vesper(QObject):
    sessions_arrived = pyqtSignal(object, bool)
    online_changed = pyqtSignal(bool)
    level_changed = pyqtSignal(float)
    heard_partial = pyqtSignal(str)
    heard = pyqtSignal(str)
    replied = pyqtSignal(object, str)
    failed = pyqtSignal(str)
    state_changed = pyqtSignal()
    command_received = pyqtSignal(str)
    sent = pyqtSignal(str, str)
    approval_requested = pyqtSignal(object, str)
    stepped = pyqtSignal(str)
    watching_arrived = pyqtSignal(object, object)  # watched projects, recent projects (or None to keep)

    def __init__(self, app: QApplication):
        super().__init__()
        self.app = app
        self.settings = config.Settings()
        self.keys = config.keys()
        self.server = AgentPlayer()
        self.watcher = Watcher()
        self.recent_projects: list[dict] = []  # for the Watching menu; the tray menu needs it at startup
        self.brain = Brain(self.server, self.watcher.sessions)
        self.hearing = Hearing(self.keys, self.settings, on_level=self.level_changed.emit, on_partial=self.heard_partial.emit)
        self.speaker = Speaker(self.keys, self.settings)
        self.computer = ComputerAgent()
        self.hands = HandsClient()  # the fast path's own line to the hands
        self.browser = ""
        self.stop = threading.Event()
        self.listen_stop: threading.Event | None = None
        self.thinking = False
        self.speaking = False
        self.turn = 0
        self.conversation = 0  # bumped to end a conversation: a pending follow-up then doesn't start
        self.approval: dict | None = None  # the one action waiting for the user's yes

        load_fonts()
        self.orb = Orb()
        self.cards = CardStack(self.orb)
        self.ask_box = AskBox(self.orb)
        self.cards.ask_box = self.ask_box
        self.ask_box.toggled.connect(self.cards.place)
        self.place_orb()
        self.orb.clicked.connect(self.talk_or_type)
        self.orb.menu_requested.connect(lambda pos: build_menu(self.orb, self).exec(pos))
        self.orb.moved.connect(self.remember_orb)
        self.ask_box.asked.connect(self.ask)
        self.tray = tray_icon(self)

        self.sessions_arrived.connect(self.on_sessions)
        self.online_changed.connect(self.orb.set_offline)
        self.level_changed.connect(self.orb.set_level)
        self.heard_partial.connect(self.on_partial)
        self.heard.connect(self.on_heard)
        self.replied.connect(self.on_reply)
        self.failed.connect(self.on_failed)
        self.state_changed.connect(self.show_state)
        self.command_received.connect(self.on_command)
        self.sent.connect(self.on_sent)
        self.approval_requested.connect(self.on_approval)
        self.stepped.connect(self.on_step)
        self.watching_arrived.connect(self.on_watching)
        self.stop_reason: str | None = None  # why the agent was stopped, shown instead of a silent stop
        self.resume_ready = False  # after a stop, "continue" goes straight back to the agent
        self.work_since = 0.0
        self.take_over_streak = 0
        self.take_over_ticks = 0
        self.guard = QTimer(self, interval=250)
        self.guard.timeout.connect(self.watch_take_over)
        self._idle = self._windows = None

        self.orb.show()
        threading.Thread(target=self.watch, daemon=True).start()
        threading.Thread(target=self.serve_commands, daemon=True).start()
        threading.Thread(target=self.warm_up, daemon=True).start()

    # ---- windows ----
    def place_orb(self) -> None:
        pos = self.settings["orb"]
        screen = self.app.primaryScreen().availableGeometry()
        if isinstance(pos, list) and len(pos) == 2 and any(s.availableGeometry().contains(*pos) for s in self.app.screens()):
            self.orb.move(*pos)
        else:
            self.orb.move(screen.right() - self.orb.width() - 24, screen.bottom() - self.orb.height() - 24)

    def remember_orb(self) -> None:
        if not hasattr(self, "_save_orb"):
            self._save_orb = QTimer(self, singleShot=True, interval=600)
            self._save_orb.timeout.connect(lambda: self.settings.set("orb", [self.orb.x(), self.orb.y()]))
        self._save_orb.start()

    def show_state(self) -> None:
        state = ("waiting" if self.approval else "listening" if self.listen_stop else "working" if self.computer.working
                 else "thinking" if self.thinking else "speaking" if self.speaking else "idle")
        self.orb.set_state(state)
        self.orb.setToolTip({"waiting": "Waiting for you to approve", "listening": "Listening", "working": "Working on your computer",
                             "thinking": "Thinking", "speaking": "Speaking"}.get(state, "Vesper"))

    # ---- the server's live sessions ----
    def watch(self) -> None:
        delay = 1.0
        online = None
        while not self.stop.is_set():
            try:
                watching = self.server.watching()
                self.watching_arrived.emit(watching.get("projects") or [], watching.get("recent") or [])
                items = self.server.sessions()
                if online is not True:
                    online = True
                    self.online_changed.emit(False)
                self.sessions_arrived.emit(items, True)
                delay = 1.0
                for ev in self.server.events(self.stop):
                    if ev.get("type") == "sessions":
                        self.sessions_arrived.emit(ev.get("items") or [], bool(ev.get("full")))
            except ServerError:
                if online is not False:
                    online = False
                    self.online_changed.emit(True)
            self.stop.wait(delay)
            delay = min(delay * 2, 10.0)

    def on_sessions(self, items: list, full: bool) -> None:
        for c in self.watcher.update(items, full):
            self.session_card(c)
            if self.settings["announce"] and not (self.listen_stop or self.thinking or self.speaking):
                self.say(spoken(c))
        for card in list(self.cards.cards):  # a request card goes once the session moves on
            if card.kind == NEEDS and card.key and not self.watcher.still_needs(card.key.removeprefix("s:")):
                self.cards.remove(card)
        self.orb.set_badge(len(self.watcher.waiting()))

    # ---- what Vesper watches ----
    def on_watching(self, projects: list, recent) -> None:
        self.watcher.watched = list(projects)
        if recent is not None:
            self.recent_projects = list(recent)
        for card in list(self.cards.cards):  # a project you stopped watching takes its cards with it
            s = self.watcher.sessions.get((card.key or "").removeprefix("s:")) if (card.key or "").startswith("s:") else None
            if s and not self.watcher.is_watched(s):
                self.cards.remove(card)
        self.orb.set_badge(len(self.watcher.waiting()))

    def toggle_watch(self, project: dict, on: bool) -> None:
        def work():
            res = self.server.set_watch(project["cwd"], project.get("name") or "", on)
            self.watching_arrived.emit(res.get("projects") or [], res.get("recent"))
        self.run_bg(work)

    def session_card(self, c: dict) -> Card:
        card = Card(c["kind"], c["project"], key="s:" + c["sid"])
        if c["task"]:
            card.add_line(c["task"], "task")
        card.add_line(c["line"])
        if c.get("review"):
            card.add_line("Check before you trust it: " + c["review"], "note")
        buttons = [(o, lambda _=False, o=o: self.confirm_option(card, c, o), True) for o in c["options"]]
        buttons.append(("Open", lambda: self.brain.open_page(f"#/s/{c['sid']}"), False))
        if c.get("cwd"):
            buttons.append(("Take me there", lambda: self.run_bg(lambda: self.server.focus(c["cwd"])), False))
        card.set_buttons(buttons)
        self.cards.add(card)
        if c["kind"] != NEEDS:
            card.expire_in(20 if c["kind"] == "done" else 40)
        return card

    def show_waiting(self) -> None:
        waiting = self.watcher.waiting()
        if not waiting:
            card = self.cards.add(Card("answer", "", key="waiting"))
            card.add_line("Nothing is waiting for you right now.")
            card.expire_in(6)
            return
        for c in reversed(waiting):
            self.session_card(c)

    # ---- one-click options: a 4-second countdown you can cancel, then the reply goes to the session ----
    def confirm_option(self, card: Card, c: dict, option: str) -> None:
        left = [4]
        note = card.add_line("", "note")
        timer = QTimer(card, interval=1000)

        def cancel():
            timer.stop()
            note.deleteLater()
            card.lines.remove(note)
            self.session_card(c)

        def tick():
            if left[0] == 0:
                timer.stop()
                note.setText(f"Sending “{option}”…")
                card.set_buttons([])
                fork = time.time() * 1000 - (c.get("updatedAt") or 0) < 3600_000  # probably open in your editor
                self.run_bg(lambda: self.server.reply(c["sid"], option, fork),
                            done=lambda: self.sent.emit(card.key or "", "Sent. It continues in a copy of the session (your editor keeps the original)."
                                                         if fork else "Sent to the session."))
                return
            note.setText(f"Sending “{option}” in {left[0]}…")
            left[0] -= 1

        card.set_buttons([("Cancel", cancel, False)])
        timer.timeout.connect(tick)
        tick()
        timer.start()

    def on_sent(self, key: str, text: str) -> None:
        card = self.cards.find(key)
        if card:
            card.lines[-1].setText(text)
            card.expire_in(5)

    # ---- approval: nothing irreversible happens without the user's clear yes ----
    def on_approval(self, conn, raw: str) -> None:
        try:
            info = json.loads(raw)
            summary = str(info.get("summary") or "").strip()
        except (ValueError, AttributeError):
            summary = ""
        if not summary or self.approval:
            self._answer(conn, False, "Another approval is already waiting." if summary else "Unreadable request.")
            return
        card = Card("approve", key="approval")
        card.add_line(summary)
        if info.get("detail"):
            card.add_line(str(info["detail"]), "note")
        hint = card.add_line("Say “haan” to go ahead or “nahi” to cancel.", "you")
        timer = QTimer(card, singleShot=True, interval=int((approval.WAIT_SECONDS - 5) * 1000))
        timer.timeout.connect(lambda: self.finish_approval(False, "The user didn't answer in time, so nothing was done."))
        self.approval = {"conn": conn, "card": card, "hint": hint, "timer": timer}
        card.set_buttons([("Approve", lambda: self.finish_approval(True), True),
                          ("Don't", lambda: self.finish_approval(False, "The user said no, so nothing was done."), False)])
        card.closed.connect(lambda _: self.finish_approval(False, "The user dismissed it, so nothing was done."))
        self.cards.add(card)
        self.orb.show()
        self.orb.raise_()
        timer.start()
        if self.settings["speak"]:
            self.speaker.stop()

            def work():
                self.speaking = True
                self.state_changed.emit()
                try:
                    self.speaker.speak(f"{summary}. Go ahead?")
                finally:
                    self.speaking = False
                    self.state_changed.emit()
                if self.hearing.engine():
                    self.command_received.emit("approval-listen")

            threading.Thread(target=work, daemon=True).start()

    def answer_approval(self, text: str) -> None:
        verdict = approval.spoken_answer(text)
        if verdict is None:
            if self.approval:
                self.approval["hint"].setText((f"You: {text}. " if text else "") + "I didn't catch a clear yes or no. Use the buttons, or press talk and say it again.")
            return
        self.finish_approval(verdict, "" if verdict else f"The user said no (“{text}”), so nothing was done.")

    def finish_approval(self, ok: bool, why: str = "") -> None:
        pending, self.approval = self.approval, None
        if not pending:
            return
        pending["timer"].stop()
        if self.listen_stop:
            self.listen_stop.set()
        self._answer(pending["conn"], ok, why)
        card = pending["card"]
        if card in self.cards.cards:
            pending["hint"].setText("Approved. Going ahead." if ok else "Cancelled. Nothing was done.")
            card.set_buttons([])
            card.expire_in(5)

    @staticmethod
    def _answer(conn, ok: bool, why: str = "") -> None:
        try:
            conn.sendall(("yes\n" if ok else f"no {why}\n").encode())
        except OSError:
            pass  # the asker already gave up; nothing runs either way
        finally:
            conn.close()

    # ---- talking ----
    def talk_or_type(self) -> None:
        if self.hearing.engine() or self.listen_stop or self.speaking:
            self.talk()
        else:
            self.ask_box.open()

    def talk(self, follow_up: bool = False) -> None:
        """Press once to ask; press again to finish early. Pressing while Vesper speaks cuts it off and listens.
        `follow_up`: Vesper listening on its own for the next sentence of a conversation."""
        if self.listen_stop:
            self.listen_stop.set()
            return
        if self.speaking:
            self.speaker.stop()
        if self.thinking and not self.approval and not self.computer.working:
            return
        stop = threading.Event()
        self.listen_stop = stop
        self.show_state()
        if self.approval:
            self.approval["hint"].setText("Listening…")
        else:
            self.cards.add(Card("answer", "listening…", key="turn")).add_line("…", "you")
        threading.Thread(target=self._listen, args=(stop, follow_up), daemon=True).start()

    def _listen(self, stop: threading.Event, follow_up: bool = False) -> None:
        try:
            text = self.hearing.listen(stop, follow_up)
        except HearError as e:
            text = ""
            self.failed.emit(str(e))
        except Exception as e:  # a broken device or library must not take the orb down
            text = ""
            self.failed.emit(f"Listening failed: {e}")
        finally:
            self.listen_stop = None
            self.state_changed.emit()
        if text:
            self.heard.emit(text)
        else:
            self.heard.emit("")

    def on_partial(self, text: str) -> None:
        if self.approval:
            self.approval["hint"].setText(f"You: {text}" if text and text != "…" else "…")
            return
        card = self.cards.find("turn")
        if card and card.lines:
            card.lines[0].setText(f"You: {text}" if text and text != "…" else text)

    def on_heard(self, text: str) -> None:
        if self.approval:
            self.answer_approval(text)
            return
        if not text:
            card = self.cards.find("turn")
            if card and card.kind == "answer" and not self.thinking:
                self.cards.remove(card)
            return
        self.ask(text)

    def ask(self, text: str) -> None:
        if not self.thinking and self.resume_ready and takeover.CONTINUE.match(text.strip()):
            return self.resume(text)
        self.resume_ready = False
        if self.thinking:
            if self.computer.working:  # while it works: "ruk" stops it, anything else steers it
                if is_stop(text):
                    self.computer.stop()
                else:
                    self.steer(text)
            return
        self.turn += 1
        turn = self.turn
        card = Card("answer", "thinking…", key="turn")
        card.add_line(f"You: {text}", "you")
        self.cards.add(card)
        self.thinking = True
        self.show_state()

        def work():
            try:
                fast = None if is_stop(text) or requests_app_control(text) else reflex.match(text)
                if fast:  # a short, common command: no model, about a second
                    reply = self.run_fast(text, fast) or self.on_computer(text, turn)
                else:
                    reply = self.brain.turn(text)
                    if reply.action == "computer":
                        planned = reflex.from_router(reply.steps, self.browser) if reply.steps else None
                        reply = (self.run_fast(text, planned) if planned else None) or self.on_computer(text, turn)
            except Exception as e:
                reply = Reply(f"Something went wrong: {e}", ok=False)
            if reply is None or turn != self.turn:
                return  # a newer request took over
            self.thinking = False
            self.replied.emit(reply, str(turn))
            self.state_changed.emit()

        threading.Thread(target=work, daemon=True).start()

    # ---- staying in control: Stop, taking over, WhatsApp coming to the front ----
    def stop_work(self, reason: str = "Stopped. Say “continue” to carry on.") -> None:
        """Stop the computer agent now; the card says why, and "continue" resumes."""
        if self.computer.working:
            self.stop_reason = reason
            self.resume_ready = True
            self.computer.stop()
        self.speaker.stop()

    def watch_take_over(self) -> None:
        """Every quarter second while the agent works: did the user take the keyboard or mouse, or did WhatsApp come up?"""
        if not self.computer.working:
            self.guard.stop()
            return
        self.show_state()
        if self.approval or self.listen_stop or time.monotonic() - self.work_since < takeover.GRACE:
            self.take_over_streak = 0  # reaching for Approve, or pressing talk to steer, isn't taking over
            return
        from PyQt6.QtDBus import QDBusConnection, QDBusInterface
        if self._idle is None:
            bus = QDBusConnection.sessionBus()
            self._idle = QDBusInterface("org.gnome.Mutter.IdleMonitor", "/org/gnome/Mutter/IdleMonitor/Core", "org.gnome.Mutter.IdleMonitor", bus)
            self._windows = QDBusInterface("org.agentplayer.VesperWindows", "/org/agentplayer/VesperWindows", "org.agentplayer.VesperWindows", bus)
        args = self._idle.call("GetIdletime").arguments()
        if args and takeover.user_input(float(args[0]), time.time(), activity.last()):
            self.take_over_streak += 1
        else:
            self.take_over_streak = 0
        if self.take_over_streak >= takeover.STREAK:
            self.take_over_streak = 0
            self.stop_work("You took over, so I stopped. Say “continue” when you want me to carry on.")
            return
        self.take_over_ticks += 1
        if self.take_over_ticks % 4 == 0:  # once a second: WhatsApp or Telegram in front stops the work
            listed = self._windows.call("List").arguments()
            try:
                front = next((w for w in json.loads(listed[0])["windows"] if w.get("focused")), None) if listed else None
            except (ValueError, KeyError, TypeError):
                front = None
            if front and any(safety.mentions_blocked_app(str(front.get(k) or "")) for k in ("title", "app", "app_id")):
                self.stop_work("WhatsApp or Telegram came to the front, so I stopped; I never work in them. Switch away and say “continue”.")

    # ---- the fast path: simple commands straight through the hands ----
    def warm_up(self) -> None:
        """Start the hands and the computer agent in the background, so the first request doesn't wait for them."""
        try:
            out = subprocess.run(["xdg-settings", "get", "default-web-browser"], capture_output=True, text=True, timeout=3).stdout.strip()
            self.browser = out.removesuffix(".desktop")
        except (OSError, subprocess.SubprocessError):
            pass
        if ComputerAgent.available() is None:
            try:
                self.hands.warm()
                self.computer.warm()
            except Exception:  # warming is only a head start; a real request starts them again
                pass

    def run_fast(self, text: str, steps: list) -> Reply | None:
        """Runs on a worker thread. A Reply when the steps did it; None to hand the request to the agent instead."""
        self.stepped.emit(reflex.summary(steps))
        out = ""
        for tool, args in steps:
            ok, out = self.hands.call(tool, args)
            if not ok:
                if "WhatsApp" in out or "Not done" in out or "Not pressed" in out:
                    return Reply(out, ok=False)  # refused on purpose: don't let the agent try another way
                return None
        self.brain.remember(text, out or "Done.")
        if steps[0][0] == "screenshot":
            return Reply("Saved a screenshot in Pictures/Screenshots.", action="done")
        return Reply("Done.", action="done")

    # ---- the computer agent ----
    def on_computer(self, text: str, turn: int) -> Reply | None:
        """Runs on a worker thread. None when a newer request took over."""
        missing = ComputerAgent.available()
        if missing:
            return Reply(missing, ok=False)
        self.stepped.emit("working…")
        try:
            out = self.computer.run(text, step=self.stepped.emit)
        except Cancelled:
            reason, self.stop_reason = self.stop_reason, None
            if turn != self.turn:
                return None
            return Reply(reason, action="done") if reason else Reply("", action="stop")
        except Unavailable as e:
            return Reply(str(e), ok=False)
        self.brain.remember(text, out)
        if out == "SKIP":
            return Reply("", action="stop")
        if out in ("DONE", ""):
            return Reply("Done.", action="done")
        return Reply(out)

    def resume(self, text: str) -> None:
        """"continue" after a stop: straight back to the agent, which still has the conversation."""
        self.resume_ready = False
        self.turn += 1
        turn = self.turn
        card = Card("answer", "working…", key="turn")
        card.add_line(f"You: {text}", "you")
        self.cards.add(card)
        self.thinking = True
        self.show_state()

        def work():
            try:
                reply = self.on_computer("Continue where you stopped: the user is done and hands the screen back to you.", turn)
            except Exception as e:
                reply = Reply(f"Something went wrong: {e}", ok=False)
            if reply is None or turn != self.turn:
                return
            self.thinking = False
            self.replied.emit(reply, str(turn))
            self.state_changed.emit()

        threading.Thread(target=work, daemon=True).start()

    def steer(self, text: str) -> None:
        self.turn += 1
        turn = self.turn
        card = self.cards.find("turn") or self.cards.add(Card("answer", key="turn"))
        card.add_line(f"You: {text}", "you")
        card.where.setText("working…")

        def work():
            try:
                reply = self.on_computer(text, turn)
            except Exception as e:
                reply = Reply(f"Something went wrong: {e}", ok=False)
            if reply is None or turn != self.turn:
                return
            self.thinking = False
            self.replied.emit(reply, str(turn))
            self.state_changed.emit()

        threading.Thread(target=work, daemon=True).start()

    def on_step(self, text: str) -> None:
        card = self.cards.find("turn")
        if card:
            card.where.setText(text[:60])
            if text == "working…":  # the agent started: a Stop button, and the take-over watch
                card.set_buttons([("Stop", lambda: self.stop_work(), False)])
        if text == "working…":
            self.work_since = time.monotonic()
            self.take_over_streak = 0
            self.guard.start()
        self.show_state()

    def on_reply(self, reply: Reply, turn: str) -> None:
        card = self.cards.find("turn")
        if reply.action == "stop":
            self.conversation += 1  # "bas", "ruko", "thank you": the conversation is over
            self.speaker.stop()
            if card:
                self.cards.remove(card)
            return
        if not card:
            card = self.cards.add(Card("answer", key="turn"))
        card.where.setText("")
        if not reply.ok:
            card.tag.setStyleSheet(card.tag.styleSheet().replace("#c7d2fe", "#fb7185"))
            card.accent = 0xFB7185
            card.update()
        card.add_line(reply.text)
        buttons = []
        for sid in reply.session_ids[:2]:
            s = self.watcher.sessions.get(sid) or {}
            name = s.get("projectName") or "session"
            buttons.append((f"Open {name}" if len(name) <= 22 else f"Open {name[:20]}…", lambda _=False, sid=sid: self.brain.open_page(f"#/s/{sid}"), False))
        if reply.session_ids and (self.watcher.sessions.get(reply.session_ids[0]) or {}).get("cwd") and reply.action != "focus":
            first = reply.session_ids[0]
            buttons.append(("Take me there", lambda: self.run_bg(lambda: self.brain.act("focus", first)), False))
        card.set_buttons(buttons)
        if reply.watching is not None:
            self.on_watching(reply.watching, None)
        card.key = f"answer:{turn}"
        card.expire_in(8 if reply.action == "done" else 60)
        self.cards.refresh()
        follow = self.conversation if self.settings["conversation"] and self.hearing.engine() else None
        if self.settings["speak"] and reply.action != "done":
            self.say(reply.text, follow_up=follow)
        elif follow is not None:
            QTimer.singleShot(400, lambda: self.follow_up(follow))

    def follow_up(self, conversation: int) -> None:
        """Listen for the next sentence of a conversation, unless something else has started or it was ended."""
        if conversation != self.conversation or self.listen_stop or self.speaking or self.approval:
            return
        if self.thinking and not self.computer.working:
            return
        self.talk(follow_up=True)

    def on_failed(self, message: str) -> None:
        card = self.cards.find("turn") or self.cards.add(Card("error", key="turn"))
        card.where.setText("")
        card.add_line(message, "note")
        card.key = f"error:{time.time()}"
        card.expire_in(12)

    def say(self, text: str, follow_up: int | None = None) -> None:
        """Speak; with `follow_up` (a conversation number), listen for the reply once the speech ends."""
        if not text:
            return
        self.speaker.stop()

        def work():
            self.speaking = True
            self.state_changed.emit()
            try:
                self.speaker.speak(text)
            finally:
                self.speaking = False
                self.state_changed.emit()
            if follow_up is not None:
                self.command_received.emit(f"follow-up {follow_up}")

        threading.Thread(target=work, daemon=True).start()

    def take_me_back(self) -> None:
        def work():
            try:
                self.server.back()
            except ServerError as e:
                self.failed.emit(e.explanation)
        threading.Thread(target=work, daemon=True).start()

    def run_bg(self, fn, done=None) -> None:
        def work():
            try:
                note = fn()
                if isinstance(note, str):
                    self.failed.emit(note)
                elif done:
                    done()
            except ServerError as e:
                self.failed.emit(e.explanation)
        threading.Thread(target=work, daemon=True).start()

    # ---- `./vesper.sh talk` and friends ----
    def serve_commands(self) -> None:
        path = socket_path()
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(path))
        os.chmod(path, 0o600)
        srv.listen(4)
        srv.settimeout(1)
        while not self.stop.is_set():
            try:
                conn, _ = srv.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            conn.settimeout(2)
            try:
                line = conn.recv(16384).decode("utf-8", "replace").strip()
            except OSError:
                conn.close()
                continue
            if line.startswith("approve "):  # the asker waits on this connection for the answer
                self.approval_requested.emit(conn, line.removeprefix("approve "))
                continue
            conn.close()
            if line:
                self.command_received.emit(line)
        srv.close()
        try:
            path.unlink()
        except OSError:
            pass

    def on_command(self, line: str) -> None:
        cmd, _, arg = line.partition(" ")
        if cmd == "talk":
            self.talk_or_type()
        elif cmd == "type":
            self.ask_box.open()
        elif cmd == "stop":
            if self.listen_stop:
                self.listen_stop.set()
            self.speaker.stop()
            self.stop_work()
            self.conversation += 1
        elif cmd == "ask" and arg:
            self.ask(arg)
        elif cmd == "follow-up":
            if arg.isdigit():
                self.follow_up(int(arg))
        elif cmd == "approval-listen":
            if self.approval and not self.listen_stop:
                self.talk()
        elif cmd == "waiting":
            self.show_waiting()
        elif cmd == "show":
            self.orb.show()
            self.orb.raise_()
        elif cmd == "quit":
            self.quit()

    def quit(self) -> None:
        self.stop.set()
        self.speaker.stop()
        self.computer.shutdown()
        self.hands.close()
        if self.listen_stop:
            self.listen_stop.set()
        self.app.quit()


def run() -> int:
    if send_command("show"):
        print("Vesper is already running.")
        return 0
    app = QApplication([])
    app.setApplicationName("Vesper")
    app.setDesktopFileName("vesper")
    app.setQuitOnLastWindowClosed(False)
    vesper = Vesper(app)
    code = app.exec()
    vesper.stop.set()
    return code
