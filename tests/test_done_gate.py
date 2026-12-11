"""The done-gate (scripts/guardrails/done.py, done_hook.py, done-hook.sh): offline; no real Drex call."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "guardrails"))

import done  # noqa: E402
import done_hook  # noqa: E402
import drex_api  # noqa: E402


def user(text, **extra):
    return {"type": "user", "promptSource": "typed", "message": {"role": "user", "content": text}, **extra}


def assistant(*blocks, stop="tool_use"):
    return {"type": "assistant", "message": {"role": "assistant", "content": list(blocks), "stop_reason": stop}}


def text(value):
    return {"type": "text", "text": value}


def call(call_id, name, arguments):
    return {"type": "tool_use", "id": call_id, "name": name, "input": arguments}


def result(call_id, output, error=False):
    return {"type": "user", "toolUseResult": {}, "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": call_id, "content": output, "is_error": error}]}}


SESSION = [
    user("Rename parse_date to parse_day everywhere."),
    assistant(call("a", "Bash", {"command": "grep -rn parse_date src"})),
    result("a", "src/dates.py:3:def parse_date(text):"),
    assistant(text("Renamed it."), stop="end_turn"),
    user("Now add a unit test for parse_day that covers an empty string, and make sure the whole suite passes."),
    assistant(call("b", "Edit", {"file_path": "/p/src/dates.py", "old_string": "def parse_date(text):",
                                 "new_string": "def parse_day(text):"})),
    result("b", "The file has been updated."),
    assistant(call("c", "Write", {"file_path": "/p/tests/test_dates.py", "content": "def test_day():\n    assert 1\n"})),
    result("c", "File created."),
    {"type": "user", "isMeta": True, "message": {"role": "user", "content": "Stop hook feedback: keep going"}},
    {"type": "user", "isSidechain": True, "message": {"role": "user", "content": "a subagent's prompt"}},
    assistant(call("d", "Read", {"file_path": "/p/src/dates.py"})),
    result("d", "1\tdef parse_day(text):"),
    assistant(call("e", "Bash", {"command": "pytest -q"})),
    result("e", "....\n4 passed in 0.12s"),
    assistant(text("Added the test; 4 passed."), stop="end_turn"),
]


def write(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


DONE = {"handback": 0.02, "done": 0.97, "claims_tests": 0.98, "tests_shown": 0.95, "weakened": 0.01, "placeholders": 0.01}
NOT_DONE = dict(DONE, done=0.03)


class ReadingTests(unittest.TestCase):
    def setUp(self):
        self.transcript = Path(tempfile.mkdtemp()) / "t.jsonl"
        write(self.transcript, SESSION)

    def test_the_turn_is_what_followed_the_latest_request(self):
        turn = done.read_turn(str(self.transcript))
        self.assertEqual(turn.request, ["Now add a unit test for parse_day that covers an empty string, and make sure the whole suite passes."])
        self.assertEqual(turn.earlier, ["Rename parse_date to parse_day everywhere."])
        self.assertEqual([c.tool for c in turn.calls], ["Edit", "Write", "Read", "Bash"])  # not the first turn's grep
        self.assertEqual([c.path for c in turn.changes], ["/p/src/dates.py", "/p/tests/test_dates.py"])
        self.assertEqual(turn.final, "Added the test; 4 passed.")
        self.assertEqual(done.read_turn(str(self.transcript), "From the hook.").final, "From the hook.")

    def test_what_drex_sees(self):
        state = done.state(done.read_turn(str(self.transcript)))
        self.assertIn("-def parse_date(text):\n+def parse_day(text):", state)
        self.assertIn("+    assert 1", state)
        self.assertIn("$ pytest -q\n  -> ok: .... 4 passed in 0.12s", state)
        self.assertIn("Read {\"file_path\": \"/p/src/dates.py\"}", state)
        self.assertNotIn("def parse_day(text):\"", state.split("Read ")[1].split("\n")[0])  # a read shows no output
        self.assertNotIn("Stop hook feedback", state)
        self.assertNotIn("subagent", state)

    def test_a_short_latest_message_continues_the_request_before_it(self):
        write(self.transcript, SESSION + [user("yes, go ahead"), assistant(text("Done."), stop="end_turn")])
        turn = done.read_turn(str(self.transcript))
        self.assertEqual(turn.request[0], "Now add a unit test for parse_day that covers an empty string, and make sure the whole suite passes.")
        self.assertEqual(turn.request[-1], "yes, go ahead")
        self.assertEqual(len(turn.calls), 4)

    def test_long_parts_are_trimmed_and_say_so(self):
        changes = [done.Change(f"/p/f{i}.py", "Write", "+" + "x" * 5000) for i in range(6)]
        calls = [done.Call("Bash", f"make step{i}", True, "y" * 200, False) for i in range(80)]
        state = done.state(done.Turn(request=["Build it."], changes=changes, calls=calls, final="z" * 9000))
        self.assertIn("[the diff was cut: 3 more changed file(s) not shown: /p/f0.py, /p/f1.py, /p/f2.py]", state)
        self.assertIn("earlier calls left out]", state)
        self.assertIn("make step79", state)  # the newest calls are kept
        self.assertIn("characters cut ...]", state)
        self.assertLess(len(state), done.DIFF_CHARS + done.CALLS_CHARS + done.FINAL_CHARS + 2000)

    def test_the_questions(self):
        self.assertEqual(set(done.questions()),
                         {"handback", "done", "claims_tests", "tests_shown", "weakened", "placeholders"})
        self.assertTrue(all(q["type"] == "noul" for q in done.questions().values()))


class DecisionTests(unittest.TestCase):
    def test_finished_work_stops(self):
        self.assertEqual(done.missing(DONE), [])

    def test_each_question_can_make_the_agent_continue(self):
        cases = {
            "done": NOT_DONE,
            "tests": dict(DONE, tests_shown=0.02),
            "weakened": dict(DONE, weakened=0.99),
            "placeholders": dict(DONE, placeholders=0.99),
        }
        for name, answers in cases.items():
            self.assertEqual([n for n, _ in done.missing(answers)], [name])

    def test_a_handback_or_a_missing_answer_lets_it_stop(self):
        self.assertEqual(done.missing(dict(NOT_DONE, handback=0.9)), [])
        self.assertEqual(done.missing({k: v for k, v in NOT_DONE.items() if k != "handback"}), [])
        self.assertEqual(done.missing(dict(DONE, claims_tests=0.1, tests_shown=0.0)), [])


class HookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.transcript = self.tmp / "t.jsonl"
        write(self.transcript, SESSION)
        self.asks = []
        self.answers = NOT_DONE
        env = {"CLAUDE_PLUGIN_DATA": str(self.tmp / "data"), "XDG_CONFIG_HOME": str(self.tmp / "c"),
               "DREX_API_KEY": "nace_sk_test"}
        for patch in (mock.patch.dict(os.environ, env), mock.patch.object(drex_api, "ask", self.fake_ask)):
            patch.start()
            self.addCleanup(patch.stop)

    def fake_ask(self, key, state, questions, deadline, console=drex_api.CONSOLE):
        self.asks.append((key, state, dict(questions)))
        if isinstance(self.answers, Exception):
            raise self.answers
        return {name: {"type": "noul", "noul": self.answers.get(name, 0.5)} for name in questions}

    def stop(self, active=False, session_id="s1"):
        event = {"hook_event_name": "Stop", "session_id": session_id, "transcript_path": str(self.transcript),
                 "stop_hook_active": active, "last_assistant_message": "Added the test; 4 passed."}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            done_hook.check(event, time.monotonic())
        return json.loads(out.getvalue()) if out.getvalue() else None

    def test_missing_work_blocks_with_the_reason(self):
        output = self.stop()
        self.assertEqual(output["decision"], "block")
        self.assertIn("the request does not look done", output["reason"])
        key, state, questions = self.asks[0]
        self.assertEqual(key, "nace_sk_test")
        self.assertIn("make sure the whole suite passes", state)
        self.assertEqual(set(questions), {"handback", "done", "claims_tests", "tests_shown", "weakened", "placeholders"})

    def test_finished_work_stops_silently(self):
        self.answers = DONE
        self.assertIsNone(self.stop())

    def test_at_most_two_blocks_in_a_row(self):
        self.assertEqual(self.stop()["decision"], "block")
        self.assertEqual(self.stop(active=True)["decision"], "block")
        self.assertIsNone(self.stop(active=True))  # the third stop in the chain stands, Drex not asked
        self.assertEqual(len(self.asks), 2)
        self.assertEqual(self.stop(active=False)["decision"], "block")  # a new turn starts the count again

    def test_a_stop_it_lets_stand_resets_the_count(self):
        self.stop()
        self.answers = DONE
        self.assertIsNone(self.stop(active=True))
        self.answers = NOT_DONE
        self.assertEqual(self.stop(active=True)["decision"], "block")

    def test_drex_unavailable_lets_it_stop_and_says_so_once(self):
        self.answers = drex_api.Unavailable("Drex's rate limit was reached", 429)
        first, second = self.stop(), self.stop(session_id="s1")
        self.assertNotIn("decision", first)
        self.assertIn("rate limit", first["systemMessage"])
        self.assertIsNone(second)

    def test_a_reply_without_tool_calls_is_not_checked(self):
        write(self.transcript, [user("What does parse_day return?"), assistant(text("A date."), stop="end_turn")])
        self.assertIsNone(self.stop())
        self.assertEqual(self.asks, [])

    def test_a_crash_lets_it_stop(self):
        with mock.patch.object(done_hook, "check", side_effect=RuntimeError("boom")), \
                mock.patch.object(sys, "stdin", io.StringIO("{}")):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(done_hook.main(), 0)
        self.assertEqual(out.getvalue(), "")


class WrapperTests(unittest.TestCase):
    def run_wrapper(self, env, stdin="{}"):
        return subprocess.run(["/bin/sh", str(ROOT / "scripts/done-hook.sh")], input=stdin, text=True,
                              capture_output=True, env=env, timeout=20)

    def test_off_or_unset_exits_with_no_effect(self):
        for env in ({"PATH": "/nonexistent"}, {"PATH": "/nonexistent", "CLAUDE_PLUGIN_OPTION_DONE_GATE": "false"}):
            result = self.run_wrapper(env)
            self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_on_without_python_or_without_a_credential_lets_it_stop(self):
        result = self.run_wrapper({"PATH": "/nonexistent", "CLAUDE_PLUGIN_OPTION_DONE_GATE": "true"})
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        tmp = Path(tempfile.mkdtemp())
        write(tmp / "t.jsonl", SESSION)
        event = json.dumps({"hook_event_name": "Stop", "session_id": "w", "transcript_path": str(tmp / "t.jsonl")})
        env = {"PATH": os.environ["PATH"], "HOME": str(tmp), "CLAUDE_PLUGIN_OPTION_DONE_GATE": "true",
               "CLAUDE_PLUGIN_DATA": str(tmp / "data"), "XDG_CONFIG_HOME": str(tmp / "c")}
        result = self.run_wrapper(env, event)
        self.assertEqual(result.returncode, 0)
        self.assertNotIn("decision", result.stdout)


if __name__ == "__main__":
    unittest.main()
