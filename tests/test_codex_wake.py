"""codex_wake.py against a stand-in board and a stand-in `codex`, with real hook calls and real waiter processes."""
import http.server
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "hooks", "codex_wake.py")
sys.path.insert(0, os.path.join(ROOT, "hooks"))
import codex_wake as wake  # noqa: E402

KEY = "Bearer ftk_test"
CODEX = """#!%s
import json, os, sys
d = os.environ["FAKE"]
if sys.argv[1:3] == ["mcp", "list"]:
    print("[" + open(d + "/server.json").read() + "]")
elif sys.argv[1:3] == ["mcp", "get"]:
    out = open(d + "/server.json").read()
    if json.loads(out)["name"] != sys.argv[3]:
        sys.exit(1)
    print(out)
elif sys.argv[1] == "queue":
    open(d + "/tries", "a").write("x")
    if os.path.exists(d + "/queue-fails"):
        sys.exit(1)
    open(d + "/queued", "a").write(json.dumps(sys.argv[2:]) + "\\n")
    if os.path.exists(d + "/queue-slow"):
        import time
        time.sleep(6)
"""


class Board:
    """Answers ftask_show and ftask_wait as the real one does: events are (seq, task id, by, what, detail)."""

    def __init__(self):
        self.events, self.asked, self.status, self.lock, self.trouble = [], [], 200, threading.Lock(), 0
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                m = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                status, out = outer.answer(self.headers, m["params"]["name"], m["params"]["arguments"])
                body = json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": {"content": [{"type": "text", "text": out}], "isError": out[0] != "{"}}).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass

            def log_message(self, *a):
                pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/mcp"

    def act(self, task, what, by="human", **detail):
        with self.lock:
            self.events.append((len(self.events) + 1, task, by, what, detail))

    def answer(self, headers, tool, a):
        self.asked.append((time.monotonic(), tool, a))
        if self.status != 200:
            return self.status, "{}"
        if headers["Authorization"] != KEY:
            return 401, "{}"
        if a["task"] == "deleted":
            return 200, "no task with id or key 'deleted'"
        if self.trouble:
            self.trouble -= 1
            return 200, "database is busy: database is locked"
        if tool == "ftask_show":
            return 200, json.dumps({"id": a["task"], "cursor": len(self.events)})
        end = time.monotonic() + a["timeout_seconds"]
        while True:
            hits = [e for e in self.events if e[0] > a["since"] and e[1] == a["task"]]
            if hits or time.monotonic() >= end:
                return 200, json.dumps({"timed_out": not hits, "cursor": len(self.events),
                                        "events": [{"by": e[2], "what": e[3], "task": e[1], "detail": e[4]} for e in hits]})
            time.sleep(0.03)


class WakeTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = t.name
        os.mkdir(self.dir + "/bin")
        with open(self.dir + "/bin/codex", "w") as f:
            f.write(CODEX % sys.executable)
        os.chmod(self.dir + "/bin/codex", 0o755)
        self.board = Board()
        self.addCleanup(self.board.srv.server_close)
        self.addCleanup(self.board.srv.shutdown)
        self.server(url=self.board.url, http_headers={"Authorization": KEY})
        self.env = dict(os.environ, PATH=self.dir + "/bin:" + os.environ["PATH"], FAKE=self.dir, PLUGIN_DATA=self.dir + "/data",
                        FTASK_WAKE_QUIET="0.3", FTASK_WAKE_LEAVE="2")
        self.env.pop("FTASK_WAKE", None)
        self.addCleanup(self.kill_all)

    def server(self, name="ftask", **transport):
        with open(self.dir + "/server.json", "w") as f:
            json.dump({"name": name, "enabled": True, "transport": transport}, f)

    # ---- acting as Codex

    def hook(self, event, sid="s1", env=None, **more):
        h = dict({"hook_event_name": event, "session_id": sid, "cwd": self.dir, "transcript_path": "/nonexistent"}, **more)
        p = subprocess.run([sys.executable, SCRIPT], input=json.dumps(h), env=env or self.env, text=True, capture_output=True, timeout=10)
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))

    def tool(self, name, args, out, sid="s1", error=False):
        self.hook("PostToolUse", sid, tool_name="mcp__ftask__ftask_" + name, tool_input=args,
                  tool_response={"content": [{"type": "text", "text": json.dumps(out)}], "isError": error})

    def add(self, tid, sid="s1", cursor=None, **args):
        self.tool("add", args, {"id": tid, "key": "k/" + tid, "title": "Title " + tid, "status": "open",
                                "cursor": len(self.board.events) if cursor is None else cursor}, sid)

    def notes(self, sid="s1"):
        with open(f"{self.dir}/data/wake/{sid}.json") as f:
            return json.load(f)

    def waiters(self):
        out = subprocess.run(["ps", "-eo", "pid=,stat=,args="], capture_output=True, text=True).stdout.splitlines()
        return [int(x.split()[0]) for x in out if SCRIPT + " wait " in x and not x.split()[1].startswith("Z") and self.mine(x.split()[0])]

    def mine(self, pid):
        try:
            with open(f"/proc/{pid}/environ") as f:
                return self.dir in f.read()
        except OSError:
            return sys.platform != "linux"

    def kill_all(self):
        for pid in self.waiters():
            os.kill(pid, signal.SIGKILL)

    def queued(self):
        try:
            with open(self.dir + "/queued") as f:
                return [json.loads(x) for x in f]
        except FileNotFoundError:
            return []

    def until(self, what, seconds=8):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if what():
                return
            time.sleep(0.05)
        self.fail("did not happen in time")

    def none_for(self, seconds=1.2):
        time.sleep(seconds)
        self.assertEqual(self.queued(), [])

    # ---- tests

    def test_an_answer_wakes_the_session_once(self):
        self.add("t1")
        self.hook("Stop")
        self.none_for(0.5)
        self.board.act("t1", "step", index=0)                      # a tick alone wakes nobody
        self.none_for()
        self.board.act("t1", "answer", step=1, chosen=["Blue"])
        self.until(self.queued)
        time.sleep(1)
        (args,), = [self.queued()]
        self.assertEqual(args[:3], ["--thread", "s1", "--message"])
        self.assertIn("Task k/t1 (Title t1): answered step 1: Blue", args[3])
        self.assertIn("ftask_handled", args[3])

    def test_answers_close_together_are_told_at_once(self):
        self.env["FTASK_WAKE_QUIET"] = "1"
        self.add("t1")
        self.add("t2")
        self.hook("Stop")
        self.board.act("t1", "answer", step=1, chosen=["Blue"])
        time.sleep(0.4)
        self.board.act("t2", "answer", step=2, approval={"decision": "changed"})
        self.until(self.queued)
        time.sleep(1.5)
        self.assertEqual(len(self.queued()), 1)
        self.assertIn("answered step 1: Blue", self.queued()[0][3])
        self.assertIn("decided step 2: changed", self.queued()[0][3])

    def test_done_does_not_wait_for_more(self):
        self.env["FTASK_WAKE_QUIET"] = "30"
        self.add("t1")
        self.hook("Stop")
        self.board.act("t1", "done")
        self.until(self.queued, 4)

    def test_only_this_sessions_own_tasks_and_only_the_human(self):
        self.add("t1", "s1")
        self.add("t2", "s2")
        self.hook("Stop", "s1")
        self.hook("Stop", "s2")
        self.board.act("t1", "done", by="another-agent")
        self.board.act("t2", "message", text="hello")
        self.until(self.queued)
        time.sleep(1)
        self.assertEqual([q[1] for q in self.queued()], ["s2"])

    def test_a_session_without_a_task_costs_nothing(self):
        for e in ("SessionStart", "UserPromptSubmit", "Stop", "SessionEnd"):
            self.hook(e)
        self.add("t1", kind="notice")
        self.hook("Stop")
        self.assertEqual((self.waiters(), self.board.asked), ([], []))

    def test_one_waiter_which_sleeps_while_a_turn_runs(self):
        self.add("t1")
        for _ in range(4):
            self.hook("Stop")
        self.until(lambda: len(self.waiters()) == 1, 3)
        self.hook("UserPromptSubmit")
        time.sleep(0.5)
        self.assertEqual(len(self.waiters()), 1)
        asked = len(self.board.asked)
        self.board.act("t1", "answer", step=1, chosen=["Blue"])    # during the turn: kept for its end
        self.none_for()
        self.assertEqual(len(self.board.asked), asked)              # it sleeps
        self.hook("Interrupt")
        self.until(self.queued)

    def test_a_turn_that_broke_off_without_a_word(self):
        self.env["FTASK_WAKE_TURN"] = "1"
        self.add("t1")
        self.hook("UserPromptSubmit")
        self.board.act("t1", "done")
        self.none_for(0.6)
        self.until(self.queued)

    def test_the_first_task_of_a_turn_that_breaks_off(self):
        self.env["FTASK_WAKE_TURN"] = "1"
        self.hook("UserPromptSubmit")
        self.add("t1")
        self.add("t2")
        self.assertEqual(len(self.waiters()), 1)
        self.board.act("t1", "done")
        self.until(self.queued)

    def test_a_long_turn_in_which_the_agent_heard_it_itself(self):
        self.env["FTASK_WAKE_QUIET"] = "2"
        self.add("t1")
        self.hook("Stop")
        self.until(lambda: self.board.asked)
        self.board.act("t1", "answer", step=1, chosen=["Blue"])
        time.sleep(0.5)
        self.tool("wait", {"task": "t1", "since": 0}, {"timed_out": False, "cursor": 1})
        self.none_for(3)
        self.assertEqual(self.notes()["tasks"]["t1"]["cursor"], 1)

    def test_a_codex_that_is_too_slow_to_say_it_took_it(self):
        open(self.dir + "/queue-slow", "w").close()
        self.add("t1")
        self.hook("Stop")
        self.board.act("t1", "done")
        self.until(lambda: self.notes()["tasks"]["t1"]["cursor"] == 1, 14)
        time.sleep(1)
        self.assertEqual(len(self.queued()), 2)

    def test_what_the_agent_saw_itself_does_not_wake_it(self):
        self.add("t1")
        self.board.act("t1", "answer", step=1, chosen=["Blue"])
        self.tool("wait", {"task": "k/t1", "since": 0}, {"timed_out": False, "cursor": 1, "events": []})
        self.hook("Stop")
        self.none_for()
        self.board.act("t1", "message", text="and one more thing")
        self.until(self.queued)
        self.assertNotIn("Blue", self.queued()[0][3])

    def test_a_wait_on_a_prefix_moves_only_its_tasks(self):
        self.add("t1", cursor=0)
        self.tool("add", {}, {"id": "t2", "key": "other/t2", "title": "x", "status": "open", "cursor": 0})
        self.tool("wait", {"key_prefix": "k/", "since": 0}, {"timed_out": True, "cursor": 7})
        self.assertEqual({k: v["cursor"] for k, v in self.notes()["tasks"].items()}, {"t1": 7, "t2": 0})

    def test_finished_with_a_task(self):
        self.add("t1")
        self.tool("handled", {"task": "t1"}, {"id": "t1", "key": "k/t1", "title": "x", "status": "open"})
        self.assertIn("t1", self.notes()["tasks"])
        self.tool("handled", {"task": "t1"}, {"id": "t1", "key": "k/t1", "title": "x", "status": "done"})
        self.hook("Stop")
        self.until(lambda: self.notes()["tasks"] == {} and not self.waiters())
        self.assertEqual(self.queued(), [])

    def test_a_reply_is_followed_from_now_on(self):
        self.board.act("t9", "message", text="old")
        self.tool("reply", {"task": "t9"}, {"id": "t9", "key": None, "title": "Old one", "status": "open"})
        self.hook("Stop")
        self.none_for()
        self.board.act("t9", "message", text="new")
        self.until(self.queued)
        self.assertIn("Task t9 (Old one): wrote: new", self.queued()[0][3])

    def test_a_board_that_is_away_is_asked_again(self):
        self.add("t1")
        self.board.status = 503
        self.hook("Stop")
        self.until(lambda: len(self.board.asked) >= 2)
        self.board.act("t1", "done")
        self.board.status = 200
        self.until(self.queued)

    def test_a_refused_key_or_a_redirect_ends_the_waiter(self):
        for status in (401, 302):
            self.board.status = status
            self.add("t1")
            n = len(self.board.asked)
            self.hook("Stop")
            self.until(lambda: len(self.board.asked) > n)
            self.until(lambda: not self.waiters(), 3)
            self.assertEqual(len(self.board.asked), n + 1)

    def test_a_wait_that_may_have_passed_something_over_moves_nothing(self):
        self.add("t1", cursor=3)
        for args in ({"since": 3, "for": "done"}, {}, {"since": 5}):
            self.tool("wait", dict(args, task="t1"), {"timed_out": True, "cursor": 9})
        self.assertEqual(self.notes()["tasks"]["t1"]["cursor"], 3)

    def test_an_answer_to_a_reply_before_the_turn_ends(self):
        self.tool("reply", {"task": "t9"}, {"id": "t9", "key": None, "title": "x", "status": "open"})
        self.board.act("t9", "done")
        self.hook("Stop")
        self.until(self.queued)

    def test_a_message_while_the_agent_finishes_a_closed_task(self):
        self.add("t1")
        self.board.act("t1", "done")
        self.tool("show", {"task": "t1"}, {"id": "t1", "cursor": 1})
        self.board.act("t1", "message", text="wait, also this")
        self.tool("handled", {"task": "t1"}, {"id": "t1", "key": "k/t1", "title": "x", "status": "done"})
        self.hook("Stop")
        self.until(self.queued)
        time.sleep(0.7)
        self.assertEqual(len(self.queued()), 1)
        self.assertIn("also this", self.queued()[0][3])

    def test_the_last_words_on_a_finished_task_are_told_after_the_pause_too(self):
        self.add("t1")
        self.tool("handled", {"task": "t1"}, {"id": "t1", "key": "k/t1", "title": "x", "status": "done"})
        self.board.act("t1", "note")
        self.hook("Stop")
        self.until(self.queued)

    def test_a_board_in_trouble_for_a_moment_does_not_lose_the_task(self):
        self.add("t1")
        self.board.trouble = 1
        self.hook("Stop")
        self.until(lambda: not self.board.trouble)
        self.board.act("t1", "done")
        self.until(self.queued)

    def test_a_helper_agents_turn_leaves_the_waiter_alone(self):
        self.add("t1")
        self.hook("Stop")
        self.hook("UserPromptSubmit", agent_id="helper")
        self.assertEqual(len(self.waiters()), 1)

    def test_gives_up_on_a_codex_that_never_takes_it(self):
        open(self.dir + "/queue-fails", "w").close()
        old, wake.MAX_REFUSALS = wake.MAX_REFUSALS, 2
        self.addCleanup(setattr, wake, "MAX_REFUSALS", old)
        self.add("t1")
        self.board.act("t1", "done")
        with unittest.mock.patch.dict(os.environ, self.env):
            wake.Waiter("s1", 0, 0, "").run()
        with open(self.dir + "/tries") as f:
            self.assertEqual(f.read(), "xx")
        self.assertEqual(self.notes()["tasks"]["t1"]["cursor"], 0)        # the next turn's waiter finds it again

    def test_follows_the_shared_server_when_it_restarts(self):
        def server():
            p = subprocess.Popen(["sleep", "60"])
            self.addCleanup(p.wait)
            self.addCleanup(p.kill)
            with open(self.dir + "/app-server-daemon/daemon.pid", "w") as f:
                json.dump({"pid": p.pid}, f)
            return p
        os.mkdir(self.dir + "/app-server-daemon")
        first = server()
        with unittest.mock.patch.dict(os.environ, dict(self.env, CODEX_HOME=self.dir)):
            w = wake.Waiter("s1", 0, first.pid, wake.started(first.pid))
            first.kill()
            first.wait()
            second = server()
            self.assertTrue(w.codex_is_there())
            self.assertEqual(w.pid, second.pid)
            old, wake.RESTART = wake.RESTART, 0.1
            self.addCleanup(setattr, wake, "RESTART", old)
            second.kill()
            second.wait()
            self.assertFalse(w.codex_is_there())

    def ended(self, codex, home):
        """A waiter of the session whose Codex is `codex`, at the moment the session is said to have ended."""
        self.add("t1")
        env = dict(self.env, CODEX_HOME=home)
        self.kill_all()
        notes = dict(self.notes(), codex=[0, ""])                    # the hook calls of this test have no Codex above them
        with open(self.dir + "/data/wake/s1.json", "w") as f:
            json.dump(notes, f)
        p = subprocess.Popen([sys.executable, SCRIPT, "wait", "s1", "0", str(codex.pid), wake.started(codex.pid)], env=env)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        self.until(lambda: self.board.asked)
        self.hook("SessionEnd", env=env)
        return p

    def fake_server(self):
        p = subprocess.Popen(["sleep", "60"])
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        os.makedirs(self.dir + "/app-server-daemon", exist_ok=True)
        with open(self.dir + "/app-server-daemon/daemon.pid", "w") as f:
            json.dump({"pid": p.pid}, f)
        return p

    def test_ends_with_the_session_and_an_answer_just_then_is_kept(self):
        p = self.ended(self.fake_server(), self.dir)
        self.board.act("t1", "done")
        self.assertEqual(p.wait(9), 0)
        self.assertEqual(self.queued(), [])
        self.hook("Stop")                                           # resumed, and its first turn is over
        self.until(self.queued)

    def test_a_restart_of_the_server_is_not_the_end_of_the_session(self):
        old = self.fake_server()
        p = self.ended(old, self.dir)
        old.kill()
        old.wait()
        self.fake_server()
        self.board.act("t1", "done")
        self.until(self.queued)
        self.assertIsNone(p.poll())
        self.assertNotIn("ended", self.notes())

    def test_the_new_servers_own_notice_is_not_the_end(self):
        self.add("t1")
        for more in ({"codex": [1, "another"]}, {"codex": [0, ""], "adopted": time.time()}):
            with open(self.dir + "/data/wake/s1.json", "w") as f:
                json.dump({"gen": 1, "tasks": {}, **more}, f)
            self.hook("SessionEnd")
            self.assertNotIn("ended", self.notes())

    def test_a_local_board(self):
        with open(self.dir + "/mcp.py", "w") as f:
            f.write("""import json, sys
for line in sys.stdin:
    m = json.loads(line)
    if "id" in m:
        a = m["params"].get("arguments", {})
        if a.get("task") == "hang":
            continue
        print(json.dumps({"jsonrpc": "2.0", "method": "notifications/progress"}))
        print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": {"content": [{"text": json.dumps(a)}]}}), flush=True)
""")
        b = wake.LocalBoard({"command": sys.executable, "args": [self.dir + "/mcp.py"]}, slack=5)
        self.addCleanup(b.close)
        self.assertEqual(b.call("ftask_show", {"task": "t1"}), {"task": "t1"})
        b.slack = 0.3
        with self.assertRaises(OSError):
            b.call("ftask_show", {"task": "hang"})

    def test_a_server_with_another_name_and_no_proxy_for_this_computer(self):
        self.server(name="my-board", url=self.board.url, http_headers={"Authorization": KEY})
        self.env["http_proxy"] = "http://127.0.0.1:9"
        self.env.pop("no_proxy", None)
        self.env.pop("NO_PROXY", None)
        self.hook("PostToolUse", tool_name="mcp__my_board__ftask_add", tool_input={}, tool_response={"content": [
            {"type": "text", "text": json.dumps({"id": "t1", "key": "k", "title": "x", "status": "open", "cursor": 0})}]})
        self.hook("Stop")
        self.board.act("t1", "done")
        self.until(self.queued)

    def test_old_notes_go_when_any_session_starts(self):
        self.add("t1", "old")
        self.add("t1", "new")
        os.utime(self.dir + "/data/wake/old.json", (0, 0))
        self.hook("SessionStart", "another")
        self.assertEqual(sorted(os.listdir(self.dir + "/data/wake")), ["new.json", "new.lock"])

    def test_a_deleted_task_does_not_stop_the_others(self):
        self.add("deleted")
        self.add("t1")
        self.hook("Stop")
        self.board.act("t1", "done")
        self.until(self.queued)
        self.assertEqual(list(self.notes()["tasks"]), ["t1"])

    def test_told_again_when_codex_did_not_take_it(self):
        open(self.dir + "/queue-fails", "w").close()
        self.add("t1")
        self.hook("Stop")
        self.board.act("t1", "done")
        time.sleep(1)
        os.unlink(self.dir + "/queue-fails")
        self.until(self.queued)

    def test_ends_when_codex_is_gone(self):
        self.add("t1")
        fake = subprocess.Popen(["sleep", "60"])
        self.addCleanup(fake.wait)
        self.addCleanup(fake.kill)
        p = subprocess.Popen([sys.executable, SCRIPT, "wait", "s1", "0", str(fake.pid), wake.started(fake.pid)], env=self.env)
        time.sleep(1)
        self.assertIsNone(p.poll())
        fake.kill()
        fake.wait()
        self.board.act("t1", "step")                                # ends the held request, so the test need not wait 25 s
        self.assertEqual(p.wait(5), 0)
        self.assertEqual(self.queued(), [])

    def test_the_key_and_the_conversation_are_never_kept(self):
        self.add("t1")
        self.hook("Stop")
        self.until(lambda: self.board.asked)
        for d, _, names in os.walk(self.dir + "/data"):
            for n in names:
                p = os.path.join(d, n)
                with open(p) as f:
                    self.assertNotIn("ftk_", f.read())
                self.assertEqual(os.stat(os.path.dirname(p)).st_mode & 0o77, 0)
        (pid,) = self.waiters()
        args = subprocess.run(["ps", "-ww", "-o", "args=", "-p", str(pid)], capture_output=True, text=True).stdout
        self.assertNotIn("ftk_", args)
        with open(SCRIPT) as f:
            self.assertNotIn("transcript_path", f.read())

    def test_plain_http_elsewhere_is_refused(self):
        with self.assertRaises(wake.Refused):
            wake.HttpBoard({"url": "http://board.example.com/mcp"})

    def test_switched_off(self):
        env = dict(self.env, FTASK_WAKE="off")
        self.hook("PostToolUse", env=env, tool_name="mcp__ftask__ftask_add", tool_input={}, tool_response={})
        self.assertFalse(os.path.exists(self.dir + "/data"))

    def test_files_agree(self):
        with open(ROOT + "/.codex-plugin/plugin.json") as a, open(ROOT + "/.claude-plugin/plugin.json") as b:
            a, b = json.load(a), json.load(b)
        self.assertEqual((a["name"], a["version"]), (b["name"], b["version"]))
        self.assertTrue(os.path.exists(os.path.join(ROOT, a["hooks"])))


if __name__ == "__main__":
    unittest.main()
