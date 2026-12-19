# Agent Player

One control room for every Claude Code session on this machine. You can see what each agent is doing, whether it's on track, what it costs, and what went wrong. You can also give it goals that take hours, and they get finished.

```
./run.sh            # → http://127.0.0.1:7777
```

## Vesper (home, `/`)

Vesper is the front door. On a desktop it's dark, in the style of an agent console; on a phone it's a light pastel app (installable, via Tailscale). The old views (floor, team, steps, repo map) live at **`/classic`**.
- **Home:** a greeting with the Vesper mascot, plus *Today's progress*: a gauge of asks done across active sessions, and Working / Needs you / Review tiles. Below that, a one-line **Needs you** queue and *In flight*.
- **Agents:** one hero agent with a particle "brain" whose density is how full its context is, its big numbers (context, asks done, last active) and what it's doing now. Beside it, the agent's **Activity** timeline, a **Context** split and **Depends on**. Below: cards for every other agent, then a table.
- **Details sheet** (click anything):
  - the path (Now → End goal → After that)
  - the ask, with one-click options and a reply box
  - a collapsible **⛓ dependencies** list
  - the context X-ray and what you asked
  - Open in Devin
- **Ask Vesper** (⌘K anywhere opens a floating panel; also its own page): Vesper briefs you like a chief of staff, as headline → story → the ask, in English, whether you ask in Hindi, Hinglish or English.
  - "Take me there" brings that session's Devin window to the front and remembers where you were. "Take me back" returns you; it never reopens WhatsApp or Telegram.
  - `POST /api/vesper/ask` answers from the session briefs only, with Haiku and no tools, at about 0.3–0.7¢ a question.
- **Briefs (schema v2)** add `task`, `after_goal`, `after_agreed`, `dependencies` and ask counts.
- **Context X-ray:** the total is exact (input + cache read + cache write on the last reply). The split is estimated from the transcript since the last compaction (`GET /api/sessions/{id}/context`).

Coming next: the native **Vesper Mac app** (Swift), modelled on OpenAI's Skydive interaction:
- a floating glass control over every app, and the wake word "Vesper" (on-device) plus a hotkey
- Deepgram speech in Hinglish, spoken English briefings
- small side cards when something changes, and "take me there / take me back" by voice
- WhatsApp and Telegram stay permanently off-limits

## Vesper on Linux

`vesper_linux/` is the Linux version of the Vesper voice companion, written in Python and Qt. It asks the same server for answers, so start Agent Player first.

```
sudo apt install libportaudio2 libxcb-cursor0 espeak-ng xdotool libnotify-bin
./run.sh            # in one terminal
./vesper.sh         # in another: an orb appears in the bottom-right corner
./vesper.sh setup   # everything Vesper needs, step by step: asks before each change, prints what needs sudo or you
./vesper.sh check   # what works on this laptop: server, keys, microphone, speech, desktop
./vesper.sh shortcut  # GNOME: Ctrl+Alt+Space talks to Vesper (other desktops: it prints the steps)
./vesper.sh install --autostart  # app menu entry, and start at login
```

- **Watching:** Vesper reports only on projects you ask it to watch; your other Claude Code sessions stay quiet. Say "watch agent-player" (or "agent-player pe nazar rakh"), "stop watching JobRadar", or "kya watch kar rahe ho?", or use right-click → *Watching*. It starts empty: no cards, no badge, no announcements until you add a project. A watched project covers every session in that folder, including new ones. You can still ask about any other project by name. The list is kept in `data/vesper-watch.json`; the Agent Player dashboard still shows everything.
- **Conversation:** after each reply Vesper listens for your next sentence, so a long conversation needs one click. Stay quiet for 6 s, or say "bas" or "thank you", and it stops listening. Turn it off with right-click → *Keep listening after replies*.
- **Talk:** click the orb or press the shortcut, then ask ("kya pending hai", "take me there", "wapas le chalo"). It stops listening when you pause; press again to finish early or to cut off a reply.
- **Type:** if no speech engine is set up, clicking the orb opens a text box. Right-click → *Type a question…* always works.
- **Cards** appear above the orb when an agent needs you, finishes or gets stuck. Request cards have one-click options, sent after a 4-second countdown you can cancel. There's also **Open** (the dashboard) and **Take me there** (your editor).
- **Speech in:**
  - `DEEPGRAM_API_KEY` in `.env` uses Deepgram Nova-3, tuned for Hinglish.
  - Otherwise `ELEVENLABS_API_KEY` uses ElevenLabs Scribe: your words show live while you talk, a pause of 1.5 s ends the sentence, and the recording is transcribed once more for accuracy. No download.
  - Without either key: `.venv/bin/pip install faster-whisper` runs Whisper offline on the laptop. It downloads a model on first use.
- **Speech out:** ElevenLabs with `ELEVENLABS_API_KEY` (choose the voice from the menu), else Deepgram Aura, else `espeak-ng`.
- **Wayland:** Vesper runs through XWayland so the orb can stay on top and be placed. Apps can't grab global keys on Wayland, so the shortcut is a system shortcut that runs `./vesper.sh talk`.
- **Do things on the computer (in progress, milestone *Vesper Jarvis for Linux*, #26):** ask for something on the computer ("calculator khol", "settings me dark mode on kar", "volume kam kar") and Vesper hands it to its computer agent: a Claude Code process (Sonnet, low effort; `VESPER_AGENT_MODEL` and `VESPER_AGENT_EFFORT` in `.env`). The card shows each step; "ruk" or `./vesper.sh stop` stops it, and speaking again steers it. It can type, press shortcuts, click and scroll anywhere, and take screenshots ("screenshot le" keeps one in Pictures/Screenshots). It switches windows ("switch to Chrome", "terminal dikhao") through the small **Vesper Windows** GNOME extension, which `./vesper.sh install` adds; GNOME on Wayland starts a new extension only after you log out and back in once. The extension can list windows and bring one to the front, nothing else. With it, screenshots black out WhatsApp and Telegram windows instead of being refused, and *Take me back* works on Wayland.
  - **Permissions:** the first screenshot and the first typing or click each show a GNOME dialog; allow them once. The remote-control permission is remembered in `~/.config/vesper/remote-desktop-token`. While Vesper types or clicks, GNOME's remote-control indicator shows in the top bar; it goes away after two idle minutes. Screenshots are refused while a WhatsApp or Telegram window is open and not minimized, and nothing is typed or clicked into them.
  - **Your Chrome:** Vesper works in the Chrome you already use, with your logins: it lists and switches tabs, reads pages as text (cheaper and more exact than screenshots), opens addresses in the current tab, closes tabs, and presses links and buttons. It needs Chrome started with `--force-renderer-accessibility`, which Vesper's Chrome launcher adds; if another app (such as the WhatsApp Web app) starts Chrome first, quit Chrome and open it from the dock. WhatsApp and Telegram tabs are never listed or read.
  - **Staying in control:** while Vesper works, the orb turns and the card has a **Stop** button; Ctrl+Alt+Esc (from `./vesper.sh shortcut`) or "ruk" stops it too. Touch the mouse or keyboard and it stops by itself ("You took over"); say "continue" to let it carry on. Reaching for **Approve** on an approval card doesn't count. If WhatsApp or Telegram comes to the front mid-task, it stops. The orb shows Listening, Working, or an amber pulse when an approval waits for you.
  - **Fast path:** short commands skip the model and happen in about a second: "switch to Chrome", "terminal dikhao", "calculator khol", "volume kam kar", "mute", "screenshot le". Simple ones the local matcher doesn't know ("youtube pe lofi chala", "agla gaana") are planned by the routing call and done without the agent. Anything longer goes to the agent, which is started in the background when Vesper starts.
  - **Hands:** `python3 -m vesper_linux hands` is the tool server the agent uses. It reads any app's window through AT-SPI and presses, fills and focuses its controls, and opens apps and links. Run it with the system Python (`/usr/bin/python3`), which has PyGObject. Chrome and Electron apps only show their contents when the desktop's accessibility switch is on (`gsettings set org.gnome.desktop.interface toolkit-accessibility true`, then restart them).
  - **Asks before anything irreversible:** pressing Send, Buy, Delete, Install, Sign out and the like, and shell commands that delete, install, send or deploy, wait for your yes. An amber **APPROVE?** card says what will happen; say "haan" or click **Approve**. "Nahi", silence for two minutes, closing the card, or Vesper not running all mean no. One yes covers one action.
  - **WhatsApp and Telegram are blocked:** never opened, read, listed or pressed, including their web versions and third-party clients. `python3 -m vesper_linux guard` is the safety hook that enforces both rules for the agent.
- **Not in the Linux version yet** (tracked in issue #9): the "Vesper" wake word, hands-free sessions, talking over a reply without a key press (echo cancellation), and the animated chips.

## Goals first

**Goals** (home, `#/`): every active session as one card, in plain words, in four columns: **Needs you · Working · Done, review it · Stuck or stopped**.
- Each card shows the goal (what the conversation is for), where it stands in one line, cost, and team size.
- **Needs you** cards say exactly what to do ("Add one DNS record at Namecheap…", "Pick route A, B or C"), with one-click options and a reply box. Permission prompts say what is waiting ("Bash: npm test") and that you approve it in your editor.
- **Done** cards say what to check before trusting the result, and have a ✓ Reviewed button.
- Missions appear here too: plans to approve, blockers, progress.

**Goal tab** (every session opens on it): the goal, status, what it needs from you, every ask you made and what happened, what went wrong and why, and each agent's task and result. **Refresh brief** rewrites it on demand.

**Briefs** are written by a small model (Haiku, no tools, nothing saved to your sessions), about 0.3–1¢ each. They refresh when a session finishes a turn, waits for you, hits a permission prompt or gets a new ask. Only sessions active in the last 48h get briefs.

**Alerts:** a macOS notification and an in-app toast when an agent needs you, finishes or fails; the 🔔 shows how many need you. They're exact because of **Claude Code hooks** (Alerts → Settings to install or remove). The hooks add five events to `~/.claude/settings.json` (PermissionRequest, Notification, Stop, UserPromptSubmit, SessionEnd). Each is a 1-second `curl` to this app that always exits 0, and runs started by Agent Player skip it.

## Three levels

**Floor** (`#/floor`): all projects and sessions. Each block's colour is its state; its height is tokens spent. The right side shows:
- **Needs you**, ranked: blocked missions, then plans to approve, then sessions whose cache is running out.
- **Missions**: progress bar, ETA, and what the agent is saying right now.

**Mission** (`Mission` in the dock): a goal broken into milestones.
- **Map:** milestones are platforms on a path to a 🏁. The bot walks the path. Each failed attempt adds a red pebble beside its milestone. When blocked, the bot waits with a **?**.
- **Harness:** every milestone runs in a **fresh session**, starting from the mission plus the handoff notes written by earlier milestones.
  - It's verified by its shell done-check (`exit 0`).
  - On failure, it's retried with the error, up to 2 more times; after that it's blocked and lands in your inbox. Add a hint and resume.
  - Budgets ($ per milestone, $ per mission) and time limits are enforced while it runs.
- **Why this lasts 4–5 hours:** no single context window ever has to hold the whole job. The handoff note *is* the compaction, written on purpose. Each milestone starts small and cheap.
- The mission is mirrored to `<repo>/.agent-player/MISSION-<id>.md`, so you and the agent can read it.

**Team** (opens first for any session that spawned subagents): the lead is the orange block, wired to each subagent like servers behind a load balancer.
- **Working agents** sit in the front row, each with its own bot that hops on every tool call. A pill shows where it's going right now (`Edit · RahulRig.tsx`).
- **Finished agents** slide back to the shelf with a ✓.
- **Packets** on the wires are real messages: spawns and instructions out, hand-backs home, stops. Your own mid-turn messages fly in from **you**.
- **Panel:**
  - the selected agent's "going to" and "says", its last moves, and its hand-back report
  - team cost split per agent
  - a conversation feed (who told whom what)
  - the roster
- Drill into any agent (`#/s/<session>/a/<agent>`) for its own staircase, failures and coach.

**Repo map** (`▦ Repo map` under any project in the list, the **Repo map** tab in a session, or `#/r/<path>`): what the codebase is, what it serves, and how each request is served.
- **Stage:** clients → one platform per route module (admin, auth, …) with one block per endpoint → the stores (Redis, Postgres, Mongo, disk, outside APIs, queues).
  - A block's colour is how it's served: green = cache first, blue = DB on every request, orange = writes, violet = outside call or queue, yellow = disk. Tall blocks are writes.
  - Pick an endpoint and the bot carries a request along its real path. Packets ride each wire, and the bubble names the step (`DB read: User.findById(...)`).
- **Panel:**
  - **The endpoint:** verdict ("Cache first; the database only on a miss · key `user:{id}` · TTL 300s"), every step with `file:line` (click to see the code, or open it in your editor), and risks.
  - **Endpoints:** filter by strategy, store, module or text.
  - **Tree:** folders by size, files that hold endpoints are badged.
  - **Stack:** detected from manifests, compose files, env key *names* and imports.
- **Two layers:**
  - **Quick scan** (free, about 0.5s): routes for FastAPI, Flask, Django, Express, Nest, Next.js, Go, Spring and Rails, including mount prefixes split across files. It follows each handler 2 calls deep to the first cache, DB, outside or disk call.
  - **Trace with Claude** (read-only plan mode, about $0.50–3): follows every handler into the service and repo layers and returns keys, TTLs, tables and risks. Every `file:line` it cites is checked on disk, and a ✕ marks any that don't exist. After later commits, the map flags endpoints whose files changed.
- **Change it…:** the dock sends the endpoint's handler and current path along with your request, e.g. "cache this in Redis for 5 minutes and clear it on writes". The new session shows up live like any other.

**Other repos**: when a session reads or edits files outside its own folder, it shows.
- **Floor:** an orange arc flies from the session's block to the repo it changed ("✎ 36 files in another-file"). A dashed blue arc means it only read there. A repo with no sessions of its own appears as a ghost block. Each new edit out there sends a packet along the arc, live.
- **Lists:** the floor's **Changed other repos** card lists them all. A repo's map shows **Changed from other sessions**, so the receiving repo sees who touched it.
- **Session tab "Other repos":**
  - every file it touched, grouped on each repo's platform (orange = edited, taller = more edits; blue = read; green = commands ran there)
  - click a file to review the **net change in that repo now** (`git diff HEAD`, or "already committed in abc123") and **every edit the session made**, as red/green diffs with step numbers and which agent did it
  - **Ask the session why** asks it, in a read-only fork, why it changed the file and what could break
- **What counts:** Edit, Write and Read paths, plus absolute paths inside Bash, Grep and Glob calls (so `cd ~/other-repo && …` counts). Subagents' work is included.
  - Files are grouped by repo: nearest `.git`, else a folder you've run sessions in, else a README or manifest.
  - Folders of repos (`~/personal`), Downloads, Desktop and dot-folders are ignored.

**Session**: the agent's *moves* (one narrated intent plus its tool calls) form a staircase. That's 68 moves instead of 272 raw steps.
- The bot hops move to move and says, in the agent's own words, what it's doing.
- **↺ amber** = failed, then fixed (with what the detour cost). **✕ red** = still failing.
- **Failure stories:** what it tried, what it got, what fixed it, and what it cost. **teach it** writes the lesson to the project's `CLAUDE.md`, so every future session knows. **why?** asks the agent in a read-only fork.
- **Coach:** context weight, cache health, re-reads, failing tools, exploring in the main thread. Every tip is backed by a number.

## Talking to agents

The dock has three modes:
- **Discuss**: plan mode, read-only.
- **Build**: accepts edits.
- **Mission**: goal → plan → you approve → it runs.

Sessions that are open in your editor are forked, so your editor's copy is never touched. The **Playbook** is a system prompt added to every new session started from here.

## How it works

| Piece | Choice |
|---|---|
| Data | Tails `~/.claude/projects/**/*.jsonl` (byte offsets; noise skipped without parsing; full step detail read back on demand) |
| Backend | Python, FastAPI. REST for commands, SSE for live updates |
| Agents | `claude -p --output-format stream-json` (missions use `--permission-mode auto`) |
| UI | Vanilla JS + SVG iso engine. Motion copied from designed-to-scale: 680ms back-eased drop, 820ms moves |

- `data/`: cache, missions, goals, settings. Delete `data/cache.pkl` to force a full re-read.
- Security: binds to 127.0.0.1 only. Mutating routes need an `X-Agent-Player` header and a same-origin request. Done-checks run only after you approve the plan.
- Tuning the bot: `web/bot.js` → `HOP` (crouch, air and land times, arc, squash and stretch). Set `fps: 24` for frame-by-frame motion.
