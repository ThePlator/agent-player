"""Noticing that the user took over while Vesper works: their own keyboard or mouse input, not Vesper's.

GNOME's idle monitor says how long ago the last input was, from anyone. The hands mark every event they
send (activity.py). Input that arrives clearly after Vesper's last event is the user's; two such readings
in a row (half a second apart) count as taking over, so one stray nudge of the mouse doesn't stop the work.
"""

from __future__ import annotations

import re

RECENT_MS = 700  # the last input was this recent
AFTER_VESPER = 0.8  # and this long after Vesper's own last event
STREAK = 2  # in this many readings in a row
GRACE = 1.5  # seconds after work starts, when the talk key press itself is still fresh

CONTINUE = re.compile(r"^(continue|carry on|go on|keep going|resume|go ahead|aage badho|aage badh|aage chalo|jaari rakho|jari rakho|"
                      r"chalu rakho|karte raho|karo|kar do|phir se karo|haan karo|आगे बढ़ो|जारी रखो|करते रहो)[.!। ]*$", re.I)


def user_input(idle_ms: float, now: float, last_vesper: float) -> bool:
    """Did the user (not Vesper) just type or move the mouse?"""
    if idle_ms > RECENT_MS:
        return False
    return now - idle_ms / 1000 > last_vesper + AFTER_VESPER
