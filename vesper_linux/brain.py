"""One turn: local commands and safety first, then Agent Player's answer, then its action."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field

from .server import AgentPlayer, ServerError

REFUSAL = "WhatsApp aur Telegram main nahi kholta, wo aapko khud karna hoga."
STOP_WORDS = {"ruko", "ruk", "ruk jao", "stop", "bas", "chup", "chup karo", "shh", "quiet", "enough", "bas itna hi", "bas itna",
              "thanks", "thank you", "thank you vesper", "thanks vesper", "shukriya", "dhanyavaad", "thats all", "that is all",
              "बस", "रुको", "शुक्रिया", "धन्यवाद", "बस इतना ही"}
_CONTROLS = {"open", "launch", "read", "send", "message", "reply", "check", "browse", "view", "navigate", "post",
             "access", "control", "forward", "download", "use", "show", "khol", "kholo", "bhej", "bhejo", "padh",
             "padho", "chala", "dikhao", "dikha", "देखो", "दिखाओ", "दिखा", "जवाब", "खोल", "खोलो", "भेज", "भेजो", "पढ़", "पढ़ो"}
_APPS = {"whatsapp", "whatsap", "watsapp", "whatsupapp", "telegram", "telegrm", "व्हाट्सएप", "व्हाट्सऐप", "वॉट्सऐप", "टेलीग्राम"}
_BLOCKED_HOSTS = ("whatsapp.com", "whatsapp.net", "wa.me", "telegram.org", "telegram.me", "t.me", "telegram.dog", "wa.link")
_PROJECT_NOUNS = {"project", "integration", "repo", "repository", "codebase"}


def requests_app_control(question: str) -> bool:
    """Asking Vesper to open or drive WhatsApp or Telegram (a project that's *about* them is fine)."""
    folded = question.casefold()
    words = [w for w in re.split(r"[^\w]+", folded) if w]
    if not any(w in _CONTROLS for w in words):
        return False
    if any(h + "/" in folded or folded.endswith(h) for h in _BLOCKED_HOSTS):
        return True
    for i in range(len(words)):
        candidate = ""
        for j in range(i, min(i + 3, len(words))):  # speech splits "Whats App", "Tele gram"
            candidate += words[j]
            if candidate in _APPS:
                rest = [w for w in words[j + 1:] if w not in ("business", "api", "setup")]
                if rest and rest[0] in _PROJECT_NOUNS:
                    break
                return True
    return False


def is_stop(text: str) -> bool:
    return re.sub(r"[^\w\s]", "", text.casefold()).strip() in STOP_WORDS


@dataclass
class Reply:
    text: str
    session_ids: list[str] = field(default_factory=list)
    action: str = "none"
    ok: bool = True
    cost: float = 0.0
    watching: list | None = None  # the watched projects, when the server sent them
    steps: list = field(default_factory=list)  # for action "computer": a simple action the fast path can do without the agent


class Brain:
    def __init__(self, server: AgentPlayer, sessions: dict):
        self.server = server
        self.sessions = sessions  # the watcher's live dict, by session id
        self.history: list[dict] = []

    def turn(self, question: str) -> Reply:
        question = question.strip()
        if is_stop(question):
            return Reply("", action="stop")
        if requests_app_control(question):
            return Reply(REFUSAL, ok=False)
        try:
            ans = self.server.ask(question, self.history)
        except ServerError as e:
            return Reply(e.explanation, ok=False)
        reply = Reply(str(ans.get("answer") or ""), list(ans.get("session_ids") or []), str(ans.get("action") or "none"),
                      cost=float(ans.get("cost") or 0), watching=ans.get("watching") if isinstance(ans.get("watching"), list) else None)
        if reply.action == "computer":  # the app hands it to the computer agent and records the outcome
            reply.session_ids = []
            reply.steps = [s for s in ans.get("steps") or [] if isinstance(s, dict) and s.get("tool") and s.get("arg")][:2]
            return reply
        self.history += [{"role": "user", "text": question}, {"role": "assistant", "text": reply.text}]
        self.history = self.history[-10:]
        note = self.act(reply.action, reply.session_ids[0] if reply.session_ids else None)
        if note:
            reply.text = f"{reply.text} {note}".strip()
        return reply

    def remember(self, question: str, outcome: str) -> None:
        """What the computer agent did, so a follow-up question ("kya hua?") has context."""
        self.history += [{"role": "user", "text": question}, {"role": "assistant", "text": outcome[:600]}]
        self.history = self.history[-10:]

    def act(self, action: str, sid: str | None) -> str | None:
        """Carries out open / focus / back. Returns a line to add when it couldn't."""
        try:
            if action == "open":
                self.open_page(f"#/s/{sid}" if sid else "")
            elif action == "focus":
                cwd = (self.sessions.get(sid) or {}).get("cwd") if sid else None
                if not cwd:
                    return "I don't know which project folder that is."
                self.server.focus(cwd)
            elif action == "back":
                self.server.back()
        except ServerError as e:
            return e.explanation
        return None

    def open_page(self, route: str = "") -> None:
        subprocess.Popen(["xdg-open", self.server.page(route)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
