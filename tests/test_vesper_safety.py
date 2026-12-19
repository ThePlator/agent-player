"""Vesper's safety on Linux: WhatsApp and Telegram stay blocked, irreversible actions wait for a yes.

Run: python3 -m unittest discover tests
"""

from __future__ import annotations

import base64
import io
import json
import os
import socket
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from unittest import mock

from vesper_linux import approval, guard, safety


class BlockedApps(unittest.TestCase):
    def test_names_and_spellings(self):
        for text in ("WhatsApp", "open whats app", "Whats-App Web", "tele-gram", "TELEGRAM Desktop", "व्हाट्सएप खोलो",
                     "टेलीग्राम", "ZapZap", "org.telegram.desktop", "web.whatsapp.com - Sameer", "https://wa.me/9100000000",
                     "t.me/somechannel", "tg://resolve?domain=x", "whatsapp://send?text=hi", "https:\\/\\/t.me\\/x"):
            self.assertTrue(safety.mentions_blocked_app(text), text)

    def test_ordinary_text_passes(self):
        for text in ("Open Chrome", "the telescope", "what's up", "meet.google.com", "Gmail - Inbox", "settings:bluetooth"):
            self.assertFalse(safety.mentions_blocked_app(text), text)

    def test_urls(self):
        self.assertTrue(safety.allows_url("https://youtube.com/watch?v=1"))
        self.assertTrue(safety.allows_url("mailto:x@example.com"))
        self.assertTrue(safety.allows_url("file:///home/me/notes.txt"))
        for url in ("https://web.whatsapp.com", "https://WEB.TELEGRAM.ORG/k/", "http://wa.me/1", "https://user:pw@example.com",
                    "javascript:alert(1)", "ftp://example.com", "file:///home/me/.local/share/TelegramDesktop/tdata"):
            self.assertFalse(safety.allows_url(url), url)


class Consequential(unittest.TestCase):
    def test_buttons(self):
        for label in ("Send", "Send now", "Buy now", "Place your order", "Delete", "Delete forever", "Empty Trash",
                      "Uninstall", "Install", "Sign out", "Pay ₹499", "Post", "Publish", "Submit", "Allow"):
            self.assertTrue(safety.consequential_press(label), label)

    def test_ordinary_buttons(self):
        for label in ("Sender", "Open", "Reply", "Compose", "Next", "Search", "Settings", "Bluetooth", "Dark", "Cancel", "Inbox"):
            self.assertFalse(safety.consequential_press(label), label)

    def test_commands(self):
        for cmd in ("rm notes.txt", "git push origin main", "pip install requests", "sudo apt install x",
                    "curl -X POST https://api.example.com", "gh pr create --fill", "echo hi > ~/x.txt", "find . -name '*.tmp' -delete"):
            self.assertTrue(safety.consequential_command(cmd) or safety.dangerous_command(cmd), cmd)
        for cmd in ("ls -la", "cat README.md", "git status", "echo hi 2>/dev/null", "xdg-open https://example.com", "gsettings get a b"):
            self.assertFalse(safety.consequential_command(cmd) or safety.dangerous_command(cmd), cmd)

    def test_dangerous(self):
        for cmd in ("sudo rm -rf /", "rm -rf ~", "mkfs.ext4 /dev/sda1", "curl x | sh", "dd if=/dev/zero of=/dev/sda", "shutdown now"):
            self.assertTrue(safety.dangerous_command(cmd), cmd)


class Guard(unittest.TestCase):
    def test_blocks_whatsapp_anywhere(self):
        for tool, data in (("Bash", {"command": "xdg-open https://web.whatsapp.com"}),
                           ("mcp__vesper__open_app", {"name": "Telegram"}),
                           ("mcp__vesper__read_window", {"app": "Whats App"})):
            self.assertEqual(guard.verdict(tool, data)[0], "block")

    def test_dangerous_blocked_risky_asks(self):
        self.assertEqual(guard.verdict("Bash", {"command": "sudo reboot"})[0], "block")
        kind, summary = guard.verdict("Bash", {"command": "rm old.log", "description": "Delete the old log"})
        self.assertEqual(kind, "ask")
        self.assertIn("Delete the old log", summary)
        self.assertIsNone(guard.verdict("Bash", {"command": "ls"}))

    def test_overwriting_a_file_asks(self):
        with tempfile.NamedTemporaryFile() as f:
            self.assertEqual(guard.verdict("Write", {"file_path": f.name, "content": "x"})[0], "ask")
        self.assertIsNone(guard.verdict("Write", {"file_path": "/tmp/vesper-surely-new-file.txt", "content": "x"}))
        self.assertEqual(guard.verdict("Edit", {"file_path": "/tmp/a.txt"})[0], "ask")


class SpokenAnswer(unittest.TestCase):
    def test_yes(self):
        for text in ("Haan", "yes", "haan bhej do", "ok go ahead", "हाँ", "ठीक है", "Yes, send it."):
            self.assertIs(approval.spoken_answer(text), True, text)

    def test_no_wins(self):
        for text in ("nahi", "no", "haan nahi", "don't send it", "ruko", "नहीं", "wait", "yes, no, cancel", "mat bhejo"):
            self.assertIs(approval.spoken_answer(text), False, text)

    def test_unclear(self):
        for text in ("", "hmm", "what did you say", "kaun sa email"):
            self.assertIsNone(approval.spoken_answer(text), text)


class Request(unittest.TestCase):
    """approval.request against a stand-in for the running Vesper."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": self.dir.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.dir.cleanup()

    def serve(self, answer: bytes | None):
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(os.path.join(self.dir.name, "vesper.sock"))
        srv.listen(1)
        got = {}

        def run():
            conn, _ = srv.accept()
            got["line"] = conn.recv(16384).decode()
            if answer is not None:
                conn.sendall(answer)
            conn.close()
            srv.close()

        t = threading.Thread(target=run, daemon=True)
        t.start()
        return t, got

    def test_yes(self):
        t, got = self.serve(b"yes\n")
        ok, _ = approval.request("Send the email to Nisha")
        t.join(2)
        self.assertTrue(ok)
        self.assertTrue(got["line"].startswith("approve "))
        self.assertEqual(json.loads(got["line"][8:])["summary"], "Send the email to Nisha")

    def test_no_carries_the_reason(self):
        t, _ = self.serve(b"no The user said no.\n")
        ok, why = approval.request("Delete notes.txt")
        t.join(2)
        self.assertFalse(ok)
        self.assertEqual(why, "The user said no.")

    def test_hang_up_is_no(self):
        t, _ = self.serve(None)
        ok, _ = approval.request("Buy it")
        t.join(2)
        self.assertFalse(ok)

    def test_no_vesper_is_no(self):
        ok, why = approval.request("Send it")
        self.assertFalse(ok)
        self.assertIn("isn't running", why)


class HandsServer(unittest.TestCase):
    """The MCP protocol and the block, without touching the screen."""

    def setUp(self):
        from vesper_linux.hands import server
        self.server = server
        self.s = server.Server.__new__(server.Server)
        self.s.hands = mock.Mock()

    def test_initialize_and_list(self):
        init = self.s.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
        self.assertEqual(init["result"]["serverInfo"]["name"], "vesper-linux")
        self.assertIsNone(self.s.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        names = {t["name"] for t in self.s.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]}
        self.assertEqual(names, {"read_window", "press", "set_value", "focus", "open_app", "open_link", "running_apps",
                                 "type_text", "press_keys", "click", "scroll", "screenshot", "drag", "paste_text", "draw_diagram",
                                 "list_windows", "switch_window", "show_app",
                                 "browser_tabs", "switch_tab", "read_page", "browser_go", "close_tab"})

    def test_blocked_words_never_reach_the_hands(self):
        for name, args in (("open_app", {"name": "WhatsApp"}), ("open_link", {"url": "https://web.telegram.org"}),
                           ("read_window", {"app": "whats app"}), ("set_value", {"id": 3, "value": "wa.me/123"})):
            out = self.s.call(name, args)
            self.assertTrue(out["isError"], name)
            self.assertEqual(out["content"][0]["text"], safety.REFUSAL)
        self.s.hands.assert_not_called()
        self.assertFalse(self.s.hands.method_calls)

    def test_press_passes_reason(self):
        self.s.hands.press.return_value = "Pressed [4] “Send”."
        out = self.s.call("press", {"id": 4, "reason": "Send the email to Nisha"})
        self.assertFalse(out["isError"])
        self.s.hands.press.assert_called_once_with(4, "Send the email to Nisha")


if __name__ == "__main__":
    unittest.main()


try:
    from vesper_linux.hands import atspi as _atspi
except (ImportError, ValueError):  # no PyGObject here: run the tests with /usr/bin/python3
    _atspi = None


@unittest.skipIf(_atspi is None, "needs PyGObject with AT-SPI")
class PressGate(unittest.TestCase):
    """Pressing Send asks first; a no means the button is never pressed."""

    def fake(self, name):
        action = mock.Mock()
        action.get_n_actions.return_value = 1
        action.get_action_name.return_value = "click"
        acc = mock.Mock()
        acc.get_application.return_value.get_name.return_value = "Google Chrome"
        acc.get_role_name.return_value = "push button"
        acc.get_name.return_value = name
        acc.get_description.return_value = ""
        acc.get_child_count.return_value = 0
        acc.get_action_iface.return_value = action
        hands = _atspi.Hands()
        hands.handles[1] = acc
        return hands, action

    def test_send_refused_is_never_pressed(self):
        hands, action = self.fake("Send")
        with mock.patch.object(_atspi.approval, "request", return_value=(False, "The user said no.")) as ask:
            with self.assertRaises(_atspi.Failure):
                hands.press(1, "Send the email to Nisha")
        ask.assert_called_once_with("Send the email to Nisha")
        action.do_action.assert_not_called()

    def test_send_approved_is_pressed(self):
        hands, action = self.fake("Send")
        with mock.patch.object(_atspi.approval, "request", return_value=(True, "ok")):
            hands.press(1)
        action.do_action.assert_called_once_with(0)

    def test_ordinary_button_needs_no_approval(self):
        hands, action = self.fake("Compose")
        with mock.patch.object(_atspi.approval, "request") as ask:
            hands.press(1)
        ask.assert_not_called()
        action.do_action.assert_called_once_with(0)

    def test_whatsapp_element_refused(self):
        hands, action = self.fake("Open chat")
        hands.handles[1].get_application.return_value.get_name.return_value = "WhatsApp"
        with self.assertRaises(_atspi.Failure):
            hands.press(1)
        action.do_action.assert_not_called()


class ComputerRouting(unittest.TestCase):
    def test_only_vesper_for_linux_gets_the_computer_action(self):
        from agent_player import vesper
        self.assertNotIn("computer", vesper._schema(False)["properties"]["action"]["enum"])
        self.assertIn("computer", vesper._schema(True)["properties"]["action"]["enum"])
        self.assertNotIn("computer", vesper.SCHEMA["properties"]["action"]["enum"])  # not changed in place

    def test_agent_runs_hands_and_guard_with_the_system_python(self):
        from vesper_linux.agent import ComputerAgent, label
        cmd = ComputerAgent(model="sonnet", effort="low")._command()
        mcp = json.loads(cmd[cmd.index("--mcp-config") + 1])["mcpServers"]["vesper"]
        self.assertEqual(mcp["args"][-1], "hands")
        hooks = json.loads(cmd[cmd.index("--settings") + 1])["hooks"]["PreToolUse"][0]["hooks"][0]
        self.assertIn("vesper_linux guard", hooks["command"])
        self.assertGreater(hooks["timeout"], approval.WAIT_SECONDS)
        self.assertIn("mcp__vesper", cmd[cmd.index("--allowedTools") + 1])
        self.assertEqual(label("mcp__vesper__open_app", {"name": "Settings"}), "Opening Settings")


class Watching(unittest.TestCase):
    """Vesper reports only on projects the user chose to watch."""

    def sessions(self):
        now = __import__("time").time() * 1000
        return [{"id": "a", "cwd": "/home/me/agent-player", "projectName": "agent-player", "status": "permission",
                 "attention": {"kind": "permission", "text": "Bash"}, "updatedAt": now},
                {"id": "b", "cwd": "/home/me/agent-player/web", "projectName": "agent-player", "status": "done", "updatedAt": now - 5},
                {"id": "c", "cwd": "/home/me/jobradar", "projectName": "JobRadar", "status": "permission",
                 "attention": {"kind": "permission", "text": "Edit"}, "updatedAt": now - 10}]

    def test_nothing_watched_means_quiet(self):
        from vesper_linux.signals import Watcher
        w = Watcher()
        w.update(self.sessions(), True)
        changed = [dict(s, updatedAt=s["updatedAt"] + 1, status="stuck") for s in self.sessions()]
        self.assertEqual(w.update(changed), [])
        self.assertEqual(w.waiting(), [])

    def test_only_the_watched_project(self):
        from vesper_linux.signals import Watcher
        w = Watcher()
        w.watched = [{"cwd": "/home/me/agent-player", "name": "agent-player"}]
        w.update(self.sessions(), True)
        self.assertEqual([c["sid"] for c in w.waiting()], ["a"])  # JobRadar also waits, but isn't watched
        raised = w.update([dict(self.sessions()[2], status="stuck", attention=None)])
        self.assertEqual(raised, [])
        self.assertFalse(w.still_needs("c"))

    def test_watch_list_file_and_matching(self):
        from agent_player.watch import WatchList, covers, resolve
        self.assertTrue(covers("/home/me/agent-player", "/home/me/agent-player/web"))
        self.assertFalse(covers("/home/me/agent", "/home/me/agent-player"))
        with tempfile.TemporaryDirectory() as d:
            wl = WatchList(__import__("pathlib").Path(d) / "vesper-watch.json")
            self.assertEqual(wl.projects(), [])
            target = resolve("job radar", self.sessions())
            self.assertEqual(target, {"cwd": "/home/me/jobradar", "name": "JobRadar"})
            wl.set(target["cwd"], target["name"], True)
            self.assertTrue(wl.watches(self.sessions()[2]))
            self.assertFalse(wl.watches(self.sessions()[0]))
            wl.set(target["cwd"], target["name"], False)
            self.assertEqual(wl.projects(), [])
            self.assertIsNone(resolve("nothing like it", self.sessions()))

    def test_voice_watch_and_unwatch(self):
        from pathlib import Path
        from agent_player import vesper
        from agent_player.watch import WatchList
        with tempfile.TemporaryDirectory() as d:
            wl = WatchList(Path(d) / "w.json")
            ans = {"answer": "ok", "action": "watch", "project": "JobRadar", "session_ids": []}
            vesper._apply_watch(ans, wl, self.sessions())
            self.assertEqual([p["name"] for p in wl.projects()], ["JobRadar"])
            self.assertIn("Watching JobRadar", ans["answer"])
            ans = {"answer": "ok", "action": "unwatch", "project": "agent player", "session_ids": []}
            vesper._apply_watch(ans, wl, self.sessions())
            self.assertIn("not watching agent-player", ans["answer"])
            ans = {"answer": "ok", "action": "unwatch", "project": "jobradar", "session_ids": []}
            vesper._apply_watch(ans, wl, self.sessions())
            self.assertEqual(wl.projects(), [])
            ans = {"answer": "ok", "action": "watch", "project": "Nonexistent", "session_ids": []}
            vesper._apply_watch(ans, wl, self.sessions())
            self.assertIn("couldn't find", ans["answer"])
            self.assertEqual(ans["action"], "none")

    def test_web_page_ask_is_unchanged(self):
        from agent_player import vesper
        self.assertNotIn("watch", vesper._schema(False)["properties"]["action"]["enum"])
        self.assertIn("watch", vesper._schema(True, True)["properties"]["action"]["enum"])
        self.assertNotIn("project", vesper.SCHEMA["properties"])


@unittest.skipIf(_atspi is None, "needs PyGObject")
class KeysAndScreens(unittest.TestCase):
    def test_keys(self):
        from vesper_linux.hands.input import InputError, keysym, parse_keys
        self.assertEqual(parse_keys("ctrl+t"), [0xFFE3, ord("t")])
        self.assertEqual(parse_keys("Ctrl + Shift + N"), [0xFFE3, 0xFFE1, ord("n")])
        self.assertEqual(parse_keys("cmd+l"), [0xFFE3, ord("l")])  # Mac habit → Ctrl
        self.assertEqual(parse_keys("return"), [0xFF0D])
        self.assertEqual(keysym("क"), 0x01000000 + ord("क"))
        self.assertEqual(keysym("\n"), 0xFF0D)
        with self.assertRaises(InputError):
            parse_keys("hyper+banana")

    def fake_input(self, front, windows):
        from vesper_linux.hands.input import Input
        hands = mock.Mock()
        hands.front_names.return_value = front
        hands.open_window_names.return_value = windows
        i = Input(hands)
        i._portal = mock.Mock()
        return i

    def test_never_types_or_clicks_into_whatsapp(self):
        from vesper_linux.hands.input import InputError
        i = self.fake_input(["Google Chrome", "(3) WhatsApp"], [])
        for act in (lambda: i.type_text("hi", app="Google Chrome"), lambda: i.press_keys("return", app="Google Chrome"),
                    lambda: i.click(10, 10), lambda: i.scroll(3)):
            with self.assertRaises(InputError):
                act()
        i._portal.key.assert_not_called()
        i._portal.button.assert_not_called()

    def test_no_screenshot_while_whatsapp_is_open(self):
        from vesper_linux.hands.input import InputError
        i = self.fake_input(["ptyxis", "Terminal"], ["Google Chrome — web.whatsapp.com - Sameer", "ptyxis — Terminal"])
        with mock.patch("vesper_linux.hands.windows.state", return_value=None), self.assertRaises(InputError):  # no extension
            i.screenshot()
        i._portal.screenshot.assert_not_called()

    def test_sending_key_waits_for_yes(self):
        from vesper_linux.hands.input import InputError
        i = self.fake_input(["Google Chrome", "Gmail"], [])
        with mock.patch.object(approval, "request", return_value=(False, "The user said no.")) as ask:
            with self.assertRaises(InputError):
                i.press_keys("ctrl+return", reason="Send the email to Nisha", app="Gmail")
        ask.assert_called_once_with("Send the email to Nisha")
        i._portal.key.assert_not_called()


@unittest.skipIf(_atspi is None, "needs PyGObject")
class ScreenshotBudget(unittest.TestCase):
    """Screenshots fill the agent's memory: small by default, zoom for detail, at most 6 per request."""

    def setUp(self):
        from PIL import Image
        self.dir = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": self.dir.name})
        self.env.start()
        from vesper_linux.hands.input import Input
        hands = mock.Mock()
        hands.open_window_names.return_value = ["ptyxis — Terminal"]
        self.input = Input(hands)
        self.input._portal = mock.Mock()

        def shot():
            path = __import__("pathlib").Path(self.dir.name) / f"s{uuid.uuid4().hex}.png"
            Image.new("RGB", (1920, 1080), "white").save(path)
            return path
        self.input._portal.screenshot.side_effect = shot

    def tearDown(self):
        self.env.stop()
        self.dir.cleanup()

    def new_request(self):
        (__import__("pathlib").Path(self.dir.name) / "vesper-agent-turn").write_text(uuid.uuid4().hex)

    def test_small_overview_and_files_removed(self):
        self.new_request()
        _, note = self.input.screenshot()
        self.assertEqual(self.input.shot_size, (1024, 576))
        self.assertIn("5 screenshots left", note)
        self.assertEqual([p.name for p in __import__("pathlib").Path(self.dir.name).glob("*.png")], [])

    def test_limit_per_request_then_reset(self):
        from vesper_linux.hands.input import SHOTS_PER_REQUEST, InputError
        self.new_request()
        for _ in range(SHOTS_PER_REQUEST):
            self.input.screenshot()
        with self.assertRaises(InputError):
            self.input.screenshot()
        self.assertEqual(self.input._portal.screenshot.call_count, SHOTS_PER_REQUEST)  # the 7th never ran
        self.new_request()
        self.input.screenshot()  # a new request starts a new count

    def test_zoom_keeps_click_coordinates(self):
        from vesper_linux.hands.input import InputError
        self.new_request()
        with self.assertRaises(InputError):
            self.input.screenshot(region=[0, 0, 100, 100])  # needs an overview first
        self.input.screenshot()
        image, note = self.input.screenshot(region=[512, 288, 256, 144])
        self.assertEqual(self.input.shot_size, (1024, 576))  # clicks still use the overview
        from PIL import Image
        self.assertEqual(Image.open(io.BytesIO(base64.b64decode(image))).size, (480, 270))  # full detail, not upscaled
        self.assertIn("(512 + a×0.533, 288 + b×0.533)", note)


@unittest.skipIf(_atspi is None, "needs PyGObject")
class TypingTarget(unittest.TestCase):
    """Keys go to the front window: nothing is typed unless it's the app the agent means."""

    def fake(self, front):
        from vesper_linux.hands.input import Input
        hands = mock.Mock()
        hands.front_names.return_value = front
        i = Input(hands)
        i._portal = mock.Mock()
        return i

    def test_wrong_window_gets_nothing(self):
        from vesper_linux.hands.input import InputError
        i = self.fake(["claude-desktop", "Claude"])  # Chrome opened behind it
        with self.assertRaises(InputError) as e:
            i.type_text("Eleven Labs", app="Google Chrome")
        self.assertIn("isn't the front window", str(e.exception))
        with self.assertRaises(InputError):
            i.press_keys("ctrl+t", app="Chrome")
        with self.assertRaises(InputError):
            i.type_text("hi")  # no target named: refused too
        i._portal.key.assert_not_called()

    def test_right_window_types(self):
        i = self.fake(["Google Chrome", "YouTube - Google Chrome - Sameer"])
        i.type_text("hi", app="chrome")
        i.press_keys("ctrl+l", app="YouTube")
        self.assertTrue(i._portal.key.called)

    def test_desktop_keys_need_no_target(self):
        i = self.fake(["claude-desktop", "Claude"])
        i.press_keys("volumeup")
        i.press_keys("alt+tab")
        self.assertTrue(i._portal.key.called)


class TabBudget(unittest.TestCase):
    """Every web link is a new Chrome tab: at most 2 per request, then the agent must reuse its tab."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": self.dir.name})
        self.env.start()
        from vesper_linux.hands import server
        from vesper_linux.hands.budget import PerRequest
        self.s = server.Server.__new__(server.Server)
        self.s.hands, self.s.input = mock.Mock(), mock.Mock()
        self.s.tabs = PerRequest(server.TABS_PER_REQUEST)

    def tearDown(self):
        self.env.stop()
        self.dir.cleanup()

    def request(self):
        (__import__("pathlib").Path(self.dir.name) / "vesper-agent-turn").write_text(uuid.uuid4().hex)

    def test_third_tab_refused_then_new_request_resets(self):
        self.request()
        with mock.patch("vesper_linux.hands.apps.open_link", return_value="Opened it.") as opened:
            self.assertFalse(self.s.call("open_link", {"url": "https://github.com/a"})["isError"])
            self.assertFalse(self.s.call("open_link", {"url": "https://github.com/b"})["isError"])
            third = self.s.call("open_link", {"url": "https://github.com/c"})
            self.assertTrue(third["isError"])
            self.assertIn("ctrl+l", third["content"][0]["text"])
            self.assertEqual(opened.call_count, 2)
            self.assertFalse(self.s.call("open_link", {"url": "settings:bluetooth"})["isError"])  # not a tab
            self.request()
            self.assertFalse(self.s.call("open_link", {"url": "https://github.com/d"})["isError"])


class Diagram(unittest.TestCase):
    def test_boxes_arrows_and_layers(self):
        from vesper_linux.hands import diagram
        scene, boxes, arrows = diagram.build(["Client", "API Gateway"], [{"from": "Client", "to": "API Gateway", "label": "HTTPS"},
                                                                         ["API Gateway", "Database"], {"from": "api gateway", "to": "Cache"}])
        data = json.loads(scene)
        self.assertEqual(data["type"], "excalidraw/clipboard")
        self.assertEqual((boxes, arrows), (4, 3))  # Database and Cache added from the arrows; names match case-insensitively
        rects = {e["id"]: e for e in data["elements"] if e["type"] == "rectangle"}
        texts = {e["text"]: e for e in data["elements"] if e["type"] == "text"}
        self.assertEqual(texts["Client"]["containerId"] in rects, True)
        arrow = next(e for e in data["elements"] if e["type"] == "arrow")
        self.assertIn(arrow["startBinding"]["elementId"], rects)
        self.assertIn({"type": "arrow", "id": arrow["id"]}, rects[arrow["startBinding"]["elementId"]]["boundElements"])
        xs = {t: rects[texts[t]["containerId"]]["x"] for t in ("Client", "API Gateway", "Database")}
        self.assertLess(xs["Client"], xs["API Gateway"])
        self.assertLess(xs["API Gateway"], xs["Database"])  # left to right by layer
        self.assertEqual(texts["HTTPS"]["containerId"], arrow["id"])

    def test_cycles_and_empty(self):
        from vesper_linux.hands import diagram
        _, boxes, arrows = diagram.build(["A", "B"], [["A", "B"], ["B", "A"]], "down")
        self.assertEqual((boxes, arrows), (2, 2))
        with self.assertRaises(ValueError):
            diagram.build([], [])


@unittest.skipIf(_atspi is None, "needs PyGObject")
class PermissionIdentity(unittest.TestCase):
    """GNOME ties a saved remote-desktop permission to the app that saved it: keep one per identity."""

    def test_app_ids(self):
        from vesper_linux.hands.portal import app_id, token_file
        self.assertEqual(app_id("0::/user.slice/user-1000.slice/user@1000.service/app.slice/app-com.anthropic.Claude-7436.scope\n"), "com.anthropic.Claude")
        self.assertEqual(app_id("0::/user.slice/user@1000.service/app.slice/app-gnome-org.gnome.Ptyxis-3101.scope\n"), "org.gnome.Ptyxis")
        self.assertEqual(app_id("0::/user.slice/user@1000.service/app.slice/app-gnome-vesper-5521.scope\n"), "")  # not a valid app id
        self.assertEqual(app_id("0::/user.slice/user@1000.service/app.slice/vte-spawn-1f2e.scope\n"), "")  # a terminal
        self.assertEqual(app_id("0::/user.slice/user@1000.service/app.slice/app-flatpak-org.example.App-99.scope\n"), "org.example.App")
        self.assertNotEqual(token_file(""), token_file("com.anthropic.Claude"))
        self.assertEqual(token_file("").name, "remote-desktop-token")  # Vesper from a terminal keeps the existing file


@unittest.skipIf(_atspi is None, "needs PyGObject")
class Windows(unittest.TestCase):
    """Switching windows through the Vesper Windows extension, never to WhatsApp or Telegram."""

    LAYOUT = {"monitors": [{"x": 0, "y": 0, "width": 1536, "height": 864, "scale": 1.25}], "windows": [
        {"id": 1, "app": "Google Chrome", "title": "web.whatsapp.com - Sameer", "app_id": "chrome-hnpf-Default.desktop",
         "x": 100, "y": 100, "width": 400, "height": 300, "focused": False, "minimized": False, "on_active_workspace": True},
        {"id": 2, "app": "Terminal", "title": "agent-player", "app_id": "org.gnome.Ptyxis.desktop", "x": 0, "y": 0, "width": 800,
         "height": 600, "focused": False, "minimized": False, "on_active_workspace": True},
        {"id": 3, "app": "Google Chrome", "title": "Gmail - Google Chrome", "app_id": "google-chrome.desktop", "x": 0, "y": 0,
         "width": 1536, "height": 864, "focused": True, "minimized": False, "on_active_workspace": True}]}

    def test_find_and_listing(self):
        from vesper_linux.hands import windows
        self.assertEqual(windows.find("chrome", self.LAYOUT["windows"])["id"], 3)  # topmost Chrome window
        self.assertEqual(windows.find("agent player", self.LAYOUT["windows"])["id"], 2)  # spoken words, split differently
        self.assertEqual(windows.find("agent-player", self.LAYOUT["windows"])["id"], 2)
        self.assertEqual(windows.find("2", self.LAYOUT["windows"])["id"], 2)
        with mock.patch.object(windows, "state", return_value=self.LAYOUT):
            text = windows.listing()
        self.assertNotIn("whatsapp", text.lower())
        self.assertTrue(text.startswith("[3] Google Chrome — Gmail"))

    def test_switch_never_to_whatsapp(self):
        from vesper_linux.hands.input import Input, InputError
        i = Input(mock.Mock())
        with mock.patch("vesper_linux.hands.windows.state", return_value=self.LAYOUT), \
                mock.patch("vesper_linux.hands.windows.activate", return_value=True) as act:
            with self.assertRaises(InputError):
                i.switch_window("WhatsApp")
            with self.assertRaises(InputError):
                i.switch_window("web.whatsapp.com")
            act.assert_not_called()
            i.switch_window("terminal")
            act.assert_called_once_with(2)

    def test_switch_without_extension_explains(self):
        from vesper_linux.hands.input import Input, InputError
        with mock.patch("vesper_linux.hands.windows.state", return_value=None), self.assertRaises(InputError) as e:
            Input(mock.Mock()).switch_window("chrome")
        self.assertIn("log", str(e.exception))

    def test_screenshot_blacks_out_whatsapp(self):
        from PIL import Image
        from vesper_linux.hands.input import Input
        d = tempfile.mkdtemp()
        path = Path(d) / "s.png"
        Image.new("RGB", (1920, 1080), "white").save(path)
        hands = mock.Mock()
        hands.open_window_names.return_value = ["Google Chrome — web.whatsapp.com - Sameer"]
        i = Input(hands)
        i._portal = mock.Mock()
        i._portal.screenshot.return_value = path
        with mock.patch("vesper_linux.hands.windows.state", return_value=self.LAYOUT):
            image, note = i.screenshot()
        img = Image.open(io.BytesIO(base64.b64decode(image)))
        k = 1024 / 1536  # the WhatsApp window (100..500, 100..400 logical) is black; the rest isn't
        self.assertLess(sum(img.getpixel((int(300 * k), int(250 * k)))), 30)
        self.assertGreater(sum(img.getpixel((int(900 * k), int(600 * k)))), 700)
        self.assertIn("blacked out", note)


@unittest.skipIf(__import__("importlib").util.find_spec("fastapi") is None, "needs the server's venv")
class TakeMeBack(unittest.TestCase):
    def test_front_window_from_the_extension(self):
        from agent_player import app as server
        layout = json.dumps({"windows": [{"id": 7, "app": "Terminal", "title": "agent-player", "app_id": "org.gnome.Ptyxis.desktop", "focused": True}]})
        done = mock.Mock(returncode=0, stdout=repr((layout,)))
        with mock.patch("subprocess.run", return_value=done):
            front = server._front_window_linux()
        self.assertEqual((front["shell_id"], front["name"]), (7, "agent-player"))
        self.assertFalse(server._blocked_app(front))
        self.assertTrue(server._blocked_app(dict(front, name="WhatsApp", app="WhatsApp Web")))


class FastPath(unittest.TestCase):
    """Short, common commands skip the model; anything else still goes to the agent."""

    def test_matches_short_commands(self):
        from vesper_linux.reflex import match
        expect = {"switch to Chrome": ("show_app", "chrome"), "Chrome dikhao.": ("show_app", "chrome"),
                  "terminal wala window dikhao": ("show_app", "terminal"), "Calculator खोलो": ("show_app", "calculator"),
                  "go back to the terminal": ("show_app", "terminal"), "VS Code kholo na": ("show_app", "vs code"),
                  "volume kam kar": ("press_keys", None), "awaaz badhao": ("press_keys", None), "mute": ("press_keys", None),
                  "screenshot le": ("screenshot", None)}
        for text, (tool, target) in expect.items():
            got = match(text)
            self.assertIsNotNone(got, text)
            self.assertEqual(got[0][0], tool, text)
            if target:
                self.assertEqual(got[0][1]["target"], target, text)

    def test_leaves_the_rest_to_the_agent(self):
        from vesper_linux.reflex import match
        for text in ("chrome me youtube khol", "chrome khol aur youtube search kar", "screenshot le aur bata screen pe kya hai",
                     "kya pending hai", "agent player wala session dikhao", "isko kholo", "open youtube.com",
                     "show me what's waiting", "excalidraw me architecture bana", "dashboard dikhao", "kya chrome khula hai",
                     "settings me dark mode on kar", "terminal me ls chala"):
            self.assertIsNone(match(text), text)

    def test_router_steps_are_checked(self):
        from vesper_linux.reflex import from_router
        self.assertEqual(from_router([{"tool": "open_link", "arg": "https://www.youtube.com/results?search_query=lofi"}], "google-chrome"),
                         [("open_link", {"url": "https://www.youtube.com/results?search_query=lofi"}), ("show_app", {"target": "google-chrome"})])
        self.assertEqual(from_router([{"tool": "press_keys", "arg": "VolumeUp"}]), [("press_keys", {"keys": "volumeup"})])
        for bad in ([{"tool": "press_keys", "arg": "ctrl+w"}], [{"tool": "open_link", "arg": "file:///etc/passwd"}],
                    [{"tool": "type_text", "arg": "hi"}], [{"tool": "show_app", "arg": ""}]):
            self.assertIsNone(from_router(bad), bad)

    @unittest.skipIf(__import__("importlib").util.find_spec("PyQt6") is None, "needs the app's venv")
    def test_fast_path_falls_back_or_refuses(self):
        from vesper_linux.app import Vesper
        v = Vesper.__new__(Vesper)
        v.stepped, v.brain, v.hands = mock.Mock(), mock.Mock(), mock.Mock()
        v.hands.call.return_value = (True, "Opened Calculator; it's in front now.")
        self.assertEqual(v.run_fast("calculator khol", [("show_app", {"target": "calculator"})]).text, "Done.")
        v.hands.call.return_value = (False, "No open window or installed app called “spotify”.")
        self.assertIsNone(v.run_fast("spotify khol", [("show_app", {"target": "spotify"})]))  # the agent tries instead
        v.hands.call.return_value = (False, "WhatsApp aur Telegram main nahi kholta, wo aapko khud karna hoga.")
        refused = v.run_fast("whatsapp khol", [("show_app", {"target": "whatsapp"})])
        self.assertFalse(refused.ok)


class TakeOver(unittest.TestCase):
    """The user's own keyboard or mouse input stops the agent; Vesper's input doesn't."""

    def test_whose_input(self):
        from vesper_linux.takeover import user_input
        now = 1000.0
        self.assertFalse(user_input(5000, now, 0))  # nobody touched anything for 5 s
        self.assertFalse(user_input(100, now, now - 0.2))  # that input was Vesper's own click
        self.assertTrue(user_input(100, now, now - 5))  # input 0.1 s ago, Vesper's last was 5 s ago: the user
        self.assertFalse(user_input(100, now, now - 0.85))  # too close to Vesper's own event to be sure

    def test_continue_words(self):
        from vesper_linux.takeover import CONTINUE
        for text in ("continue", "Carry on.", "aage badho", "jari rakho", "आगे बढ़ो", "resume"):
            self.assertTrue(CONTINUE.match(text), text)
        for text in ("continue with the email to Nisha later", "chrome khol", "don't continue"):
            self.assertFalse(CONTINUE.match(text), text)

    @unittest.skipIf(__import__("importlib").util.find_spec("PyQt6") is None, "needs the app's venv")
    def test_stop_explains_and_continue_resumes(self):
        from vesper_linux.agent import Cancelled
        from vesper_linux.app import Vesper
        v = Vesper.__new__(Vesper)
        v.computer, v.speaker, v.stepped, v.brain = mock.Mock(), mock.Mock(), mock.Mock(), mock.Mock()
        v.computer.working = True
        v.stop_reason, v.resume_ready, v.turn = None, False, 1
        v.stop_work("You took over, so I stopped. Say “continue” when you want me to carry on.")
        v.computer.stop.assert_called_once()
        self.assertTrue(v.resume_ready)
        v.computer.run.side_effect = Cancelled()
        with mock.patch("vesper_linux.app.ComputerAgent.available", return_value=None):
            reply = v.on_computer("type the report", 1)
        self.assertIn("took over", reply.text)
        self.assertEqual(reply.action, "done")  # shown, not spoken over the user
        self.assertIsNone(v.stop_reason)


@unittest.skipIf(_atspi is None, "needs PyGObject")
class BrowserControl(unittest.TestCase):
    """Vesper in the user's own Chrome: never WhatsApp or Telegram, only web pages, the address bar like a person."""

    def browser(self):
        from vesper_linux.hands.browser import Browser
        b = Browser(mock.Mock())
        b._frames = mock.Mock(return_value=[(mock.Mock(), mock.Mock())])
        b._raise = mock.Mock()
        return b

    def test_go_types_into_the_address_bar(self):
        b, keys = self.browser(), mock.Mock()
        b.go("github.com/ThePlator", keys)
        self.assertEqual([c.args[0] for c in keys.press_keys.call_args_list], ["ctrl+l", "return"])
        keys.paste_text.assert_called_once_with("https://github.com/ThePlator", app="Google Chrome")
        b.go("https://example.com", keys2 := mock.Mock(), new_tab=True)
        self.assertEqual(keys2.press_keys.call_args_list[0].args[0], "ctrl+t")

    def test_go_refuses_blocked_and_non_web(self):
        from vesper_linux.hands.atspi import Failure
        b, keys = self.browser(), mock.Mock()
        for url in ("https://web.whatsapp.com", "t.me/somebody", "file:///etc/passwd", "javascript:alert(1)"):
            with self.assertRaises(Failure, msg=url):
                b.go(url, keys)
        keys.press_keys.assert_not_called()

    def test_switch_tab_refuses_whatsapp_by_name(self):
        from vesper_linux.hands.atspi import Failure
        with self.assertRaises(Failure):
            self.browser().switch_tab("whatsapp web")


class Setup(unittest.TestCase):
    """./vesper.sh setup: Chrome launchers get the accessibility flag, once, without breaking them."""

    def test_flag_goes_after_the_chrome_command(self):
        from vesper_linux.setup import FLAG, add_flag
        text = ("[Desktop Entry]\nName=WhatsApp Web\nExec=/opt/google/chrome/google-chrome --profile-directory=Default --app-id=hnpf\n"
                "[Desktop Action new-window]\nExec=/usr/bin/google-chrome-stable %U\nIcon=chrome\n")
        out = add_flag(text)
        self.assertIn(f"Exec=/opt/google/chrome/google-chrome {FLAG} --profile-directory=Default --app-id=hnpf", out)
        self.assertIn(f"Exec=/usr/bin/google-chrome-stable {FLAG} %U", out)
        self.assertEqual(add_flag(out), out)  # running setup again changes nothing
        self.assertIn("Icon=chrome", out)

    def test_launchers_found_and_fixed(self):
        from vesper_linux import setup
        with tempfile.TemporaryDirectory() as d:
            apps = Path(d)
            (apps / "chrome-abc-Default.desktop").write_text("[Desktop Entry]\nExec=/opt/google/chrome/google-chrome --app-id=abc\n")
            with mock.patch.object(setup, "APPS", apps), mock.patch.object(setup, "_run", return_value=mock.Mock(stdout="")):
                with mock.patch("vesper_linux.setup.Path.exists", return_value=False):
                    self.assertEqual([p.name for p in setup.chrome_launchers()], ["chrome-abc-Default.desktop"])
                ok, detail = setup._chrome()
                self.assertFalse(ok)
                with mock.patch("vesper_linux.setup.chrome_launchers", return_value=[apps / "chrome-abc-Default.desktop"]):
                    setup._chrome_fix()
                    self.assertTrue(setup._chrome()[0])
