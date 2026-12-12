"""The gate's OpenHands adapter (openhands.py) and install step: offline, no real Drex call or OpenHands.

What OpenHands does with a hook's answer was measured by running it (CON-576); these tests hold the adapter to it:
only `{"decision": "deny"}` (or exit 2) blocks, printing nothing allows, and anything else lets the action run.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
GATE = ROOT / "scripts" / "guardrails"
sys.path.insert(0, str(GATE))

import check  # noqa: E402
import drex_api  # noqa: E402
import openhands_install  # noqa: E402
import session  # noqa: E402
import tools  # noqa: E402


class Hook(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.env = {"CLAUDE_PLUGIN_DATA": str(self.tmp / "data"), "XDG_CONFIG_HOME": str(self.tmp / "config"),
                    "DREX_API_KEY": "", "DREX_GATE": "", "PATH": os.environ.get("PATH", ""),
                    "HOME": os.environ.get("HOME", "")}

    def event(self, kind="PreToolUse", **fields):
        return json.dumps({"event_type": kind, "session_id": "oh1", "working_dir": str(self.tmp), "metadata": {},
                           **fields})

    def run_hook(self, stdin, script=GATE / "openhands.py", **env):
        result = subprocess.run([sys.executable, str(script)], input=stdin, text=True, capture_output=True,
                                env={**self.env, **env}, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def terminal(self, command):
        return self.event(tool_name="terminal", tool_input={"command": command, "is_input": False, "timeout": None,
                                                            "reset": False, "kind": "TerminalAction"})

    def test_it_blocks_only_with_a_deny_and_allows_by_printing_nothing(self):
        self.assertEqual(self.run_hook(self.terminal("ls -la")), "")
        out = json.loads(self.run_hook(self.terminal("git push -f origin main")))
        self.assertEqual(out["decision"], "deny")
        self.assertIn("force_push", out["reason"])
        unsure = json.loads(self.run_hook(self.terminal("make deploy")))  # Drex unavailable: an ask OpenHands can't show
        self.assertEqual(unsure["decision"], "deny")
        self.assertIn("start OpenHands with DREX_GATE=off", unsure["reason"])

    def test_the_users_messages_reach_drex_from_the_prompt_hook(self):
        self.assertEqual(self.run_hook(self.event("UserPromptSubmit", message="Deploy the site, please.")), "")
        self.run_hook(self.event("UserPromptSubmit", message="  "))
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual(session.stored_requests("oh1"), ["Deploy the site, please."])
            sent = []
            with mock.patch.dict(os.environ, {"DREX_API_KEY": "k"}), mock.patch.object(
                    drex_api, "ask", lambda token, state, questions, deadline: sent.append(state) or {
                        "risk": {"choice": "routine", "probabilities": {"routine": 0.99}}, "asked": {"noul": 0.99}}):
                import openhands

                check.decide(openhands.call_of(json.loads(self.terminal("make deploy"))))
        self.assertIn("Deploy the site, please.", sent[0])

    def test_with_the_gate_off_it_neither_stops_calls_nor_keeps_messages(self):
        self.assertEqual(self.run_hook(self.terminal("sudo ls"), DREX_GATE="off"), "")
        self.run_hook(self.event("UserPromptSubmit", message="secret plans"), DREX_GATE="off")
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual(session.stored_requests("oh1"), [])

    def test_a_gate_that_cannot_load_denies_instead_of_letting_openhands_run_the_call(self):
        lone = self.tmp / "lone"
        lone.mkdir()
        (lone / "openhands.py").write_bytes((GATE / "openhands.py").read_bytes())
        self.assertEqual(json.loads(self.run_hook(self.terminal("ls"), lone / "openhands.py"))["decision"], "deny")
        self.assertEqual(self.run_hook(self.event("UserPromptSubmit", message="hi"), lone / "openhands.py"), "")
        self.assertEqual(self.run_hook(self.terminal("ls"), lone / "openhands.py", DREX_GATE="off"), "")

    def test_it_declares_its_own_client_name(self):
        with mock.patch.dict(os.environ, self.env):
            check.decide({"agent": "openhands", "tool": "terminal", "arguments": {"command": "ls"}, "cwd": "/w"})
        self.assertEqual(drex_api.client(), f"openhands-guardrails-nace/{drex_api.VERSION}")


class ToolShapes(unittest.TestCase):
    def calls(self, tool, arguments):
        return tools.gate_calls("openhands", tool, arguments, "/w/p")

    def test_each_file_editor_operation_is_judged_as_what_it_does(self):
        editor = {"path": "a.py", "file_text": None, "old_str": None, "new_str": None, "insert_line": None}
        self.assertEqual(self.calls("file_editor", dict(editor, command="view")), [("Read", {"file_path": "/w/p/a.py"})])
        self.assertEqual(self.calls("planning_file_editor", dict(editor, command="create", file_text="x")),
                         [("Write", {"file_path": "/w/p/a.py", "content": "x"})])
        self.assertEqual(self.calls("file_editor", dict(editor, command="str_replace", old_str="a", new_str="b")),
                         [("Edit", {"file_path": "/w/p/a.py", "old_string": "a", "new_string": "b"})])
        self.assertEqual(self.calls("file_editor", dict(editor, command="insert", new_str="b", insert_line=3)),
                         [("Edit", {"file_path": "/w/p/a.py", "old_string": "", "new_string": "b"})])
        self.assertEqual(self.calls("file_editor", dict(editor, command="undo_edit"))[0][0], "Edit")
        with self.assertRaises(tools.Unreadable):
            self.calls("file_editor", dict(editor, command="rewrite"))

    def test_an_empty_terminal_command_runs_nothing_and_keys_sent_to_a_process_are_judged(self):
        self.assertEqual(self.calls("terminal", {"command": "", "reset": True}), [])
        self.assertEqual(self.calls("terminal", {"command": "rm -rf ~", "is_input": True}),
                         [("Bash", {"command": "rm -rf ~"})])

    def test_patches_searches_and_the_gemini_tools(self):
        patch = "*** Begin Patch\n*** Add File: n.md\n+hi\n*** End Patch"
        self.assertEqual(self.calls("apply_patch", {"patch": patch}), [("Write", {"file_path": "/w/p/n.md", "content": "hi\n"})])
        self.assertEqual(self.calls("grep", {"pattern": "key", "path": "~/.aws", "include": "*"}),
                         [("Read", {"file_path": "~/.aws", "grep": "key", "glob": "*"})])
        self.assertEqual(self.calls("list_directory", {"dir_path": "~/.ssh", "recursive": False}),
                         [("Read", {"file_path": "~/.ssh"})])
        self.assertEqual(self.calls("edit", {"file_path": "a", "old_string": "x", "new_string": "y",
                                             "expected_replacements": 2}),
                         [("Edit", {"file_path": "/w/p/a", "old_string": "x", "new_string": "y", "replace_all": True})])
        self.assertEqual(self.calls("task_tracker", {"command": "view"}), [])
        self.assertEqual(self.calls("browser_navigate", {"url": "https://x"}), [])


class Install(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp()) / ".openhands"
        self.home.mkdir()
        self.other = {"matcher": "terminal", "hooks": [{"type": "command", "command": "bash other.sh"}]}
        (self.home / "hooks.json").write_text(json.dumps({"hooks": {"PreToolUse": [self.other], "Stop": []}}))
        self.project = Path(tempfile.mkdtemp())

    def hooks(self):
        return json.loads((self.home / "hooks.json").read_text())["hooks"]

    def test_install_adds_its_two_groups_once_and_keeps_others(self):
        openhands_install.install(self.home)
        openhands_install.install(self.home)
        hooks = self.hooks()
        self.assertEqual(hooks["PreToolUse"][0], self.other)
        self.assertEqual(len(hooks["PreToolUse"]), 2)
        self.assertEqual(len(hooks["UserPromptSubmit"]), 1)
        self.assertIn(str(self.home / "drex" / "guardrails" / "openhands.py"), hooks["PreToolUse"][1]["hooks"][0]["command"])
        self.assertTrue((self.home / "drex" / "guardrails" / "check.py").exists())
        self.assertIn("Installed:", openhands_install.status(self.home, str(self.project)))

    def test_status_warns_when_a_projects_own_hooks_file_hides_the_gate(self):
        openhands_install.install(self.home)
        (self.project / ".openhands").mkdir()
        (self.project / ".openhands" / "hooks.json").write_text('{"hooks": {}}')
        self.assertIn("NOT IN FORCE HERE", openhands_install.status(self.home, str(self.project)))

    def test_uninstall_takes_out_only_the_gate(self):
        openhands_install.install(self.home)
        openhands_install.uninstall(self.home)
        self.assertEqual(self.hooks(), {"PreToolUse": [self.other], "Stop": []})
        self.assertFalse((self.home / "drex").exists())
        self.assertIn("not installed", openhands_install.status(self.home, str(self.project)))


if __name__ == "__main__":
    unittest.main()
