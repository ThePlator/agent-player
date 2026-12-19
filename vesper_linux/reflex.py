"""Vesper's fast path: short, common commands done in about a second, with no model involved.

"switch to Chrome", "terminal dikhao", "calculator khol", "volume kam kar", "mute", "screenshot le".
Deliberately strict: only one short action is matched, and anything longer, with "aur" or "and" in it, or
about something inside an app ("chrome me youtube khol") goes to the computer agent as before. The
steps run through the hands, so every safety check (WhatsApp and Telegram, approvals) still applies.
"""

from __future__ import annotations

import re

Step = tuple[str, dict]

_MULTI = re.compile(r"\b(aur|and|then|phir|fir|uske baad|after that|also|bhi)\b|\bऔर\b|\bफिर\b|,|;")
_INSIDE = re.compile(r"\b(me|mein|mai|main|par|pe|in|on|into|search|type|likh|likho)\b\s+\S|में\s+\S")
_VERB_END = (r"(dikhao|dikha do|dikha|dikhaao|kholo|khol do|khol de|khol|open karo|open kar|open kar do|chalao|chala do|chala|start karo|start kar|"
             r"pe jao|par jao|pe chalo|pe le chalo|par le chalo|lao|le aao|samne lao|aage lao|"
             r"खोलो|खोल दो|खोल|दिखाओ|दिखा दो|दिखा|चलाओ|पे जाओ|पर जाओ|सामने लाओ)")
_SHOW_END = re.compile(r"^(?P<t>.+?)(?:\s+(?:wala|wali|vala|window|app|ko|को|वाला))*\s+" + _VERB_END + r"(?:\s+(?:na|please|do|de|bhai|yaar))?$")
_SHOW_START = re.compile(r"^(?:please\s+)?(?:switch to|switch over to|go to|go back to|back to|show me|show|bring up|bring|open|launch|start|focus)\s+"
                         r"(?:the\s+|my\s+)?(?P<t>.+?)(?:\s+(?:app|window|please))?$")
_NOT_APPS = {"it", "that", "this", "isko", "usko", "wo", "woh", "ye", "yeh", "screen", "everything", "sab", "kuch", "me", "mujhe",
             "the screen", "pending", "waiting", "status", "result", "details", "session", "agents", "agent", "my agents",
             "what's waiting", "dashboard", "agent player"}
_QUESTION = {"what", "what's", "whats", "which", "where", "kya", "kaun", "kaunsa", "kahan", "kaise", "how", "why", "kyun"}
_VOLUME_UP = re.compile(r"^(?:volume|awaaz|aawaz|awaz|sound|आवाज़|आवाज)\s+(?:up|badha|badhao|badha do|tez|tez karo|tez kar|zyada|zyada karo|increase|बढ़ाओ|तेज़)"
                        r"(?:\s+(?:karo|kar|kar do|do|please))?$|^(?:turn (?:the )?volume up|louder)$")
_VOLUME_DOWN = re.compile(r"^(?:volume|awaaz|aawaz|awaz|sound|आवाज़|आवाज)\s+(?:down|kam|kam karo|kam kar|kam kar do|dheere|dheemi|decrease|low|कम|कम करो)"
                          r"(?:\s+(?:karo|kar|kar do|do|please))?$|^(?:turn (?:the )?volume down|quieter)$")
_MUTE = re.compile(r"^(?:mute|unmute|mute karo|mute kar|mute kar do|sound off|sound on|awaaz band karo|आवाज़ बंद करो)(?:\s+please)?$")
_SCREENSHOT = re.compile(r"^(?:take (?:a )?screenshot|screenshot|screen ?shot|स्क्रीनशॉट)(?:\s+(?:le|lo|le lo|lelo|lijiye|kar|karo|kar lo|le le|please|लो|ले लो|लो))*$")


def _clean(text: str) -> str:
    text = re.sub(r"[!?।\"“”]+", " ", text.casefold())
    text = re.sub(r"\.+(?=\s|$)", " ", text)  # sentence dots, not the one in youtube.com
    return re.sub(r"\s+", " ", text).strip()


def match(text: str) -> list[Step] | None:
    """The steps for a short, common command, or None to let the agent handle it."""
    t = _clean(text)
    if not t or len(t.split()) > 7 or _MULTI.search(t):
        return None
    if _VOLUME_UP.match(t):
        return [("press_keys", {"keys": "volumeup"}), ("press_keys", {"keys": "volumeup"})]
    if _VOLUME_DOWN.match(t):
        return [("press_keys", {"keys": "volumedown"}), ("press_keys", {"keys": "volumedown"})]
    if _MUTE.match(t):
        return [("press_keys", {"keys": "mute"})]
    if _SCREENSHOT.match(t):
        return [("screenshot", {"save": True})]
    m = _SHOW_START.match(t) or _SHOW_END.match(t)
    if m:
        target = m.group("t").strip()
        if (target in _NOT_APPS or _QUESTION & set(target.split()) or len(target.split()) > 3 or _INSIDE.search(target) or "://" in target or "." in target
                or not re.search(r"\w", target)):
            return None
        return [("show_app", {"target": target})]
    return None


def summary(steps: list[Step]) -> str:
    """What the card shows while the fast path works."""
    tool, args = steps[0]
    return {"show_app": f"Showing {args.get('target', '')}", "press_keys": "Adjusting the volume" if "volume" in args.get("keys", "") else "Muting",
            "screenshot": "Taking a screenshot"}.get(tool, "Working")


MEDIA_KEYS = {"volumeup", "volumedown", "mute", "playpause", "next", "previous"}


def from_router(steps: list[dict], browser: str = "") -> list[Step] | None:
    """The router's steps for a simple action, checked: only these three tools, only media keys, only web links."""
    out: list[Step] = []
    for s in steps:
        tool, arg = str(s.get("tool") or ""), str(s.get("arg") or "").strip()
        if tool == "show_app" and arg:
            out.append(("show_app", {"target": arg}))
        elif tool == "press_keys" and arg.lower() in MEDIA_KEYS:
            out.append(("press_keys", {"keys": arg.lower()}))
        elif tool == "open_link" and re.match(r"^https?://", arg):
            out.append(("open_link", {"url": arg}))
            if browser:
                out.append(("show_app", {"target": browser}))  # links open behind the current window on Wayland
        else:
            return None
    return out or None
