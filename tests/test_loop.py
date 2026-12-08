import json
import tempfile
import threading
import unittest
from pathlib import Path

from agent import loop
from agent.providers._http import APIError
from tests.helpers import FakeSandbox, Scripted, call


def read_trace(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]


class LoopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.sb = FakeSandbox(self.root / "ws").start()
        self.trace = self.root / "trace.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def run_loop(self, provider, **kw):
        kw.setdefault("verbose", False)
        return loop.run(provider, "sys", "task", self.sb, self.trace, **kw)

    def test_tools_run_and_trace_has_meta_steps_summary(self):
        p = Scripted([
            {"text": "looking", "thinking": "plan: list files", "calls": [call("bash", command="ls")]},
            {"calls": [call("write_file", path="/work/out/a.txt", content="שלום\n")]},
            {"calls": [call("read_file", path="out/a.txt")]},
            {"text": "done"},
        ])
        out = self.run_loop(p, meta={"run_id": "r1"})
        self.assertEqual(out["turns"], 4)
        self.assertEqual(self.sb.commands, ["ls"])
        self.assertEqual((self.sb.workspace / "out" / "a.txt").read_text(encoding="utf-8"), "שלום\n")
        rows = read_trace(self.trace)
        self.assertEqual(rows[0]["type"], "meta")
        self.assertEqual(rows[0]["run_id"], "r1")
        self.assertEqual(rows[-1]["type"], "summary")
        steps = [r for r in rows if r["type"] == "step"]
        self.assertEqual(len(steps), 4)
        self.assertEqual(steps[0]["thinking"], "plan: list files")
        self.assertIn("ran: ls", steps[0]["tool_results"][0]["content"])
        self.assertEqual(steps[2]["tool_results"][0]["content"], "שלום\n")
        self.assertEqual(rows[-1]["files_after"][0]["path"], "out/a.txt")

    def test_bad_calls_become_tool_errors_not_crashes(self):
        p = Scripted([
            {"calls": [call("bash")]},                                  # missing argument
            {"calls": [call("teleport", where="moon")]},                # unknown tool
            {"calls": [call("read_file", path="missing.txt")]},         # sandbox error
            {"text": "giving up"},
        ])
        self.run_loop(p)
        results = [r["tool_results"][0] for r in read_trace(self.trace) if r["type"] == "step" and r["tool_results"]]
        self.assertTrue(all(r["is_error"] for r in results))
        self.assertIn("needs the argument", results[0]["content"])
        self.assertIn("not available", results[1]["content"])
        self.assertIn("No such file", results[2]["content"])

    def test_harness_tool_list_is_enforced(self):
        p = Scripted([{"calls": [call("write_file", path="x", content="y")]}, {"text": "ok"}])
        self.run_loop(p, harness={"tools": ["bash"]})
        self.assertEqual(p.seen[0]["tools"], ["bash"])
        self.assertFalse((self.sb.workspace / "x").exists())

    def test_provider_error_ends_run_and_is_recorded(self):
        p = Scripted([{"calls": [call("bash", command="ls")]}, APIError(401, '{"error": {"message": "bad key"}}')])
        out = self.run_loop(p)
        self.assertIn("401", out["error"])
        self.assertEqual(out["turns"], 2)
        self.assertIn("error", read_trace(self.trace)[-2])

    def test_stop_event_before_first_turn(self):
        ev = threading.Event()
        ev.set()
        out = self.run_loop(Scripted([]), stop_event=ev)
        self.assertEqual((out["turns"], out["stopped"]), (0, "stopped"))

    def test_token_limit_stops(self):
        p = Scripted([{"calls": [call("bash", command="ls")], "usage": {"in": 900, "out": 200}}] * 5)
        out = self.run_loop(p, limits={"max_tokens": 1000})
        self.assertEqual((out["turns"], out["stopped"]), (1, "limit:tokens"))

    def test_disk_limit_stops(self):
        p = Scripted([{"calls": [call("write_file", path="big.txt", content="x" * 5000)]}] * 5)
        out = self.run_loop(p, limits={"max_workspace_mb": 0.001})
        self.assertEqual(out["stopped"], "limit:disk")
        self.assertEqual(out["turns"], 1)

    def test_on_step_gets_text_calls_and_thinking(self):
        seen = []
        p = Scripted([{"text": "hi", "thinking": "hmm", "calls": [call("bash", command="ls")]}, {"text": "bye"}])
        self.run_loop(p, on_step=lambda *a: seen.append(a))
        self.assertEqual(seen[0][3]["thinking"], "hmm")
        self.assertEqual(seen[0][3]["calls"][0]["name"], "bash")

    def test_score_recorded_each_turn(self):
        p = Scripted([{"calls": [call("write_file", path="a", content="1")]}, {"text": "done"}])
        out = self.run_loop(p, check=lambda ws: 1.0 if (Path(ws) / "a").exists() else 0.0)
        self.assertEqual(out["score"], 1.0)
        self.assertEqual(read_trace(self.trace)[0]["initial_score"], 0.0)


class ViewPolicyTests(unittest.TestCase):
    def history(self, n_tools):
        msgs = [{"role": "user", "content": "task"}]
        for i in range(n_tools):
            msgs.append({"role": "assistant", "text": f"t{i}", "tool_calls": [], "native": None})
            msgs.append({"role": "tool", "results": [{"id": str(i), "name": "bash", "content": "x" * 50, "is_error": False}]})
        msgs.append({"role": "assistant", "text": "last", "tool_calls": [], "native": None})
        return msgs

    def test_keep_returns_history_unchanged(self):
        msgs = self.history(3)
        self.assertIs(loop._view(msgs, {"mode": "keep"}), msgs)
        self.assertIs(loop._view(msgs, None), msgs)

    def test_truncate_shrinks_old_results_and_marks_later_turns(self):
        msgs = self.history(4)
        view = loop._view(msgs, {"mode": "truncate", "keep_last": 1})
        tool_msgs = [m for m in view if m["role"] == "tool"]
        self.assertTrue(all("older output removed" in m["results"][0]["content"] for m in tool_msgs[:3]))
        self.assertEqual(tool_msgs[3]["results"][0]["content"], "x" * 50)
        first_edit = view.index(tool_msgs[0])
        for i, m in enumerate(view):
            if m["role"] == "assistant":
                self.assertEqual(bool(m.get("strip_thinking")), i > first_edit, i)
        self.assertNotIn("strip_thinking", msgs[1])  # the real history is never modified

    def test_clip_notes_hidden_length(self):
        self.assertEqual(loop._clip("abc", 5), "abc")
        self.assertIn("7 more characters", loop._clip("x" * 12, 5))


if __name__ == "__main__":
    unittest.main()
