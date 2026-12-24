import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "hooks"))
import ask_via_board as hook  # noqa: E402


def event(name, sid="s1", **more):
    return {"hook_event_name": name, "session_id": sid, "transcript_path": "/nonexistent/never-opened.jsonl", **more}


def bash(command):
    return event("PostToolUse", tool_name="Bash", tool_input={"command": command})


def stop(msg, active=False, sid="s1"):
    return event("Stop", sid, last_assistant_message=msg, stop_hook_active=active)


class HookTests(unittest.TestCase):
    def setUp(self):
        os.environ.pop("FTASK_ASK_HOOK", None)
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.bin = os.path.join(self.dir.name, "bin")                  # a stand-in `ftask`, so the script sees it installed
        os.mkdir(self.bin)
        stand_in = os.path.join(self.bin, "ftask.cmd" if os.name == "nt" else "ftask")
        with open(stand_in, "w") as f:
            f.write("" if os.name == "nt" else "#!/bin/sh\n")
        os.chmod(stand_in, 0o755)
        self.data = os.path.join(self.dir.name, "data")
        os.environ["CLAUDE_PLUGIN_DATA"] = self.data
        self.addCleanup(os.environ.pop, "CLAUDE_PLUGIN_DATA", None)

    def run_script(self, h, **env):
        """One hook call as Claude Code makes it: the script, the event on stdin."""
        r = subprocess.run([sys.executable, os.path.join(ROOT, "hooks", "ask_via_board.py")], input=json.dumps(h), text=True,
                           capture_output=True, env={**os.environ, "PATH": self.bin + os.pathsep + os.environ["PATH"], **env})
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return json.loads(r.stdout) if r.stdout else None

    def turn(self, *events, say="Shall I go on?"):
        """A whole turn through the script; what the Stop hook answered."""
        self.assertIsNone(self.run_script(event("UserPromptSubmit", prompt="do the thing")))
        for h in events:
            self.assertIsNone(self.run_script(h))
        return self.run_script(stop(say))

    def test_question_without_a_task_is_held_once(self):
        out = self.turn(bash("ls"), say="Built it. Which colour do you want?")
        self.assertEqual(out["decision"], "block")
        self.assertIn("ftask add", out["reason"])
        self.assertNotIn("founder", out["reason"].lower())
        self.assertIsNone(self.run_script(stop("Which colour do you want?", active=True)))

    def test_question_after_ftask_add_or_reply_this_turn_passes(self):
        self.assertIsNone(self.turn(bash("cd x && ftask add --key a/b --title X"), bash("ls")))
        self.assertIsNone(self.turn(bash("ftask reply a/b 'on it'")))
        self.assertIsNotNone(self.turn(bash("ftask show a/b")))

    def test_the_mcp_tools_count_as_the_board(self):
        for name, held in (("mcp__ftask__ftask_add", False), ("mcp__plugin_x_ftask__ftask_reply", False), ("mcp__ftask__ftask_show", True)):
            out = self.turn(event("PostToolUse", tool_name=name, tool_input={"key": "a/b"}))
            self.assertEqual(out is not None, held, name)

    def test_ftask_add_in_an_earlier_turn_does_not_count(self):
        self.assertIsNone(self.turn(bash("ftask add --key a/b --title X")))
        self.assertEqual(self.turn(bash("ls"))["decision"], "block")

    def test_sessions_do_not_mix(self):
        self.run_script(event("UserPromptSubmit", "s2"))
        self.turn(bash("ftask add --key a/b --title X"))
        self.assertIsNotNone(self.run_script(stop("Shall I go on?", sid="s2")))

    def test_unknown_turn_goes_through(self):
        self.assertIsNone(self.run_script(stop("Should I deploy?")))
        self.assertIsNone(self.run_script(stop("Should I deploy?"), CLAUDE_PLUGIN_DATA=""))
        self.assertIsNone(self.run_script(event("UserPromptSubmit"), CLAUDE_PLUGIN_DATA="/proc/nope"))

    def test_only_a_0_or_1_is_kept_and_the_end_removes_it(self):
        self.turn(bash("ftask add --title 'a private thing'"), say="A private reply?")
        kept = [os.path.join(d, f) for d, _, fs in os.walk(self.data) for f in fs]
        self.assertEqual([open(f).read() for f in kept], ["1"])
        self.assertNotIn("s1", os.path.basename(kept[0]))
        self.run_script(event("SessionEnd"))
        self.assertEqual(os.listdir(os.path.dirname(kept[0])), [])

    def test_left_over_files_go_after_a_week(self):
        self.run_script(event("UserPromptSubmit", "old"))
        turns = os.path.join(self.data, "turns")
        os.utime(os.path.join(turns, os.listdir(turns)[0]), (1, 1))
        self.run_script(event("UserPromptSubmit"))
        self.assertEqual(len(os.listdir(turns)), 1)

    def test_the_conversation_file_is_never_opened(self):
        self.assertNotIn("transcript", open(hook.__file__).read())

    def test_never_blocks_twice(self):
        hook.new_turn(event("UserPromptSubmit"))
        self.assertIsNone(hook.decide(stop("Should I deploy?", active=True)))

    def test_plain_report_passes(self):
        hook.new_turn(event("UserPromptSubmit"))
        self.assertIsNone(hook.decide(stop("Done: 12 tests pass, committed abc123.")))

    def test_question_inside_code_or_quote_passes(self):
        hook.new_turn(event("UserPromptSubmit"))
        self.assertIsNone(hook.decide(stop("Result:\n```\nready?\n```\n> what next?\nAll done.")))

    def test_off_switch_or_no_ftask_does_nothing_at_all(self):
        self.assertIsNotNone(self.turn())
        for env in ({"FTASK_ASK_HOOK": "off", "CLAUDE_PLUGIN_DATA": self.data + "2"}, {"PATH": "/nonexistent", "CLAUDE_PLUGIN_DATA": self.data + "2"}):
            self.assertIsNone(self.run_script(event("UserPromptSubmit"), **env))
            self.assertIsNone(self.run_script(stop("Should I deploy?"), **env))
            self.assertFalse(os.path.exists(self.data + "2"))
        self.assertIsNone(self.run_script(stop("Should I deploy?"), FTASK_ASK_HOOK="off"))

    def test_other_ways_to_write_the_command(self):
        for cmd in ("ftask --db /tmp/x.db add --title X", "ftask \\\n  add --title X", "/home/user/.local/bin/ftask add --title X",
                    "echo '{}' | ftask add --json -", "ftask `\r\n  add --title X", "& \"C:\\a b\\ftask.exe\" add --title X"):
            self.assertIsNone(self.turn(bash(cmd)), cmd)

    def test_what_counts_as_asking(self):
        hook.new_turn(event("UserPromptSubmit"))
        for text in ("Which one, A or B? Reply here.", "Ready for launch? (yes/no)", "**What next?**", "If you'd like, I can deploy it.",
                     "Built.\nRun `npm start` to see it.", "Let me know.", "Please confirm the price."):
            self.assertIsNotNone(hook.decide(stop(text)), text)
        for text in ("Done. You can run `npm test` any time.", "Fixed the parser, which used to type `int` wrongly.",
                     'The button now says "Tell me more".', "Nothing is needed. If you'd like more, it is in the README."):
            self.assertIsNone(hook.decide(stop(text)), text)

    def test_script_never_fails_on_bad_input(self):
        r = subprocess.run([sys.executable, os.path.join(ROOT, "hooks", "ask_via_board.py")], input="not json",
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout, "")


class ManifestTests(unittest.TestCase):
    def test_manifests_and_skills(self):
        plugin = json.load(open(os.path.join(ROOT, ".claude-plugin", "plugin.json")))
        market = json.load(open(os.path.join(ROOT, ".claude-plugin", "marketplace.json")))
        self.assertEqual(market["plugins"][0]["name"], plugin["name"])
        hooks = json.load(open(os.path.join(ROOT, "hooks", "hooks.json")))
        self.assertEqual(set(hooks["hooks"]), {"SessionStart", "UserPromptSubmit", "PostToolUse", "Stop", "SessionEnd"})
        for groups in hooks["hooks"].values():
            for x in (x for g in groups for x in g["hooks"]):
                self.assertRegex(x["command"], r'^\. "\$\{CLAUDE_PLUGIN_ROOT\}/hooks/(ask|wake|wait)\.ps1"; exit \$LASTEXITCODE$')
                self.assertEqual("/wait.ps1" in x["command"], x.get("asyncRewake", False))     # only the wait runs behind
                self.assertLess(x["timeout"] * 1000, 2 ** 31)                                      # a longer timer fires at once
        for name in ("ftask-board", "ftask-queue", "ftask-handoff"):
            text = open(os.path.join(ROOT, "skills", name, "SKILL.md")).read()
            self.assertTrue(text.startswith("---\nname: " + name + "\ndescription: "), name)


if __name__ == "__main__":
    unittest.main()
