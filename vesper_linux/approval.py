"""Ask the user before anything that can't be undone, and wait for their answer.

The hands server and the guard hook call `request()`. It reaches the running Vesper over its control
socket; Vesper shows a card, says what is about to happen, and listens. Only a clear yes (spoken, or
the Approve button) lets the action through. No, silence, a timeout, or no Vesper running: refused.
One approval covers one action. Standard library only, like `safety`.
"""

from __future__ import annotations

import json
import re
import socket

from .control import socket_path

WAIT_SECONDS = 120


def request(summary: str, detail: str = "", timeout: float = WAIT_SECONDS) -> tuple[bool, str]:
    """(approved, why). `summary` is one plain sentence of what will happen, e.g. "Send the email to Nisha"."""
    message = json.dumps({"summary": summary[:300], "detail": detail[:600]}, ensure_ascii=False)
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(3)
            s.connect(str(socket_path()))
            s.sendall(("approve " + message).encode() + b"\n")
            s.settimeout(timeout + 5)
            answer = b""
            while not answer.endswith(b"\n"):
                chunk = s.recv(1024)
                if not chunk:
                    break
                answer += chunk
    except TimeoutError:
        return False, "The user didn't answer in time, so nothing was done."
    except OSError:
        return False, "Vesper isn't running, so there was no one to ask. Nothing was done."
    verdict, _, why = answer.decode("utf-8", "replace").strip().partition(" ")
    if verdict == "yes":
        return True, "The user approved."
    return False, why or "The user said no, so nothing was done."


_NO = re.compile(r"\b(no|nope|nah|nahi|nahin|nai|mat|don'?t|do not|not|never|cancel|stop|wait|ruk|ruko|rehne do|"
                 r"band karo|chhodo|छोड़ो)\b|नहीं|नही|मत|रुको|रुक|रहने दो", re.I)
_YES = re.compile(r"\b(yes|yeah|yep|yup|haan|haa|han|ha|ok|okay|sure|go ahead|do it|send it|approve|approved|confirm|"
                  r"bhej do|bhejo|kar do|karo|theek hai|thik hai|chalo|bilkul|done)\b|हाँ|हां|ठीक है|भेज दो|कर दो|बिल्कुल", re.I)


def spoken_answer(text: str) -> bool | None:
    """True for a clear yes, False for any no, None when it isn't clear. A no anywhere wins."""
    if _NO.search(text or ""):
        return False
    if _YES.search(text or ""):
        return True
    return None
