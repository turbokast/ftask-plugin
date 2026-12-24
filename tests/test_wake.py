import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPT = os.path.join(ROOT, "hooks", "wake.py")
sys.path.insert(0, os.path.join(ROOT, "hooks"))
import wake  # noqa: E402


def install(name, script, folder):
    """A command `name` in this folder that runs the Python script."""
    if os.name != "nt":
        return os.symlink(script, os.path.join(folder, name))
    from pip._vendor.distlib.scripts import ScriptMaker                # an .exe, as pip and pipx make them
    maker = ScriptMaker(None, folder)
    maker.executable, maker.variants = sys.executable, {""}
    maker.make(name + " = run:main")
    with open(os.path.join(folder, "run.py"), "w") as f:
        f.write(f"import runpy, sys\ndef main():\n    sys.argv[0] = {script!r}\n    runpy.run_path({script!r}, run_name='__main__')\n")


def running():
    """The command lines of everything that runs on this computer."""
    cmd = ["ps", "-eo", "args"] if os.name != "nt" else [
        "powershell", "-NoProfile", "-Command", "Get-CimInstance Win32_Process | ForEach-Object { $_.CommandLine }"]
    return subprocess.run(cmd, capture_output=True, text=True, errors="replace").stdout


class WakeTests(unittest.TestCase):
    """The script as Claude Code runs it, against a stand-in `ftask` (fake_ftask.py)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=os.name == "nt")      # a killed hook's files are let go of a little later
        os.mkdir(self.dir + "/bin")
        install("ftask", os.path.join(HERE, "fake_ftask.py"), self.dir + "/bin")
        self.claude = self.start_claude()
        self.env = {**{k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "FTASK"))},
                    "PYTHONPATH": self.dir + "/bin", "PATH": self.dir + "/bin" + os.pathsep + os.environ["PATH"], "FAKE_BOARD": self.dir + "/board.json",
                    "CLAUDE_PLUGIN_DATA": self.dir + "/data", "CLAUDE_CODE_ENTRYPOINT": "cli",
                    "CLAUDE_PROJECT_DIR": "/work/x"}
        self.board = {"tasks": [], "events": [], "unhandled": []}
        self.task("aaaaaa", "p/a")
        self.task("bbbbbb", "p/b")

    def start_claude(self):
        """A process that stands for the session."""
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
        self.addCleanup(lambda: (p.kill(), p.wait()))
        return p

    def save(self):
        with open(self.dir + "/board.tmp", "w") as f:
            json.dump(self.board, f)
        wake.busy(lambda: os.replace(self.dir + "/board.tmp", self.dir + "/board.json"))

    def task(self, tid, key):
        self.board["tasks"].append({"id": tid, "key": key, "title": "Title " + tid, "status": "open"})
        self.save()

    def human(self, tid, kind, at=None, actor="founder", **detail):
        at = at or time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
        self.board["events"].append({"seq": len(self.board["events"]) + 1, "task": tid, "kind": kind, "actor": actor, "at": at, "detail": detail})
        if kind in ("done", "cancelled"):
            next(t for t in self.board["tasks"] if t["id"] == tid)["status"] = kind
        if kind in ("done", "cancelled", "message") and actor == "founder":
            self.board["unhandled"].append(tid)
        self.save()

    def answer(self, tid, chosen, step=1):
        self.human(tid, "answer", step=step, question="Which?", chosen=chosen, other="")

    def start(self, event, *args, sid="s1", claude=None, env=None, **more):
        h = {"hook_event_name": event, "session_id": sid, "cwd": "/work/x", **more}
        p = subprocess.Popen([sys.executable, SCRIPT, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             encoding="utf-8", env={**self.env, "CLAUDE_PID": str((claude or self.claude).pid), **(env or {})})
        p.stdin.write(json.dumps(h))
        p.stdin.close()
        p.stdin = None
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.communicate()))
        return p

    def run_hook(self, *a, **k):
        p = self.start(*a, **k)
        out, err = p.communicate(timeout=20)
        return p.returncode, out, err

    def tool(self, tid, did, cmd):
        """What Claude Code tells the hook about that `ftask add` or `ftask reply`."""
        return {"tool_name": "Bash", "tool_input": {"command": cmd}, "tool_response": {"stdout": did.format(tid) + "\n"}}

    def add(self, tid="aaaaaa", did="created {} [p/x]", cmd="ftask add --title X", keep=False, **k):
        """Claude runs `ftask add`. That starts a wait: returned if `keep`, else stopped, so a test has only its own."""
        p = self.start("PostToolUse", "wait", **self.tool(tid, did, cmd), **k)
        s = wake.Session(os.path.join(self.dir, "data", "sessions", wake.digest(k.get("sid", "s1"))))
        for _ in range(100):
            if os.path.exists(s.at("wait")) and tid in s.tasks():
                if not keep:
                    p.kill()
                    p.wait()
                return p
            time.sleep(0.05)
        self.fail("not remembered")

    def stop(self, **k):
        return self.start("Stop", "wait", **k)

    def ends(self, p, seconds):
        try:
            out, err = p.communicate(timeout=seconds)
        except subprocess.TimeoutExpired:
            self.fail("still waiting")
        self.assertEqual(out, "")
        return p.returncode, err

    def quiet(self, p, seconds=2.5):
        time.sleep(seconds)
        self.assertIsNone(p.poll())

    def test_done_wakes_at_once_with_the_answer(self):
        self.add()
        p = self.stop()
        self.quiet(p)
        self.answer("aaaaaa", ["Blue", "Größe ✓"])
        self.human("aaaaaa", "done")
        t0 = time.time()
        code, text = self.ends(p, 5)
        self.assertLess(time.time() - t0, 3)
        self.assertEqual(code, 2)
        for part in ("aaaaaa", "Which?", "Blue", "marked it done", "ftask show aaaaaa"):
            self.assertIn(part, text)
        self.assertNotIn("founder", text)
        self.assertIn("Größe ✓", text)
        self.assertEqual(self.ends(self.stop(), 5), (0, ""))          # told once; nothing left to wait for

    def test_only_this_sessions_tasks(self):
        self.add("aaaaaa")
        self.add("bbbbbb", sid="s2")
        one, two = self.stop(), self.stop(sid="s2")
        self.human("bbbbbb", "message", text="hello two")
        self.assertIn("hello two", self.ends(two, 5)[1])
        self.quiet(one)

    def test_an_answer_waits_for_the_rest_and_a_tick_wakes_nobody(self):
        self.add()
        p = self.stop()
        self.human("aaaaaa", "step", index=0)
        self.quiet(p)
        self.answer("aaaaaa", ["Red"])
        time.sleep(3)
        self.answer("aaaaaa", ["Blue"])
        self.quiet(p, 4)
        code, text = self.ends(p, 9)
        self.assertEqual((code, "Blue" in text, "Red" in text), (2, True, False))
        self.quiet(self.stop())                                       # the task is open: the wait goes on, but tells nothing twice

    def test_answered_while_claude_was_working(self):
        self.add()
        self.human("aaaaaa", "done")
        self.assertEqual(self.ends(self.stop(), 5)[0], 2)

    def test_already_handled_does_not_wake(self):
        self.add()
        self.human("aaaaaa", "done")
        self.board["unhandled"] = []
        self.save()
        self.assertEqual(self.ends(self.stop(), 5), (0, ""))

    def test_the_humans_setting_to_wake_agents_only_on_done(self):
        self.board["close_only"] = True
        self.add()
        p = self.stop()
        self.answer("aaaaaa", ["Blue"])
        self.quiet(p, 9)
        self.human("aaaaaa", "done")
        self.assertEqual(self.ends(p, 5)[0], 2)

    def test_a_newer_wait_replaces_the_older(self):
        self.add()
        old = self.stop()
        self.quiet(old, 1)
        new = self.stop()
        self.assertEqual(self.ends(old, 5), (0, ""))
        self.human("aaaaaa", "done")
        self.assertEqual(self.ends(new, 5)[0], 2)

    def test_nothing_is_left_running(self):
        self.add()
        killed = self.stop()
        self.quiet(killed, 1)
        self.claude.kill()
        self.claude.wait()
        self.assertEqual(self.ends(killed, 5), (0, ""))
        self.claude = self.start_claude()
        said_bye = self.stop()
        self.quiet(said_bye, 1)
        self.run_hook("SessionEnd")
        self.assertEqual(self.ends(said_bye, 5), (0, ""))
        left = running()
        self.assertIn(sys.executable, left)
        self.assertFalse([x for x in left.splitlines() if os.path.basename(self.dir) in x and "mcp" in x])

    def test_after_clear_the_old_wait_ends_without_a_goodbye(self):
        self.add()
        old = self.stop()
        self.quiet(old, 1)
        self.human("aaaaaa", "step", index=0)
        self.run_hook("SessionStart", sid="s2", source="clear")       # the same process; its SessionEnd was cut off
        self.assertEqual(self.ends(old, 5), (0, ""))
        self.human("aaaaaa", "message", text="for the next one")
        self.assertIn("for the next one", self.run_hook("SessionStart", sid="s3", source="clear")[1])

    def test_closed_session_resumed_or_followed_by_a_new_one(self):
        self.add()
        self.run_hook("SessionEnd")
        self.assertEqual(self.run_hook("SessionStart", sid="s2", source="startup"), (0, "", ""))      # nothing new yet
        self.human("aaaaaa", "message", text="use the dark one")
        self.assertEqual(self.run_hook("SessionStart", sid="s3", source="startup", env={"CLAUDE_PROJECT_DIR": "/else"})[1], "")
        for sid in ("s2", "s3"):                                      # s2 is opened and left again: s3 is told as well
            _, out, _ = self.run_hook("SessionStart", sid=sid, source="startup", cwd="/work/x/sub")
            self.assertIn("use the dark one", json.loads(out)["hookSpecificOutput"]["additionalContext"])
        p = self.stop(sid="s3")                                       # s3 had a turn with it: now it is s3's
        self.quiet(p)
        self.assertEqual(self.run_hook("SessionStart", sid="s4", source="startup", claude=self.start_claude())[1], "")
        self.human("aaaaaa", "done")
        self.assertEqual(self.ends(p, 5)[0], 2)

    def test_resume_wakes_with_what_happened_meanwhile(self):
        self.add()
        self.run_hook("SessionEnd")
        self.human("aaaaaa", "done")
        self.assertEqual(self.ends(self.start("SessionStart", "wait", source="resume"), 5)[0], 2)

    def test_looking_in_elsewhere_first_does_not_take_the_answer(self):
        self.add()
        self.run_hook("SessionEnd")
        self.human("aaaaaa", "done")
        self.assertIn("aaaaaa", self.run_hook("SessionStart", sid="s2", source="startup")[1])
        self.run_hook("SessionEnd", sid="s2")
        self.assertEqual(self.ends(self.start("SessionStart", "wait", source="resume"), 5)[0], 2)

    def test_a_turn_without_a_stop_still_leaves_a_wait(self):
        first = self.add(keep=True)                                            # the first turn is interrupted
        self.human("aaaaaa", "message", text="one")
        self.assertIn("one", self.ends(first, 5)[1])
        second = self.start("UserPromptSubmit", "wait")               # the turn it started runs into a limit
        self.quiet(second, 1)
        self.human("aaaaaa", "message", text="two")
        self.assertIn("two", self.ends(second, 5)[1])

    def test_a_task_closed_elsewhere_does_not_end_the_wait_for_the_others(self):
        self.add("aaaaaa")
        self.add("bbbbbb")
        p = self.stop()
        self.quiet(p, 1.5)
        self.human("aaaaaa", "done", actor="another/agent")
        self.quiet(p, 1.5)
        self.human("aaaaaa", "note", note="thanks")
        self.quiet(p, 1.5)
        self.human("bbbbbb", "done")
        code, text = self.ends(p, 5)
        self.assertEqual((code, "bbbbbb" in text), (2, True))

    def test_the_agents_own_close_is_not_the_humans(self):
        self.add()
        self.answer("aaaaaa", ["Blue"])
        self.human("aaaaaa", "done", actor="x/claude")
        code, text = self.ends(self.stop(), 14)
        self.assertEqual((code, "Blue" in text, "marked it" in text), (2, True, False))

    def test_another_process_on_the_same_session_does_not_close_it(self):
        self.add()
        p = self.stop()
        self.run_hook("SessionEnd", claude=self.start_claude())
        self.quiet(p, 3)

    def test_a_fault_does_not_end_the_wait(self):
        calls = []
        old, wake.RETRY, wake.wait_once = (wake.wait_once, wake.RETRY), 0, lambda s: calls.append(1) or (1 / 0 if len(calls) < 3 else "told")
        self.addCleanup(lambda: (setattr(wake, "wait_once", old[0]), setattr(wake, "RETRY", old[1])))
        self.assertEqual(wake.wait(type("S", (), {"is_open": lambda s: True})()), "told")

    def test_an_open_session_keeps_its_answers(self):
        self.add()
        self.human("aaaaaa", "done")
        self.assertEqual(self.run_hook("SessionStart", sid="s2", source="startup", claude=self.start_claude())[1], "")

    def test_old_ftask_or_a_board_that_is_down_for_a_while(self):
        self.add()
        self.board["no_mcp"] = True
        self.save()
        open(self.dir + "/board.json.down", "w").close()
        p = self.stop()
        self.quiet(p, 1)
        os.unlink(self.dir + "/board.json.down")
        self.human("aaaaaa", "done")
        self.assertEqual(self.ends(p, 20)[0], 2)

    def test_never_in_print_mode_or_switched_off(self):
        self.add()
        self.human("aaaaaa", "done")
        for env in ({"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}, {"CLAUDE_CODE_SESSION_ATTENDED": "0"}, {"FTASK_WAKE": "off"},
                    {"PATH": "/usr/bin:/bin"}, {"CLAUDE_PID": ""}, {"CLAUDE_PLUGIN_DATA": ""}):
            self.assertEqual(self.ends(self.stop(env=env), 5), (0, ""), env)

    def test_nothing_the_human_or_the_agent_wrote_is_kept(self):
        self.add()
        self.answer("aaaaaa", ["Secret"])
        for d, _, files in os.walk(self.dir + "/data"):
            for f in files:
                self.assertRegex(open(os.path.join(d, f)).read(), r"^[0-9a-f \n]*$")
                self.assertNotIn("s1", d[len(self.dir + "/data"):])

    def test_which_tasks_a_command_was_about(self):
        def refs(cmd, out="", name="Bash"):
            return wake.refs_in({"tool_name": name, "tool_input": {"command": cmd}, "tool_response": out})
        self.assertEqual(refs("ftask add --json -", {"stdout": "created aaaaaa [l/1]\nupdated bbbbbb [l/2]"}), ["aaaaaa", "bbbbbb"])
        self.assertEqual(refs("ftask reply p/a 'hi'", {"stdout": "aaaaaa reply sent (task stays open)"}), ["aaaaaa"])
        self.assertEqual(refs("ftask add --key 'p/a' --title X >/dev/null", {"stdout": ""}), ["p/a"])
        self.assertEqual(refs("ftask reply p/a hi > /dev/null", {"stdout": ""}), ["p/a"])
        self.assertEqual(refs('ftask add --key "$K" -q', {"stdout": ""}), [])
        said = {"stdout": "created aaaaaa [p/a]"}
        for cmd in ("ftask add `\n --title X", "ftask add `\r\n --title X", "ftask `\r\n add --title X", "Set-Location C:\\x; ftask add --title X",
                    "& \"C:\\a b\\ftask.exe\" add --title X", "& \"C:\\a b\\ftask.EXE\" add --title X", "'{}' | ftask add --json -"):
            self.assertEqual(refs(cmd, said, "PowerShell"), ["aaaaaa"], cmd)
        self.assertEqual(refs("ftask.exe reply p/a hi", {"stdout": ""}, "PowerShell"), ["p/a"])
        self.assertEqual(refs("ftask show aaaaaa", {"stdout": "created aaaaaa"}), [])
        told = [{"type": "text", "text": '{\n "id": "aaaaaa",\n "key": "p/a"\n}'}]
        self.assertEqual(refs("", told, "mcp__ftask__ftask_add"), ["aaaaaa"])
        self.assertEqual(refs("", json.dumps(told), "mcp__plugin_x__ftask_reply"), ["aaaaaa"])

    def test_old_answers_are_no_news_when_the_agent_first_replies(self):
        self.human("aaaaaa", "answer", at="2020-01-01T00:00:00.000Z", step=1, question="Q", chosen=["Old"])
        self.quiet(self.add(did="{} reply sent", cmd="ftask reply p/a hi", keep=True))
        told = self.add(sid="s2", did="updated {} [p/a]", keep=True)              # but an `add` may not know of them
        self.assertIn("Old", self.ends(told, 12)[1])

    def test_the_line_in_hooks_json_in_every_shell(self):
        """Claude Code gives it to sh, on Windows to Git Bash or else to PowerShell; the plugin's folder may have a space in it."""
        root = os.path.join(self.dir, "a plugin")
        shutil.copytree(os.path.join(ROOT, "hooks"), os.path.join(root, "hooks"), ignore=shutil.ignore_patterns("__pycache__"))
        with open(os.path.join(root, "hooks", "hooks.json")) as f:
            line = json.load(f)["hooks"]["Stop"][1]["hooks"][0]["command"]
        shells = [["sh", "-c"], ["bash", "-c"], ["dash", "-c"]]
        if os.name == "nt":
            shells = [[rf"C:\Program Files\Git\{d}\bash.exe", "-c"] for d in ("bin", r"usr\bin")] + [[p, "-NoProfile", "-NonInteractive", "-Command"] for p in ("powershell", "pwsh")]
        shells = [s for s in shells if shutil.which(s[0])]
        self.assertTrue(shells)
        self.add()
        project = os.path.join(self.dir, "build")
        for i, shell in enumerate(shells):
            with self.subTest(shell=shell[0]):
                cmd = line if shell[1] == "-c" else line.replace("${CLAUDE", "${env:CLAUDE")      # Claude Code does that
                h = {"hook_event_name": "Stop", "session_id": "s1", "cwd": "/work/x"}
                os.mkdir(project)
                p = subprocess.Popen([*shell, cmd], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8",
                                     cwd=project, env={**self.env, "CLAUDE_PID": str(self.claude.pid), "CLAUDE_PLUGIN_ROOT": root.replace("\\", "/")})
                p.stdin.write(json.dumps(h))
                p.stdin.close()
                p.stdin = None
                self.addCleanup(lambda p=p: (p.poll() is None and p.kill(), p.communicate()))
                self.quiet(p, 5)
                holds = "Git\\bin" in shell[0]                         # Git's own starter of bash keeps the folder it was started in
                if not holds:
                    os.rmdir(project)                                 # a wait does not hold the folder Claude was in
                self.human("aaaaaa", "message", text=f"Größe {i} ✓")
                out, err = p.communicate(timeout=30)
                self.assertEqual((p.returncode, out, f"Größe {i} ✓" in err), (2, "", True), err)
                if holds:
                    os.rmdir(project)

    def test_a_long_message_is_cut(self):
        e = {"kind": "message", "detail": {"text": "x" * 50000}}
        self.assertLess(len(wake.tell([([e] * 9, {"id": "aaaaaa", "key": "", "title": "T"})])), 7000)

    def test_bad_input_never_fails_the_session(self):
        r = subprocess.run([sys.executable, SCRIPT, "wait"], input="not json", capture_output=True, text=True, env=self.env)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))


if __name__ == "__main__":
    unittest.main()
