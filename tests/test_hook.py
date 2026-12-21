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


def transcript(*records):
    f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    for r in records:
        f.write(json.dumps(r) + "\n")
    f.close()
    return f.name


USER = {"type": "user", "message": {"content": "do the thing"}}
ADD = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "ftask add --key a/b --title X"}}]}}
OTHER = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]}}


def stop(msg, path=None, active=False):
    return {"hook_event_name": "Stop", "last_assistant_message": msg, "transcript_path": path, "stop_hook_active": active}


class HookTests(unittest.TestCase):
    def setUp(self):
        os.environ.pop("FTASK_ASK_HOOK", None)

    def test_question_without_a_task_is_held_once(self):
        out = hook.decide(stop("Built it. Which colour do you want?", transcript(USER, OTHER)))
        self.assertEqual(out["decision"], "block")
        self.assertIn("ftask add", out["reason"])
        self.assertNotIn("founder", out["reason"].lower())

    def test_question_after_ftask_add_this_turn_passes(self):
        self.assertIsNone(hook.decide(stop("It is on your board. Shall I go on?", transcript(USER, ADD))))

    def test_the_mcp_tools_count_as_the_board(self):
        for name, held in (("mcp__ftask__ftask_add", False), ("mcp__plugin_x_ftask__ftask_reply", False), ("mcp__ftask__ftask_show", True)):
            use = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": name, "input": {"key": "a/b"}}]}}
            self.assertEqual(hook.decide(stop("Shall I go on?", transcript(USER, use))) is not None, held, name)

    def test_ftask_add_in_an_earlier_turn_does_not_count(self):
        out = hook.decide(stop("Should I deploy?", transcript(USER, ADD, USER, OTHER)))
        self.assertEqual(out["decision"], "block")

    def test_never_blocks_twice(self):
        self.assertIsNone(hook.decide(stop("Should I deploy?", active=True)))

    def test_plain_report_passes(self):
        self.assertIsNone(hook.decide(stop("Done: 12 tests pass, committed abc123.")))

    def test_question_inside_code_or_quote_passes(self):
        self.assertIsNone(hook.decide(stop("Result:\n```\nready?\n```\n> what next?\nAll done.")))

    def test_off_switch_and_missing_ftask(self):
        os.environ["FTASK_ASK_HOOK"] = "off"
        self.assertIsNone(hook.decide(stop("Should I deploy?")))
        os.environ.pop("FTASK_ASK_HOOK")
        self.assertIsNone(hook.decide(stop("Should I deploy?"), ftask_installed=False))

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
        cmd = hooks["hooks"]["Stop"][0]["hooks"][0]["command"]
        self.assertIn("${CLAUDE_PLUGIN_ROOT}/hooks/ask_via_board.py", cmd)
        for name in ("ftask-board", "ftask-queue", "ftask-handoff"):
            text = open(os.path.join(ROOT, "skills", name, "SKILL.md")).read()
            self.assertTrue(text.startswith("---\nname: " + name + "\ndescription: "), name)


if __name__ == "__main__":
    unittest.main()
