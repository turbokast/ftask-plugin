import json
import os
import subprocess
import sys
import tempfile
import time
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

    def test_only_a_digit_and_a_time_are_kept_and_the_end_removes_it(self):
        self.turn(bash("ftask add --title 'a private thing'"), say="A private reply?")
        kept = [os.path.join(d, f) for d, _, fs in os.walk(self.data) for f in fs]
        self.assertRegex("|".join(open(f).read() for f in kept), r"^1 \d{10}$")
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

    def typed(self, minutes, sid="s1", digit="0"):
        """A turn in which the human last typed so many minutes ago."""
        self.assertIsNone(self.run_script(event("UserPromptSubmit", sid, prompt="do the thing")))
        hook.write_turn(event("", sid), digit, time.time() - minutes * 60)

    def box(self, **more):
        return self.run_script(event("PreToolUse", tool_name="AskUserQuestion", tool_input={"questions": []}, **more.pop("h", {})), **more)

    def closed(self, h=None, env=None, **got):
        return self.run_script(event("PostToolUse", tool_name="AskUserQuestion", tool_input={}, tool_response={"answers": {}, **got}, **(h or {})), **(env or {}))

    def refused(self, out):
        self.assertIsNotNone(out)
        out = out["hookSpecificOutput"]
        self.assertEqual((out["hookEventName"], out["permissionDecision"]), ("PreToolUse", "deny"))
        self.assertIn("ftask add", out["permissionDecisionReason"])
        return out["permissionDecisionReason"]

    def test_the_question_box_opens_for_somebody_at_the_keyboard(self):
        self.typed(4)
        self.assertIsNone(self.box())
        self.typed(6)
        self.assertIn("may be away", self.refused(self.box()))

    def test_the_box_is_turned_away_once_until_the_board_was_used(self):
        self.typed(6)
        self.refused(self.box())
        self.assertIsNone(self.box())                                  # the board was out of reach: nobody gets stuck
        self.assertIsNone(self.run_script(bash("ftask add --title X")))
        self.refused(self.box())                                       # the next question, still nobody here

    def test_a_box_turned_away_and_no_task_still_holds_the_question_in_chat(self):
        self.typed(6, digit="1")
        self.refused(self.box())
        self.assertIsNotNone(self.run_script(stop("Which one?")))

    def test_an_answered_box_means_somebody_is_here(self):
        self.typed(4)
        self.assertIsNone(self.closed(answers={"Which?": "Blue"}))
        self.assertGreater(hook.read_turn(event(""))[1], time.time() - 60)
        self.assertEqual(hook.read_turn(event(""))[0], "0")

    def test_a_box_nobody_answered_goes_to_the_board(self):
        self.typed(1)
        out = self.closed(afkTimeoutMs=300000)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "PostToolUse")
        self.assertIn("ftask add", out["additionalContext"])
        self.refused(self.box())                                       # and asking again in a box is no use
        # as Claude Code 2.1.358 hands it over when nobody answers
        q = [{"question": "Which colour?", "header": "Colour", "options": [{"label": "Blue", "description": "Calm"}, {"label": "Green", "description": "Fresh"}], "multiSelect": False}]
        self.typed(1)
        self.assertIsNotNone(self.closed(questions=q, answers={}, annotations={}, afkTimeoutMs=60000))
        self.assertIsNone(self.closed(afkTimeoutMs=300000, env={"FTASK_BOX_MINUTES": "off"}))
        self.assertIsNone(self.closed(afkTimeoutMs=300000, h={"permission_mode": "plan"}))

    def test_only_what_a_person_typed_counts_as_typing(self):
        report = "<task-notification>\n<summary>Build finished</summary>\n</task-notification>"
        self.typed(6)
        self.assertIsNone(self.run_script(event("UserPromptSubmit", prompt=report)))
        self.refused(self.box())
        self.assertIsNone(self.run_script(event("UserPromptSubmit", prompt='<cross-session-message from="x">hello</cross-session-message>')))
        self.refused(self.box())
        self.typed(1)
        self.assertIsNone(self.run_script(event("UserPromptSubmit", prompt=report)))
        self.assertIsNone(self.box())
        self.assertIsNone(self.run_script(event("UserPromptSubmit", prompt=report + "The human you work for acted on their ftask board, on a task")))
        self.refused(self.box())                                       # answered on the board a moment ago: that is where they are
        self.assertIsNone(self.run_script(event("UserPromptSubmit", prompt="back again")))
        self.assertIsNone(self.box())

    def test_the_wake_up_still_says_what_the_box_goes_by(self):
        with open(os.path.join(ROOT, "hooks", "wake.py"), encoding="utf-8") as f:
            self.assertIn("The human you work for acted on their ftask board", f.read())

    def test_minutes_can_be_set(self):
        for said, minutes, held in (("0", 0, True), ("off", 600, False), ("15", 14, False), ("15", 16, True), ("nonsense", 4, False), ("", 6, True)):
            self.typed(minutes)
            self.assertEqual(self.box(FTASK_BOX_MINUTES=said) is not None, held, said)

    def test_the_box_is_left_alone_when_planning_or_unknown_or_off(self):
        self.assertIsNone(self.box())                                  # installed in the middle of a turn
        self.typed(6)
        self.assertIsNone(self.box(h={"permission_mode": "plan"}))
        self.assertIsNone(self.box(FTASK_ASK_HOOK="off"))
        self.assertIsNone(self.box(PATH="/nonexistent"))
        with open(hook.turn_file(event("")), "w") as f:
            f.write("0")                                               # left by an older version of the plugin
        self.assertIsNone(self.box())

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
        self.assertEqual(set(hooks["hooks"]), {"SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop", "SessionEnd"})
        self.assertTrue(all(x["onFailure"] == "continue" for g in hooks["hooks"]["PreToolUse"] for x in g["hooks"]))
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
