"""The hooks with a hosted board (hooks/hosted.py): the wake-up tests again, against a stand-in for the board over HTTP and
with no `ftask` command, and what may happen to the key."""
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import fake_ftask
import test_hook
import test_wake

import hosted  # noqa: E402  (test_wake put hooks/ on the path)
import wake  # noqa: E402

GOOD = "ftk_0123456789ab_" + "k" * 43
URL = "CLAUDE_PLUGIN_OPTION_BOARD_URL"
KEY = "CLAUDE_PLUGIN_OPTION_BOARD_KEY"


class Board(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, folder):
        super().__init__(("127.0.0.1", 0), Handler)
        self.folder, self.calls, self.status = folder, [], None
        self.hang, self.foreign, self.let_go = False, False, threading.Event()
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_port}/mcp"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def say(self, code, body, **headers):
        out = json.dumps(body).encode()
        self.send_response(code)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_POST(self):
        s = self.server
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        s.calls.append((self.path, self.headers.get("Authorization"), raw.decode()))
        if s.hang:
            return s.let_go.wait(60)
        if s.foreign:
            return self.say(404, {"code": 404, "message": "Application not found"})
        if isinstance(s.status, str):
            return self.say(302, {}, Location=s.status)
        if s.status or os.path.exists(s.folder + "/board.json.down"):
            return self.say(s.status or 503, {"error": "no", "code": {401: "agent-key", 403: "closed"}.get(s.status, "x")})
        if self.path != "/api/agent" or self.headers.get("Authorization") != "Bearer " + GOOD:
            return self.say(401, {"error": "no", "code": "agent-key"})
        fake_ftask.FILE = s.folder + "/board.json"
        m = json.loads(raw)
        a, b = m["args"], fake_ftask.board()
        if m["call"] == "wait":
            out = fake_ftask.look(a["ref"], a.get("since"))
            if out is None:
                return self.say(404, {"error": "no such task", "code": "NotFound"})
        elif m["call"] == "unhandled":
            out = [{"id": i} for i in b.get("unhandled", [])]
        else:
            out = [dict(e, task_id=e["task"]) for e in b["events"] if e["seq"] > a["after_seq"]][:a["limit"]]
        self.say(200, {"result": out})


class HostedWakeTests(test_wake.WakeTests):
    """Every wake-up test, with a hosted board and without the command."""

    def setUp(self):
        super().setUp()
        os.unlink(self.dir + "/bin/ftask" + (".exe" if os.name == "nt" else ""))
        self.http = Board(self.dir)
        self.addCleanup(lambda: (self.http.shutdown(), self.http.server_close()))
        self.env.update({URL: self.http.url, KEY: GOOD, "PATH": os.pathsep.join((self.dir + "/bin", *([os.path.dirname(sys.executable)] if os.name == "nt" else ["/usr/bin", "/bin"])))})

    def quiet(self, p, seconds=4):
        super().quiet(p, max(seconds, 4))

    def ends(self, p, seconds):
        code, text = super().ends(p, seconds + 4)                     # it asks every 3 seconds
        self.assertNotIn(GOOD, text)
        return code, text.replace("ftask_show tool, task ", "`ftask show ")

    def tool(self, tid, did, cmd):
        told = [{"type": "text", "text": json.dumps({"id": tid, "key": "p/x"})}]
        return {"tool_name": "mcp__plugin_ftask_board__ftask_" + ("reply" if "reply" in cmd else "add"), "tool_input": {}, "tool_response": told}

    def test_done_wakes_at_once_with_the_answer(self):
        self.add()
        p = self.stop()
        self.quiet(p)
        self.answer("aaaaaa", ["Blue"])
        self.human("aaaaaa", "upload", name="scan.pdf", path=None)
        self.human("aaaaaa", "done")
        code, text = self.ends(p, 1)
        self.assertEqual(code, 2)
        for part in ("Which?", "Blue", "scan.pdf", "marked it done", "ftask_handled"):
            self.assertIn(part, text)
        self.assertNotIn("`ftask handled", text)
        self.assertEqual({(path, key) for path, key, _ in self.http.calls}, {("/api/agent", "Bearer " + GOOD)})
        self.assertEqual(self.ends(self.stop(), 5), (0, ""))

    def test_never_in_print_mode_or_switched_off(self):
        self.add()
        self.run_hook("SessionEnd")
        time.sleep(3)                                                 # the wait that add() started has gone
        self.human("aaaaaa", "done")
        n = len(self.http.calls)
        for env in ({"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}, {"FTASK_WAKE": "off"}, {KEY: ""}, {URL: ""}, {"CLAUDE_PID": ""}):
            self.assertEqual(self.ends(self.stop(env=env), 5), (0, ""), env)
        self.assertEqual(len(self.http.calls), n)

    def test_a_cancelled_key_ends_the_wait(self):
        self.add()
        p = self.stop()
        self.quiet(p)
        self.http.status = 401
        self.assertEqual(self.ends(p, 20), (0, ""))
        n = len(self.http.calls)
        time.sleep(4)
        self.assertEqual(len(self.http.calls), n)

    def test_the_key_does_not_follow_a_redirect(self):
        other = Board(self.dir)
        self.addCleanup(lambda: (other.shutdown(), other.server_close()))
        self.add()
        p = self.stop()
        self.quiet(p)
        self.http.status = other.url
        self.quiet(p)
        self.assertEqual(other.calls, [])

    def test_a_board_that_is_being_replaced_does_not_end_the_wait(self):
        self.add()
        p = self.stop()
        self.quiet(p)
        self.http.foreign = True                                      # what a proxy says while there is no board behind it
        self.quiet(p)
        self.http.foreign = False
        self.human("aaaaaa", "done")
        self.assertEqual(self.ends(p, 20)[0], 2)

    def test_a_task_is_remembered_when_the_board_does_not_answer_just_then(self):
        self.http.status = 503
        p = self.add(keep=True)
        self.http.status = None
        self.human("aaaaaa", "done")
        self.assertEqual(self.ends(p, 20)[0], 2)

    def test_a_board_that_hangs(self):
        self.addCleanup(self.http.let_go.set)
        self.add("aaaaaa")
        self.add("bbbbbb")
        self.human("aaaaaa", "done")
        self.human("bbbbbb", "done")
        self.http.hang = True
        p = self.stop()
        time.sleep(1)
        self.run_hook("SessionEnd")
        t0 = time.time()
        self.assertEqual(self.ends(p, 10), (0, ""))                   # one request at most after the session has gone
        self.assertEqual(self.run_hook("SessionStart", sid="s2", source="startup"), (0, "", ""))
        self.assertLess(time.time() - t0, 18)
        self.http.hang = False
        out = self.run_hook("SessionStart", sid="s2", source="startup")[1]
        self.assertTrue("aaaaaa" in out and "bbbbbb" in out, out)     # nothing was marked as read meanwhile

    def test_an_approval_names_the_tool(self):
        self.add()
        p = self.stop()
        self.human("aaaaaa", "answer", step=2, question="Approve", approval={"decision": "as_written"}, other="",
                   chosen=["APPROVED as written (sha256 0123). Read it with: ftask approved p/a 2 --text-only"])
        self.human("aaaaaa", "done")
        text = self.ends(p, 5)[1]
        self.assertIn("ftask_approved tool: task aaaaaa, step 2", text)
        self.assertNotIn("--text-only", text)

    def test_its_own_follow_ups_are_not_waited_for(self):
        self.board["tasks"][0].update(project="Agents", status="waiting", waiting_on="date 2027-01-05 (agent does this)")
        self.save()
        self.assertEqual(self.ends(self.start("PostToolUse", "wait", **self.tool("aaaaaa", "", "ftask add")), 5), (0, ""))
        self.assertEqual(self.ends(self.stop(), 5), (0, ""))

    def test_nothing_of_the_conversation_is_sent(self):
        t = self.tool("aaaaaa", "", "ftask add")
        self.start("PostToolUse", "wait", **dict(t, tool_input={"title": "PRIVATE"}))
        time.sleep(1)
        p = self.stop(last_assistant_message="PRIVATE words")
        self.quiet(p)
        self.assertGreater(len(self.http.calls), 2)
        self.assertNotIn("PRIVATE", str(self.http.calls))

    def test_many_events_at_once(self):
        with mock.patch.dict(os.environ, {URL: self.http.url, KEY: GOOD}):
            self.board["events"] = [{"seq": i + 1, "task": "bbbbbb", "kind": "step", "at": "", "detail": {}} for i in range(1500)]
            self.human("aaaaaa", "done")
            a = wake.Asked({"aaaaaa": 0})
            self.assertEqual(a.moved(1), set())                       # a full page: the next is asked for at once
            self.assertEqual(a.moved(1), {"aaaaaa"})
            self.assertEqual(a.moved(0.1), set())


class HostedAskTests(unittest.TestCase):
    def test_a_question_is_held_and_names_the_tools(self):
        t = test_hook.HookTests("turn")
        t.setUp()
        self.addCleanup(t.doCleanups)
        env = {URL: "https://b.example/mcp", KEY: GOOD, "PATH": "/nonexistent"}
        with mock.patch.dict(os.environ, env):
            t.bin = "/nonexistent"
            out = t.turn(test_hook.bash("ls"))
            self.assertIn("ftask_add tool", out["reason"])
            self.assertNotIn("`ftask add`", out["reason"])
            tool = "mcp__plugin_ftask_board__ftask_add"
            self.assertIsNone(t.turn(test_hook.event("PostToolUse", tool_name=tool, tool_input={"project": "Website"})))
            self.assertIsNotNone(t.turn(test_hook.event("PostToolUse", tool_name=tool, tool_input={"project": "Agents"})))


class AddressTests(unittest.TestCase):
    def test_only_an_address_and_key_that_belong_together_and_are_safe(self):
        for url, key, ok in (("https://b.example/mcp", GOOD, True), (" https://b.example:8443/mcp ", GOOD, True),
                             ("http://127.0.0.1:4747/mcp", GOOD, True), ("http://b.example/mcp", GOOD, False),
                             ("https://b.example", GOOD, False), ("https://x@b.example/mcp", GOOD, False),
                             ("https://b.example/mcp?x=1", GOOD, False), ("https://b.example/mcp", "", False),
                             ("https://b.example/mcp", "ftk_short", False), ("", GOOD, False), ("https://[/mcp", GOOD, False),
                             ("file:///mcp", GOOD, False), ("https://b.example:x/mcp", GOOD, False)):
            with mock.patch.dict(os.environ, {URL: url, KEY: key}):
                self.assertEqual(bool(hosted.configured()), ok, url)

    def test_the_manifest_gives_the_server_and_the_hooks_the_same_two_options(self):
        with open(os.path.join(test_hook.ROOT, ".claude-plugin", "plugin.json")) as f:
            d = json.load(f)
        self.assertEqual(d["mcpServers"]["board"], {"type": "http", "url": "${user_config.board_url}",
                                                    "headers": {"Authorization": "Bearer ${user_config.board_key}"}})
        self.assertTrue(d["userConfig"]["board_key"]["sensitive"])
        self.assertFalse(any(o.get("required") for o in d["userConfig"].values()))      # the free ftask needs neither
        self.assertEqual({"CLAUDE_PLUGIN_OPTION_" + k.upper() for k in d["userConfig"]}, {URL, KEY})


if __name__ == "__main__":
    unittest.main()
