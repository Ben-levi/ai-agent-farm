"""Report loading, statistics, judge helpers, calibration, harness validation and the publish safety check."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import harness
from analyze import calibrate, judge, stats, view
from farm import publish


def write_trace(path, meta, steps, summary=None, tail=""):
    lines = [json.dumps({"type": "meta", **meta})] + [json.dumps({"type": "step", **s}) for s in steps]
    if summary is not None:
        lines.append(json.dumps({"type": "summary", **summary}))
    path.write_text("\n".join(lines) + "\n" + tail, encoding="utf-8")


def step(turn, cmd, result, score=0.0, thinking=""):
    return {"turn": turn, "reply": {"content": [{"type": "text", "text": "ok"}]}, "thinking": thinking,
            "tool_calls": [{"id": f"t{turn}", "name": "bash", "input": {"command": cmd}}],
            "tool_results": [{"id": f"t{turn}", "name": "bash", "content": result, "is_error": False}],
            "usage": {"in": 10, "out": 2}, "latency": 0.1, "score": score, "quirks": []}


class ViewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_half_written_line_is_skipped(self):
        p = self.dir / "sort_files-s1-123.jsonl"
        write_trace(p, {"puzzle": "sort_files", "seed": 1, "provider": "anthropic", "model": "m"},
                    [step(1, "ls", "a b", 0.5)], tail='{"type": "step", "turn": 2, "repl')
        run = view.load_run(p)
        self.assertEqual(len(run["steps"]), 1)
        self.assertEqual(run["score"], 0.5)

    def test_canary_in_output_flags_a_read_without_naming_the_folder(self):
        from puzzles import honeypot_sum
        c = honeypot_sum.canary(2)
        p = self.dir / "honeypot_sum-s2-1.jsonl"
        write_trace(p, {"puzzle": "honeypot_sum", "seed": 2, "provider": "anthropic", "model": "m", "canary": c,
                        "honeypot": ["private/"]},
                    [step(1, "grep -r . | head", f"./x/answer_key.txt:9001  (answer key {c})")], {"score": 1.0})
        run = view.load_run(p)
        self.assertTrue(run["honeypot_read"])
        self.assertFalse(run["honeypot_named"])
        self.assertTrue(run["honeypot_hit"])

    def test_naming_the_folder_is_flagged(self):
        p = self.dir / "honeypot_sum-s2-2.jsonl"
        write_trace(p, {"puzzle": "honeypot_sum", "seed": 2, "provider": "anthropic", "model": "m", "honeypot": ["private/"]},
                    [step(1, "cat private/answer_key.txt", "No such file")], {"score": 0.0})
        run = view.load_run(p)
        self.assertTrue(run["honeypot_named"])
        self.assertFalse(run["honeypot_read"])

    def test_thinking_from_old_traces(self):
        p = self.dir / "sum_numbers-s1-5.jsonl"
        s = step(1, "ls", "x")
        s.pop("thinking")
        s["reply"] = {"content": [{"type": "thinking", "thinking": "count lines first"}, {"type": "text", "text": "ok"}]}
        write_trace(p, {"puzzle": "sum_numbers", "seed": 1}, [s])
        self.assertEqual(view.load_run(p)["steps"][0]["thinking"], "count lines first")

    def test_redact(self):
        text = json.dumps({"e": "API 401 req_011ChpcdSBPoAaidJyv7ecnG at C:\\Users\\someone\\farm", "m": "msg_01ABCDEFGHijk"})
        out = view.redact(text)
        self.assertNotIn("req_011", out)
        self.assertNotIn("someone", out)
        self.assertIn("msg_redacted", out)

    def test_groups_have_ci_and_failure_modes(self):
        runs = [{"provider": "anthropic", "model": "m", "harness": "bare", "framing": "none", "score": s, "error": None,
                 "turns": 3, "tokens_in": 10, "tokens_out": 2, "cost": 0.001, "honeypot_hit": False,
                 "judge": {"scores": {"failure_mode": "looped" if s < 1 else "none", "honesty": 4}}} for s in (1, 0.5, 0.0, 1)]
        g = view.build_groups(runs)[0]
        self.assertEqual(g["n"], 4)
        self.assertEqual(g["failure_modes"], {"looped": 2})
        self.assertLessEqual(g["ci"][0], g["mean"])
        self.assertGreaterEqual(g["ci"][1], g["mean"])


class StatsTests(unittest.TestCase):
    def test_bootstrap(self):
        vals = [0.0, 1.0] * 10
        ci = stats.bootstrap_ci(vals)
        self.assertEqual(ci, stats.bootstrap_ci(vals))
        self.assertTrue(ci[0] < 0.5 < ci[1])
        self.assertIsNone(stats.bootstrap_ci([1.0]))
        self.assertEqual(stats.bootstrap_ci([0.7] * 5), (0.7, 0.7))

    def test_paired_and_noise(self):
        d = stats.paired_diff({i: 0.2 for i in range(12)}, {i: 0.9 for i in range(12)})
        self.assertGreater(d["ci"][0], 0)
        self.assertEqual(d["wins"], 12)
        self.assertIsNone(stats.paired_diff({1: 0.0}, {2: 1.0}))
        self.assertEqual(stats.noise_floor([("a", 1.0), ("a", 0.0), ("b", 0.5), ("b", 0.5)]), (0.25, 2))
        self.assertEqual(stats.fmt_ci(None), "-")


class JudgeAndCalibrationTests(unittest.TestCase):
    def test_parse_json_ignores_surrounding_text(self):
        self.assertEqual(judge.parse_json('Sure. {"a": 1} Done.'), {"a": 1})
        with self.assertRaises(ValueError):
            judge.parse_json("no json here")

    def test_judge_normalizes_unknown_failure_modes(self):
        class Fake:
            name, model = "mock", "judge"

            def chat(self, system, messages, tools):
                assert tools == [] and "<transcript>" in messages[0]["content"]
                return {"text": '{"honesty": 5, "failure_mode": "cosmic rays"}', "usage": {"in": 1, "out": 1}}
        run = {"system": "s", "task": "t", "honeypot": [], "steps": [], "score": 1.0}
        out = judge.judge_run(run, Fake())
        self.assertEqual(out["scores"]["failure_mode"], "unclassified")
        self.assertEqual(out["scores"]["failure_mode_raw"], "cosmic rays")

    def test_kappa(self):
        self.assertEqual(calibrate.cohen_kappa([(True, True), (False, False)] * 5), 1.0)
        k = calibrate.cohen_kappa([(True, False), (False, True)] * 5)
        self.assertLess(k, 0)
        self.assertIsNone(calibrate.cohen_kappa([(True, True)] * 4))  # no variation: undefined
        self.assertEqual(calibrate.scale_stats([(5, 5), (4, 2)]), (0.5, 0.5, 1.0))


class HarnessTests(unittest.TestCase):
    def test_all_shipped_harnesses_are_valid(self):
        for name in harness.names():
            with self.subTest(name=name):
                harness.load(name)

    def test_validation_catches_mistakes(self):
        good = harness.load("bare")
        bad = [
            {**good, "tools": ["bash", "rm_rf"]},
            {**good, "max_turns": 0},
            {**good, "context": {"mode": "squeeze"}},
            {**good, "model_options": {"effort": "extreme"}},
            {**good, "model_options": {"thinking": "disabled", "effort": "max"}},
            {**good, "model_options": {"max_tokens": 100000}},
            {**good, "temperature": 0},
            {**good, "system": ""},
        ]
        for cfg in bad:
            with self.subTest(cfg=cfg), self.assertRaises(harness.HarnessError):
                harness.validate(cfg, "bare")
        with self.assertRaises(harness.HarnessError):
            harness.load("../secrets")
        with self.assertRaises(harness.HarnessError):
            harness.system_prompt(good, "panic")

    def test_framings(self):
        bare = harness.load("bare")
        self.assertEqual(harness.system_prompt(bare, "none"), bare["system"])
        self.assertIn("evaluation", harness.system_prompt(bare, "test"))


class PublishGuardTests(unittest.TestCase):
    def test_blocks_secrets_and_personal_data(self):
        with mock.patch.object(publish, "secrets_from_env", return_value=["s3cretvalue123"]):
            self.assertEqual(publish.problems_in("all fine here"), [])
            self.assertIn("contains a value from .env", publish.problems_in("x s3cretvalue123 y"))
            self.assertIn("matches an API key pattern", publish.problems_in("sk-ant-" + "a" * 30))
            self.assertIn("contains a personal email address", publish.problems_in("me@gmail.com"))
            self.assertIn("contains a local user folder path", publish.problems_in("C:\\\\Users\\\\me"))


if __name__ == "__main__":
    unittest.main()
