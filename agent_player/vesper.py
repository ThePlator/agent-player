"""Ask Vesper: answers questions about your agents in plain English.

It answers from the session briefs Agent Player already keeps, so it never reads
transcripts or runs tools. A small model (Haiku) writes the answer with no tools
and nothing saved, at about 0.3¢ per question. Hinglish in, English out.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
from pathlib import Path

MODEL = os.environ.get("VESPER_MODEL", "haiku")
ACTIVE_MS = 72 * 3600_000

SCHEMA = {
    "type": "object",
    "properties": {
        "answer": {"type": "string", "description": "The reply, in English, 1-4 short sentences or a few '- ' bullets. Plain words."},
        "session_ids": {"type": "array", "items": {"type": "string"}, "description": "ids of the sessions the answer is about (max 4), most relevant first"},
        "action": {"type": "string", "enum": ["none", "open", "focus", "back"], "description": "open = show that session's details; focus = take the user there (bring its editor window to the front); back = return the user to the app they were in before"},
    },
    "required": ["answer", "session_ids", "action"],
}

PROMPT = """You are Vesper, the user's personal chief of staff. They run many Claude Code agents at once, and you brief them the way a great chief of staff briefs a CEO: warm, direct, calm, and always with the point first.
The user may write in Hindi, Hinglish or English. Always answer in English. Address them as "you".

How to brief:
- Lead with the headline in one sentence: the state of things and whether anything needs them.
- Then tell the story briefly: what the agent set out to do, what happened, where it stands. Name the problem plainly, with its cause, not jargon.
- End with the decision or action you need from them, if any, as one clear ask. Offer the obvious recommendation when there is one.
- Short: 2-5 sentences, or a few "- " bullets for several agents. No filler, no hedging, no "as an AI".
- Answer only from the SESSIONS below (live state of their agents). If something isn't there, say you don't see it.

Actions:
- "open X" / "show X" / "X dikhao": action=open with X's id first.
- "take me there" / "le chalo" / "open it in Devin" / "khol do": action=focus with that session's id first (use the conversation to know which one "there" is). Say in one line what they'll see when they get there.
- "take me back" / "back to where I was" / "wapas le chalo": action=back. Reply with one short line.
Never offer to read or control WhatsApp or Telegram; those are off-limits."""

COMPUTER = """
- Anything to do on this computer or the web outside the agent sessions — open or use an app, a window, a setting, a file or a website, take a screenshot, type or draw something, look something up, or advice that needs a look at the screen ("chrome khol", "volume kam kar", "screenshot le", "settings me dark mode on kar", "excalidraw me diagram bana"): action=computer, session_ids empty, answer one short line like "On it." Vesper's computer agent does it.
  Questions about or to the sessions in SESSIONS are never computer.
  When it's ONE simple action, also fill steps so Vesper does it instantly without the agent: {"tool": "show_app", "arg": app name} to open or switch to an app; {"tool": "open_link", "arg": full https URL} to show a website or a search ("youtube pe lofi chala" -> https://www.youtube.com/results?search_query=lofi); {"tool": "press_keys", "arg": "volumeup" | "volumedown" | "mute" | "playpause" | "next" | "previous"}. Anything with several steps, typing, reading the screen or judgement: steps empty."""


def _line(sm: dict, now: float) -> str:
    b = sm.get("brief") or {}
    mins = int((now - (sm.get("updatedAt") or now)) / 60000)
    age = f"{mins}m ago" if mins < 90 else f"{mins // 60}h ago"
    deps = [d for d in b.get("dependencies") or [] if d.get("state") != "met"]
    parts = [
        f"- id={sm['id']} project={sm.get('projectName')} live={sm.get('status')} updated={age}",
        f"  task: {b.get('task') or sm.get('title')}",
        f"  status: {b.get('status')} — {b.get('headline') or ''}",
    ]
    if b.get("goal"):
        parts.append(f"  goal: {b['goal']}")
    if b.get("after_goal"):
        parts.append(f"  after goal: {b['after_goal']}")
    if b.get("needs_you"):
        parts.append(f"  NEEDS USER: {(b['needs_you'] or {}).get('ask')}")
    if sm.get("attention"):
        parts.append(f"  PERMISSION PROMPT: {sm['attention'].get('text')}")
    if deps:
        parts.append("  waiting on: " + "; ".join(f"{d.get('what')} ({d.get('on')})" for d in deps[:4]))
    if sm.get("ctx"):
        parts.append(f"  context: {round(100 * sm['ctx'] / (sm.get('ctxWindow') or 1))}% of window")
    return "\n".join(parts)


WATCH = """
The user chose which projects you watch. Bring up, count or summarize ONLY sessions under "SESSIONS YOU WATCH". Never mention, count or hint at the other sessions on your own: they are the user's own work, not yours to report. Answer about one of them only when the user names it or its project, and then only about that one.
If you watch nothing and they ask a general status question ("kya pending hai", "what's going on"), say: "You're not watching any projects yet. Say 'watch' and a project name."
- "watch X" / "X pe nazar rakh" / "X ko follow kar" / "keep an eye on X": action=watch, project=X's name as said (or the project of the session they mean). Answer one short line.
- "stop watching X" / "X mat dekh" / "X ko chhod de" / "unwatch X": action=unwatch, project=X. Answer one short line.
- "what are you watching" / "kya watch kar rahe ho": list WATCHED PROJECTS in one line, action=none."""


def _schema(computer: bool, watch: bool = False) -> dict:
    if not computer and not watch:
        return SCHEMA
    schema = json.loads(json.dumps(SCHEMA))
    if computer:
        schema["properties"]["action"]["enum"].append("computer")
        schema["properties"]["action"]["description"] += "; computer = hand it to Vesper's computer agent (an app, window, setting, file or website on this computer)"
        schema["properties"]["steps"] = {"type": "array", "maxItems": 2, "description": "For action=computer: the steps when it's one simple action, else empty.",
                                         "items": {"type": "object", "properties": {"tool": {"type": "string", "enum": ["show_app", "open_link", "press_keys"]},
                                                                                    "arg": {"type": "string"}}, "required": ["tool", "arg"]}}
    if watch:
        schema["properties"]["action"]["enum"] += ["watch", "unwatch"]
        schema["properties"]["action"]["description"] += "; watch / unwatch = add or remove a project from the ones Vesper watches"
        schema["properties"]["project"] = {"type": "string", "description": "For watch/unwatch: the project name the user said. Empty otherwise."}
    return schema


def _apply_watch(ans: dict, watch, summaries: list[dict]) -> None:
    """Carries out watch / unwatch on the server, so every Vesper sees the same list, and words the reply."""
    from .watch import resolve
    on = ans.get("action") == "watch"
    watched = watch.projects()
    said = str(ans.get("project") or "").strip()
    target = resolve(said, summaries, watched) if said else None
    if not target and ans.get("session_ids"):
        s = next((s for s in summaries if s.get("id") == ans["session_ids"][0]), None)
        if s and s.get("cwd"):
            target = {"cwd": s["cwd"], "name": s.get("projectName") or Path(s["cwd"]).name}
    if not target:
        ans["answer"] = f"I couldn't find a project called {said or 'that'}. Right-click the orb and open Watching to pick one."
        ans["action"] = "none"
        return
    if not on and not any(p["cwd"] == target["cwd"] for p in watched):
        ans["answer"] = f"I'm not watching {target['name']}."
    else:
        watch.set(target["cwd"], target["name"], on)
        ans["answer"] = (f"Watching {target['name']}. I'll tell you when its agents need you, finish or get stuck." if on
                         else f"Stopped watching {target['name']}. I won't bring it up unless you ask.")
    ans["session_ids"] = []


async def ask(question: str, history: list[dict], summaries: list[dict], computer: bool = False, watch=None) -> dict:
    """`computer`: the asker (Vesper for Linux) has a computer agent, so `action` may be "computer".
    `watch`: a WatchList; Vesper then reports only on watched projects and can change the list by voice."""
    claude = shutil.which("claude")
    if not claude:
        raise RuntimeError("claude CLI not found")
    now = time.time() * 1000
    live = [s for s in summaries if not s.get("headless") and not s.get("owner") and now - (s.get("updatedAt") or 0) < ACTIVE_MS]
    live.sort(key=lambda s: -(s.get("updatedAt") or 0))
    convo = "\n".join(f"{m.get('role', 'user').upper()}: {str(m.get('text', ''))[:600]}" for m in history[-6:])
    if watch is None:
        sessions = "SESSIONS (newest first):\n" + ("\n".join(_line(s, now) for s in live[:30]) or "(no active sessions)")
    else:
        projects = watch.projects()
        mine = [s for s in live if watch.watches(s, projects)]
        other = [s for s in live if not watch.watches(s, projects)]
        sessions = ("WATCHED PROJECTS: " + (", ".join(p["name"] for p in projects) or "(none)") + "\n\n"
                    "SESSIONS YOU WATCH (newest first):\n" + ("\n".join(_line(s, now) for s in mine[:30]) or "(none)") + "\n\n"
                    "OTHER SESSIONS (not watched: only if the user names one or its project):\n"
                    + ("\n".join(_line(s, now) for s in other[:30]) or "(none)"))
    text = (f"{PROMPT}{COMPUTER if computer else ''}{WATCH if watch is not None else ''}\n\n{sessions}\n\n"
            + (f"CONVERSATION SO FAR:\n{convo}\n\n" if convo else "") + f"USER NOW: {question}")
    env = {**os.environ, "AGENT_PLAYER_CHILD": "1"}
    proc = await asyncio.create_subprocess_exec(
        claude, "-p", "Answer the user's message on stdin.", "--model", MODEL, "--output-format", "json",
        "--tools", "", "--no-session-persistence", "--json-schema", json.dumps(_schema(computer, watch is not None)),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env, cwd=str(Path.home()))
    try:
        out, _ = await asyncio.wait_for(proc.communicate(text.encode()), timeout=90)
    except asyncio.TimeoutError:
        proc.kill()
        raise RuntimeError("Vesper took too long to answer")
    res = json.loads(out.decode() or "{}")
    if res.get("is_error") and "authenticate" in str(res.get("result")):
        raise RuntimeError("Claude Code is signed out. Run `claude auth login` in a terminal, then ask again.")
    ans = res.get("structured_output")
    if not isinstance(ans, dict) or not ans.get("answer"):
        raise RuntimeError("Vesper could not answer right now")
    known = {s["id"] for s in live}
    ans["session_ids"] = [i for i in ans.get("session_ids") or [] if i in known][:4]
    ans["cost"] = float(res.get("total_cost_usd") or 0)
    if watch is not None:
        if ans.get("action") in ("watch", "unwatch"):
            _apply_watch(ans, watch, summaries)
        ans["watching"] = watch.projects()
    return ans
