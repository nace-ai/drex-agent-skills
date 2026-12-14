"""The tree the Claude plugin directory reads: the plugin works from it, and it holds nothing the directory refuses."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import claude_directory  # noqa: E402

# The directory reads text files only up to 256 KiB and refuses a version with a larger one.
TEXT_LIMIT = 256 * 1024


class ClaudeDirectoryTreeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.temp.name) / "tree"
        cls.written = claude_directory.build(cls.out)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_holds_the_plugin_and_nothing_from_the_rest_of_the_repository(self):
        tops = {name.split("/", 1)[0] for name in self.written}
        self.assertEqual(tops, {".claude-plugin", "LICENSE", "README.md", "commands", "hooks", "scripts", "skills"})
        self.assertEqual(
            (self.out / ".claude-plugin/plugin.json").read_bytes(), (ROOT / ".claude-plugin/plugin.json").read_bytes()
        )
        self.assertEqual((self.out / ".claude-plugin/icon.png").read_bytes(), (ROOT / "assets/icon.png").read_bytes())
        for skill in ("drex-for-harness", "drexify"):
            self.assertIn(f"skills/{skill}/SKILL.md", self.written)
        # Other agents' adapters are not part of the Claude plugin.
        for adapter in ("codex.py", "codex_install.py", "openhands.py", "openhands_install.py", "codex-gate.sh"):
            self.assertNotIn(f"scripts/guardrails/{adapter}", self.written)
        self.assertFalse([name for name in self.written if "__pycache__" in name or name.endswith(".pyc")])

    def test_every_text_file_fits_what_the_directory_reads(self):
        for name in self.written:
            if name.endswith(".png"):
                continue
            with self.subTest(name=name):
                data = (self.out / name).read_bytes()
                self.assertLessEqual(len(data), TEXT_LIMIT)
                data.decode("utf-8")

    def test_every_script_the_plugin_names_is_in_the_tree(self):
        hooks = (self.out / "hooks/hooks.json").read_text()
        commands = "".join(path.read_text() for path in (self.out / "commands").glob("*.md"))
        named = set(claude_directory.PLUGIN_ROOT_PATH.findall(hooks + commands))
        self.assertTrue(named)
        self.assertLessEqual(named, set(self.written))
        self.assertIn("scripts/drex.py", self.written)

    def test_every_shipped_module_imports_from_the_tree_alone(self):
        for name in self.written:
            if not name.endswith(".py"):
                continue
            path = self.out / name
            with self.subTest(name=name):
                # -I: no user site-packages and no current directory, so only the tree can satisfy an import.
                result = subprocess.run(
                    [sys.executable, "-I", "-c", "import sys; sys.path.insert(0, sys.argv[1]); import " + path.stem,
                     str(path.parent)],
                    capture_output=True, text=True, timeout=30, cwd=self.temp.name,
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_the_session_hook_runs_from_the_tree(self):
        env = {"PATH": os.environ.get("PATH", ""), "CLAUDE_PLUGIN_OPTION_MAKE_DEFAULT": "true"}
        result = subprocess.run(
            ["sh", str(self.out / "scripts/session-context.sh"), "SessionStart"],
            capture_output=True, text=True, env=env, timeout=5,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("make_default=true", json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"])

    def test_refuses_to_write_over_files(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / "stale.md").write_text("x")
            with self.assertRaises(SystemExit):
                claude_directory.build(Path(temp))


if __name__ == "__main__":
    unittest.main()
