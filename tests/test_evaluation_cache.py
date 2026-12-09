"""The evaluation memoization must never serve a stale committed snapshot."""
from service.domain import planning
from service.evaluation_cache import EvaluationCache, cache_for_connection
from tests.test_domain_workflow import Workbench


class EvaluationCacheTests(Workbench):
    def setUp(self):
        super().setUp()
        self.start()
        self.run_step(3)

    def test_cached_recheck_reflects_a_committed_fact_change(self):
        before = self.run_step(6)
        self.assertEqual(before["validity"], "current")
        # The first call populates the cache; a committed write must invalidate it.
        self.run_step(5)
        after = self.run_step(6)
        self.assertEqual(after["validity"], "no_longer_recommended")
        with self.app.storage.connection() as db:
            cache = cache_for_connection(db)
            self.assertEqual(len(cache._data), 1)

    def test_distinct_review_times_get_distinct_cache_entries(self):
        self.run_step(6, known_at=self.k + 1)
        self.run_step(6, known_at=self.k + 2)
        with self.app.storage.connection() as db:
            self.assertGreaterEqual(len(cache_for_connection(db)._data), 2)

    def test_identical_concurrent_reviews_share_one_computation(self):
        with self.app.storage.connection() as db:
            cache = cache_for_connection(db)
        calls = {"count": 0}
        original = planning.evaluate

        def counting(db, rules, request, known_at, start, end, bookings):
            calls["count"] += 1
            return original(db, rules, request, known_at, start, end, bookings)

        planning.evaluate = counting
        try:
            for _ in range(5):
                self.run_step(6)
        finally:
            planning.evaluate = original
        self.assertEqual(calls["count"], 1)

    def test_cache_is_bounded_by_lru_capacity(self):
        small = EvaluationCache(max_entries=2)
        small.get_or_compute("a", lambda: 1)
        small.get_or_compute("b", lambda: 2)
        small.get_or_compute("c", lambda: 3)
        self.assertEqual(list(small._data), ["b", "c"])
        self.assertEqual(small.get_or_compute("a", lambda: 9), 9)

    def test_cache_fingerprint_distinguishes_every_input(self):
        base = EvaluationCache.fingerprint({"x": 1}, 1, 0, 5, 10, 20, [])
        variants = [
            EvaluationCache.fingerprint({"x": 2}, 1, 0, 5, 10, 20, []),
            EvaluationCache.fingerprint({"x": 1}, 2, 0, 5, 10, 20, []),
            EvaluationCache.fingerprint({"x": 1}, 1, 1, 5, 10, 20, []),
            EvaluationCache.fingerprint({"x": 1}, 1, 0, 6, 10, 20, []),
            EvaluationCache.fingerprint({"x": 1}, 1, 0, 5, 11, 20, []),
            EvaluationCache.fingerprint({"x": 1}, 1, 0, 5, 10, 21, []),
            EvaluationCache.fingerprint({"x": 1}, 1, 0, 5, 10, 20, [{"subject": "c"}]),
        ]
        self.assertEqual(len(set(variants)), len(variants))
        self.assertNotIn(base, variants)
