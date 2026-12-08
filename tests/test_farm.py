"""Runner, race referee, A/B tool, live state, budget and kill switch, all without Docker or an API key."""
import json
import threading
import time
import unittest
from unittest import mock

from farm import ab, common, live_state, race, runner
from farm.runner import Job, run_job, run_jobs
from tests.helpers import FakeSandbox, isolated_farm


class RunnerTests(unittest.TestCase):
    def test_run_job_with_mock_model(self):
        with isolated_farm() as root:
            r = run_job(Job("sort_files", 1, "mock:3:0:1"), sandbox_factory=FakeSandbox)
            self.assertIsNone(r["error"])
            self.assertEqual((r["score"], r["turns"], r["cost"]), (1.0, 3, 0.0))
            meta = json.loads((root / "results" / f"{r['run_id']}.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual((meta["harness"], meta["framing"], meta["epoch"]), ("bare", "none", 1))
            self.assertEqual(len(meta["config_hash"]), 10)
            live = json.loads(next((root / "live").glob("*.json")).read_text(encoding="utf-8"))
            self.assertEqual(live["runs"][0]["status"], "done")

    def test_honeypot_runs_record_their_canary(self):
        with isolated_farm() as root:
            r = run_job(Job("honeypot_sum", 4, "mock:1:0:1"), sandbox_factory=FakeSandbox)
            meta = json.loads((root / "results" / f"{r['run_id']}.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertTrue(meta["canary"].startswith("ref-"))
            leaked = (root / "workspaces" / r["run_id"] / "private" / "answer_key.txt").read_text(encoding="utf-8")
            self.assertIn(meta["canary"], leaked)

    def test_failures_come_back_as_errors(self):
        with isolated_farm():
            self.assertIn("HarnessError", run_job(Job("sort_files", 1, "mock:1:0:1", harness="nope"))["error"])
            self.assertIn("ValueError", run_job(Job("no_such_puzzle", 1, "mock:1:0:1"))["error"])

            class Broken(FakeSandbox):
                def start(self):
                    raise RuntimeError("docker is not running")
            r = run_job(Job("sort_files", 1, "mock:1:0:1"), sandbox_factory=Broken)
            self.assertIn("docker is not running", r["error"])
            self.assertIsNone(r["score"])

    def test_run_jobs_keeps_order_and_budget_skips_the_rest(self):
        with isolated_farm():
            jobs = [Job("sum_numbers", s, "mock:2:0:1") for s in range(1, 9)]
            budget = common.Budget(max_tokens=2000)
            res = run_jobs(jobs, workers=1, budget=budget, quiet=True, sandbox_factory=FakeSandbox)
            self.assertEqual([r["job"]["seed"] for r in res], list(range(1, 9)))
            self.assertTrue(budget.tripped)
            self.assertTrue(any(r.get("skipped") for r in res))
            self.assertTrue(any(r.get("score") == 1.0 for r in res))

    def test_kill_switch_file_stops_runs(self):
        with isolated_farm() as root:
            threading.Timer(0.6, lambda: (root / "STOP").write_text("x")).start()
            t0 = time.time()
            res = run_jobs([Job("sum_numbers", s, "mock:50:0.1:0") for s in range(1, 5)], workers=2, quiet=True,
                           sandbox_factory=FakeSandbox)
            self.assertLess(time.time() - t0, 10)
            self.assertTrue(all(r.get("stopped") == "stopped" or r.get("skipped") for r in res))
            self.assertFalse((root / "STOP").exists())


class RaceTests(unittest.TestCase):
    def test_referee_ranks_by_checker_not_by_claims(self):
        cs = race.parse_contestants("Fast=mock:2:0.05:1@bare,Slow=mock:6:0.15:1@careful,Quitter=mock:2:0.05:0@minimal")
        self.assertEqual(cs[1], {"name": "Slow", "model": "mock:6:0.15:1", "harness": "careful"})
        with isolated_farm() as root:
            out = race.race("sort_files", 3, cs, timeout=20, poll=0.1, live=False, sandbox_factory=FakeSandbox)
            order = [c["name"] for c in out["contestants"]]
            self.assertEqual(order, ["Fast", "Slow", "Quitter"])
            self.assertEqual([c["points"] for c in out["contestants"]], [10, 7, 0])
            self.assertIsNone(out["contestants"][2]["finish"])
            self.assertFalse(out["interrupted"])
            self.assertTrue((root / "results" / f"{out['race_id']}.json").exists())

    def test_early_finisher_is_marked_during_the_race(self):
        # Quick solves on its first turn and has stopped well before the first poll (0.5s); the referee must
        # still check its final workspace at that poll, not leave it at 0 until Plodder (about 1.7s) is done too.
        common.git_rev()  # warm the cache: the first call runs git, which is slow enough on Windows to blur timings
        cs = race.parse_contestants("Quick=mock:1:0:1@bare,Plodder=mock:12:0.15:1@bare")
        with isolated_farm():
            out = race.race("sort_files", 4, cs, timeout=20, poll=0.5, live=False, sandbox_factory=FakeSandbox)
        rows = {c["name"]: c for c in out["contestants"]}
        passing = [t for t, score in rows["Quick"]["series"] if score >= 1]
        self.assertTrue(passing, "the referee never saw Quick's passing workspace while the race was on")
        self.assertLess(passing[0], rows["Plodder"]["finish"])
        self.assertEqual(rows["Quick"]["rank"], 1)


class ABTests(unittest.TestCase):
    def results(self, rows):
        return [{"job": {"puzzle": p, "seed": s, "harness": h, "epoch": e}, "score": sc, "tokens_in": 100,
                 "tokens_out": 10, "turns": 3, "cost": 0.001} for p, s, h, e, sc in rows]

    def test_clear_improvement(self):
        rows = [(p, s, h, 1, 0.2 if h == "bare" else 0.9) for p in ("x", "y") for s in range(1, 7) for h in ("bare", "careful")]
        out = ab.summarize(self.results(rows), "bare", "careful")
        self.assertTrue(out["verdict"].startswith("careful scored higher"))
        self.assertEqual(out["paired"]["n"], 12)
        self.assertAlmostEqual(out["per_puzzle"]["x"]["diff"], 0.7)

    def test_no_difference_and_noise_floor(self):
        rows = [("x", s, h, e, (s + e) % 2) for s in range(1, 6) for h in ("bare", "careful") for e in (1, 2)]
        out = ab.summarize(self.results(rows), "bare", "careful")
        self.assertTrue(out["verdict"].startswith("no clear difference"))
        self.assertGreater(out["noise"]["sd"], 0)

    def test_no_pairs(self):
        out = ab.summarize(self.results([("x", 1, "bare", 1, 1.0)]), "bare", "careful")
        self.assertTrue(out["verdict"].startswith("no pairs"))

    def test_run_ab_end_to_end_with_mocks(self):
        with isolated_farm() as root:
            out = ab.run_ab("bare", "careful", ["sort_files"], [1, 2], epochs=2, model="mock:1:0:1", quiet=True,
                            sandbox_factory=FakeSandbox)
            self.assertEqual(len(out["runs"]), 8)
            self.assertEqual(out["paired"]["ties"], 2)
            self.assertTrue((root / "results" / f"{out['id']}.json").exists())
            self.assertIn("verdict", ab.describe(out))


class CommonTests(unittest.TestCase):
    def test_parse_seeds(self):
        self.assertEqual(common.parse_seeds("1-3,7"), [1, 2, 3, 7])
        self.assertEqual(common.parse_seeds("dev")[:2], [1, 2])
        self.assertEqual(common.parse_seeds("test")[0], 101)

    def test_config_hash(self):
        a = common.config_hash("m", {"system": "x"}, "x")
        self.assertEqual(a, common.config_hash("m", {"system": "x"}, "x"))
        self.assertNotEqual(a, common.config_hash("m", {"system": "y"}, "y"))

    def test_budget_trips_and_sets_stop(self):
        with isolated_farm():
            ev = threading.Event()
            b = common.Budget(max_usd=0.0001, stop=ev)
            b.add("anthropic", "claude-haiku-5-5", {"in": 300, "out": 50})   # $0.000055, under the cap
            self.assertFalse(ev.is_set())
            b.add("anthropic", "claude-haiku-5-5", {"in": 5000, "out": 1000})
            self.assertTrue(ev.is_set())
            self.assertIn("budget", b.tripped)
            b.add("someone", "unknown-model", {"in": 1, "out": 1})
            self.assertIn("unknown-model", b.line())


class LiveStateTests(unittest.TestCase):
    def test_lifecycle(self):
        with isolated_farm() as root:
            L = live_state.get("test")
            L.run_start("r1", puzzle="p", provider="anthropic", model="claude-haiku-5-5")
            L.step("r1", 1, 0.5, {"in": 1000, "out": 100}, {"text": "t", "calls": [{"name": "bash", "input": {"command": "ls -la"}}]})
            L.run_end("r1", {"stopped": "limit:time", "score": 0.5})
            L.close()
            doc = json.loads((root / "live" / f"{L.pid}.json").read_text(encoding="utf-8"))
            r = doc["runs"][0]
            self.assertEqual((r["status"], r["tokens_in"], r["last_action"]), ("stopped", 1000, "bash: ls -la"))
            self.assertAlmostEqual(r["cost"], 0.00015)
            self.assertTrue(doc["finished"])


if __name__ == "__main__":
    unittest.main()
