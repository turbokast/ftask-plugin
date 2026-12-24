"""directory/ is the edition for Claude's plugin directory, which takes only written instructions from an organisation that is not Verified.
These are the rules its form printed on 24 December 2026, as far as a program here can check them."""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
D = ROOT / "directory"
FILES = sorted(p for p in D.rglob("*") if p.is_file())
WORDS = [p for p in FILES if p.suffix != ".png"]


class DirectoryTests(unittest.TestCase):
    def test_only_instructions_and_pictures(self):
        for p in FILES:
            self.assertTrue(p.suffix in (".md", ".json", ".png") or p.name == "LICENSE", p)
            self.assertNotIn(p.name.lower(), ("claude.md", "agents.md", "claude.local.md", "hooks.json", ".mcp.json", ".lsp.json", "monitors.json"))
        self.assertEqual({p.relative_to(D).parts[0] for p in FILES}, {".claude-plugin", "skills", "README.md", "LICENSE"})
        self.assertLess(sum(p.stat().st_size for p in WORDS), 500 * 1024)

    def test_the_manifest_starts_nothing(self):
        m = json.loads((D / ".claude-plugin/plugin.json").read_text())
        self.assertFalse(set(m) & {"hooks", "mcpServers", "lspServers", "userConfig", "monitors", "settings", "commands", "agents"})
        self.assertTrue((D / m["icon"]).is_file())
        self.assertEqual({p.name for p in (D / ".claude-plugin").iterdir()}, {"plugin.json", "icon.png"})

    def test_no_line_that_the_check_refuses(self):
        for p in WORDS:
            t = p.read_text(encoding="utf-8")
            self.assertFalse(t.startswith("#!"), p)
            self.assertNotIn("\0", t)
            for bad in (r"!`", r"^\s*!", r"(?<!`)@\w", r"\$\{?[A-Za-z_]", r"\$\(", r"\b(pip|pipx|npm|npx|uvx?|brew|curl|bunx?)\s+(install|run|add|-)", r"\b(bash|sh|python3?|node)\s+\S+\.(sh|py|js)\b", r"~/", r"allowed-tools", r"notify-cmd"):
                self.assertIsNone(re.search(bad, t, re.M), f"{p.name}: {bad}: {re.search(bad, t, re.M)}")

    def test_it_promises_nothing_that_only_the_full_plugin_does(self):
        for p in (D / "skills").rglob("*.md"):
            for bad in ("Stop hook", "FTASK_WAKE", "FTASK_ASK_HOOK", "mcp__plugin_ftask", "/plugin configure", "This plugin"):
                self.assertNotIn(bad, p.read_text(), p)

    def test_links_between_its_pages_work(self):
        for p in D.rglob("*.md"):
            for to in re.findall(r"\]\((?!https?:)([^)#]+)\)", p.read_text()):
                self.assertTrue((p.parent / to).is_file(), f"{p}: {to}")


if __name__ == "__main__":
    unittest.main()
