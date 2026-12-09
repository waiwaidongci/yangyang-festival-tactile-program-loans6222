"""Concurrency and latency budget for review-time decisions.

The target workload is a 100-row catalog feeding a four-station plan, with
32 simultaneous callers. Recheck and adjudication must stay within a P95 of
1500 ms while SQLite serializes the write transactions.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import statistics
import time
import unittest

from service.application import Application
from service.domain.workflow import ACTIONS, READONLY_ACTIONS, REPLAY_ACTIONS, configure


def catalog_rows(count=100):
    rows = []
    for index in range(count):
        rows.append({
            "id": f"replica-{index:03d}",
            "types": ["relief"] if index % 2 else ["fiber"],
            "length_cm": 40 + index % 40,
            "width_cm": 30,
            "kg": 5 + index % 12,
            "install_seconds": 120,
            "destinations": {"estuary": 300},
            "condition": 4,
            "crate": f"crate-{index:03d}",
        })
    return rows


class PerformanceTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "perf.sqlite3"
        self.app = Application(path, configure, ACTIONS, REPLAY_ACTIONS, READONLY_ACTIONS)
        self.app.dispatch("stage-tactile-replicas", {"feed": "bulk", "rows": catalog_rows()})
        self.app.dispatch("publish-tactile-inventory",
                          {"feed": "bulk", "expected_version": 0, "reason": "百行目录发布"})
        self.plan = {
            "plan_id": "bulk-match",
            "known_at": 1000,
            "start_at": 2000,
            "end_at": 2000 + 86400,
            "stations": [
                {"station": "s1", "touch_type": "fiber", "surface_cm": 120},
                {"station": "s2", "touch_type": "relief", "surface_cm": 120},
                {"station": "s3", "touch_type": "fiber", "surface_cm": 120},
                {"station": "s4", "touch_type": "relief", "surface_cm": 120},
            ],
            "destination": "estuary",
            "truck_cm": 120,
            "load_kg": 200,
            "install_seconds": 2000,
            "open_at": 2000 + 1500,
        }
        saved = self.app.dispatch("recommend-tactile-cargo", self.plan)[0]
        self.option_id = saved["options"][0]["id"]
        self.app.dispatch("open-tactile-loan",
                          {"plan_id": "bulk-match", "option_id": self.option_id,
                           "handoff": "bulk-review", "actor": "op-lin", "at": 1100})
        self.app.dispatch("review-tactile-loan",
                          {"handoff": "bulk-review", "expected_sequence": 1, "action": "approve",
                           "actor": "op-mira", "at": 1200, "note": "批量场景审批"})

    def latency(self, callable_, workers=32, calls=32):
        with ThreadPoolExecutor(max_workers=workers) as pool:
            starts = list(pool.map(lambda _: callable_(), range(calls)))
        durations = [done - begin for begin, done in starts]
        return statistics.quantiles(durations, n=100)[94], max(durations), durations

    def test_concurrent_recheck_meets_p95_budget(self):
        def call():
            begin = time.perf_counter()
            self.app.dispatch("recheck-proposal",
                              {"plan_id": "bulk-match", "option_id": self.option_id, "known_at": 1300})
            return begin, time.perf_counter()
        p95, worst, durations = self.latency(call)
        self.assertLess(p95, 1.5, f"P95 {p95:.3f}s over budget; worst {worst:.3f}s")

    def test_concurrent_adjudication_writes_one_decision_under_budget(self):
        def call():
            begin = time.perf_counter()
            try:
                self.app.dispatch("adjudicate-tactile-loan",
                                  {"handoff": "bulk-review", "actor": "op-mira", "at": 1400,
                                   "note": "并发复核重试只落一份判定"})
            except Exception:
                pass
            return begin, time.perf_counter()
        p95, worst, _ = self.latency(call)
        with self.app.storage.connection() as db:
            count = db.execute("SELECT count(*) FROM work_decisions WHERE handoff='bulk-review'").fetchone()[0]
        self.assertEqual(count, 1)
        self.assertLess(p95, 1.5, f"P95 {p95:.3f}s over budget; worst {worst:.3f}s")


if __name__ == "__main__":
    unittest.main()
