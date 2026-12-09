"""Check recorded candidate consistency and selective refresh decisions."""
from service.domain import planning
from service.errors import ServiceError
from tests.test_domain_workflow import Workbench


class PlannerTests(Workbench):
    def test_saved_plan_retry_returns_same_evidence_even_after_late_update(self):
        self.start()
        first = self.run_step(3)
        self.run_step(5)
        self.assertEqual(self.run_step(3), first)
        with self.app.storage.connection() as db:
            stored = planning.get(db, first["plan_id"])
        self.assertEqual(planning.present(stored), first)

    def test_changed_request_cannot_reuse_plan_identifier(self):
        self.start()
        self.run_step(3)
        with self.assertRaises(ServiceError) as failure:
            self.run_step(3, known_at=self.k + 2)
        self.assertEqual(failure.exception.code, "plan_conflict")

    def test_unrelated_fact_keeps_proposal_current(self):
        self.start()
        self.run_step(3)
        self.run_step(5, subject="unused", expected_event=0)
        self.assertEqual(self.run_step(6)["validity"], "current")

    def test_equal_value_supplement_keeps_the_saved_proposal_current(self):
        self.start()
        self.run_step(3)
        self.run_step(5, state=self.initial["state"])
        self.assertEqual(self.run_step(6)["validity"], "current")

    def test_a_real_condition_change_still_requires_refresh(self):
        self.start()
        self.run_step(3)
        # A downgrade that remains lendable changes factual content but keeps the option.
        downgraded = self.run_step(5, state={"lendable": True, "condition": 2})
        self.assertEqual(downgraded["event"], 2)
        self.assertEqual(self.run_step(6)["validity"], "evidence_changed")
        # A further equal-value supplement must not invalidate the saved proposal again.
        self.run_step(5, fact_id="same-value-3", state={"lendable": True, "condition": 2},
                      expected_event=2)
        self.assertEqual(self.run_step(6)["validity"], "evidence_changed")
        # Once the replica is no longer lendable the option drops out entirely.
        self.run_step(5, fact_id="held-4", state={"lendable": False, "condition": 2},
                      expected_event=3)
        self.assertEqual(self.run_step(6)["validity"], "no_longer_recommended")

    def test_capacity_conflicts_require_hard_interval_overlap(self):
        first = [planning.claim("room", 5, 10)]
        self.assertEqual(planning.conflicts(first, [planning.claim("room", 10, 11)]), [])
        self.assertEqual(planning.conflicts(first, [planning.claim("room", 9, 11)]), ["room"])
        self.assertEqual(planning.conflicts(first, [planning.claim("another", 9, 11)]), [])

    def test_late_review_sees_the_window_as_started(self):
        self.start()
        self.run_step(3)
        late = self.run_step(6, known_at=self.plan["start_at"] + 1)
        self.assertEqual(late["validity"], "window_started")
