"""What Vesper never touches, and what it never does without asking.

WhatsApp and Telegram are blocked outright: Vesper never opens, reads, searches, controls or looks
at them, their web versions, files or data (as `mac/Vesper/Sources/Vesper/Core/Safety.swift`).
Everything that can't be undone (sending, buying, deleting, installing…) waits for the user's yes:
`consequential_*` decide that, and `approval.request` asks. Standard library only: the hands server
and the guard hook import this from the system Python.
"""

from __future__ import annotations

import re
import unicodedata
from urllib.parse import urlsplit

REFUSAL = "WhatsApp aur Telegram main nahi kholta, wo aapko khud karna hoga."

# Collapsed to letters and digits before matching, so "Whats App" and "tele-gram" count too.
# Third-party clients are listed by name: ZapZap, Whatsie, WhatSie, Kotatogram, 64Gram, AyuGram…
NAMES = ("whatsapp", "watsapp", "whatsap", "whatsupapp", "telegram", "telegrm", "keepcoder", "zapzap", "whatsie",
         "kotatogram", "64gram", "ayugram", "materialgram", "nekogram", "unigram",
         "व्हाट्सएप", "व्हाट्सऐप", "वॉट्सऐप", "वॉट्सएप", "टेलीग्राम")
HOSTS = ("whatsapp.com", "whatsapp.net", "wa.me", "wa.link", "telegram.org", "telegram.me", "t.me", "telegram.dog")
_LINKS = re.compile(r"(^|[^a-z0-9])(wa\.me|wa\.link|t\.me|telegram\.me|telegram\.dog|tg://|whatsapp://)")


def _collapse(text: str) -> str:
    # Letters, digits and combining marks: Hindi vowel signs and viramas are marks, not letters.
    return "".join(c for c in text.lower() if unicodedata.category(c)[0] in "LNM")


def mentions_blocked_app(text: str) -> bool:
    """Any mention of WhatsApp or Telegram: names, split spellings, their hosts and link schemes."""
    if not text:
        return False
    collapsed = _collapse(text)
    if any(n in collapsed for n in NAMES):
        return True
    return bool(_LINKS.search(text.lower().replace("\\/", "/")))


def blocked_host(host: str) -> bool:
    """WhatsApp's and Telegram's own sites, web.whatsapp.com and web.telegram.org included."""
    host = host.lower().strip(".")
    return any(host == h or host.endswith("." + h) for h in HOSTS)


def allows_url(url: str) -> bool:
    """Links Vesper may open: web pages, files and mail drafts, never WhatsApp or Telegram."""
    if mentions_blocked_app(url):
        return False
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return False
    scheme = parts.scheme.lower()
    if scheme in ("http", "https"):
        host = (parts.hostname or "").strip(".")
        return bool(host) and "%" not in host and not parts.username and not parts.password and not blocked_host(host)
    return scheme in ("file", "mailto")


# ---- consequential: these wait for the user's yes ----

# Buttons and menu items whose press sends, buys, deletes, installs or signs in/out. Matched as
# whole words against the control's name, so "Sender" and "Paypal settings" don't count, "Pay now" does.
_PRESS_WORDS = re.compile(r"\b(" + "|".join((
    r"send", r"send now", r"post", r"publish", r"submit", r"share", r"tweet",
    r"comment", r"buy", r"buy now", r"pay", r"pay now", r"purchase", r"place (your )?order", r"order now",
    r"checkout", r"check out", r"subscribe", r"upgrade", r"donate", r"transfer", r"withdraw",
    r"delete", r"delete forever", r"remove", r"erase", r"wipe", r"empty trash", r"empty bin", r"discard",
    r"permanently", r"uninstall", r"install", r"sign out", r"log out", r"logout", r"sign in", r"log in", r"login",
    r"reset", r"factory reset", r"overwrite", r"replace", r"revoke", r"deactivate", r"close account",
    r"unsubscribe", r"accept", r"agree", r"allow", r"authorize", r"grant", r"confirm", r"approve",
    r"merge", r"deploy", r"restart", r"shut down", r"power off", r"reboot",
)) + r")\b", re.I)


def consequential_press(label: str) -> bool:
    """Pressing a control with this name can't be taken back (send, buy, delete, sign out…)."""
    return bool(_PRESS_WORDS.search(label or ""))


# Shell commands that never run on a spoken word, even with a yes (as Guard.swift).
_DANGEROUS = [re.compile(p) for p in (
    r"(^|[;&|`(\s])sudo\s", r"(^|[;&|`(\s])(pkexec|doas|su)\s",
    r"\brm\s+(-[a-z]*r[a-z]*f|-[a-z]*f[a-z]*r)[a-z]*\s+(/|~|\$home|\*|\.)(\s|/?$|/\*)",
    r"\bmkfs\b", r"\bdd\s+if=", r"\b(shutdown|reboot|halt|poweroff)\b", r"\bsystemctl\s+(poweroff|reboot|halt)",
    r"\bwipefs\b", r"\b(fdisk|parted|sgdisk)\b", r"\bcryptsetup\b", r"\bchmod\s+-r\s+777", r"\bchmod\s+777\s+/",
    r"\|\s*(sh|bash|zsh|python3?)\b", r"\bpasswd\b", r"\bufw\s+disable", r"\bsetenforce\s+0",
    r"\bsecret-tool\s+(lookup|search|clear)", r"\.ssh/id_", r"\bgsettings\s+set\s+org\.gnome\.desktop\.(privacy|lockdown|screensaver)",
)]

# Shell commands that wait for a yes: deleting, overwriting history, installing, sending, deploying.
_RISKY = [re.compile(p) for p in (
    r"\brm\b", r"\brmdir\b", r"\bunlink\b", r"\bshred\b", r"\btrash-empty\b", r"\bgio\s+trash\s+--empty",
    r"\bfind\b.*\s-delete\b", r"\bgit\s+push\b", r"\bgit\s+reset\s+--hard", r"\bgit\s+clean\s+-[a-z]*f",
    r"\bgit\s+branch\s+-d", r"\bgit\s+(checkout|restore)\s+(--\s+)?\.", r"\bgit\s+filter-(branch|repo)",
    r"\bgit\s+stash\s+(drop|clear)", r"\b(apt|apt-get|dnf|yum|pacman|zypper|snap|flatpak)\s+(install|remove|purge|erase|uninstall)",
    r"\b(pip3?|pipx|uv\s+pip)\s+(install|uninstall)", r"\bnpm\s+(i|install|uninstall|publish)\s+-g", r"\bnpm\s+publish",
    r"\bcargo\s+(install|publish)", r"\bcurl\b.*\s-(x|-request)\s*(post|put|patch|delete)\b", r"\bcurl\b.*\s(-d|--data\S*|-f|--form)\s",
    r"\bwget\b.*--post", r"\b(mail|mailx|sendmail|mutt)\b", r"\bgh\s+(pr|issue)\s+(create|merge|close|comment)",
    r"\bgh\s+(release|repo)\s+(create|delete)", r"\bgh\s+api\b.*-(x|-method)\s*(post|put|patch|delete)",
    r"\bdrop\s+(table|database)", r"\btruncate\b", r"\bdelete\s+from\b", r"\bkubectl\s+(delete|apply)",
    r"\bterraform\s+(apply|destroy)", r"\bdeploy\b", r"--prod\b", r"\bvercel\b", r"\bcrontab\s+-r",
    r"\bkill(all)?\s+-9", r"\bpkill\b", r"\bsystemctl\s+(stop|disable|mask|restart)", r"(^|[^>0-9&])>\s*(?!/dev/null)~?/",
    r"\bmv\b.*\s-f\b", r"\bchmod\b", r"\bchown\b",
)]


def dangerous_command(command: str) -> bool:
    """Irreversible system-level commands Vesper never runs, even when asked."""
    lower = command.lower()
    return any(p.search(lower) for p in _DANGEROUS)


def consequential_command(command: str) -> bool:
    """A shell command that deletes, rewrites, installs, sends or deploys: it waits for a yes."""
    lower = command.lower()
    return any(p.search(lower) for p in _RISKY)
