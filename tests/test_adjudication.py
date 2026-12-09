"""Review decisions for approved, not-yet-departed handoffs.

A decision is the single continue/withdraw verdict reached from the live
recheck. Retries never create a second decision, and an equal-value late
supplement must not invalidate a saved shipment.
"""
from service.domain import handoffs
from service.errors import ServiceError
from tests.test_domain_workflow import Workbench


class AdjudicationTests(Workbench):
    def setUp(self):
        super().setUp()
        # Build an approved handoff on the fresh (restored) recommendation.
        self.start()
        for offset in (3, 4, 5):
            self.run_step(offset)
        # The first review is blocked by the repair hold; refresh and approve.
        self.run_step(8)
        self.run_step(9)
        self.run_step(10)
        self.run_step(11)
        self.approved = self.run_step(12)
        self.handoff = self.approved["id"]
        self.at = self.k + 60

    def decide(self, **changes):
        data = {"handoff": self.handoff, "actor": "op-mira", "at": self.at,
                "note": "晚场前复核并给出唯一结论"}
        return self.app.dispatch("adjudicate-tactile-loan", data | changes)[0]

    def test_equal_value_supplement_keeps_the_saved_shipment_current(self):
        # A late supplement repeats the same lendable/condition state.
        self.run_step(9, fact_id="same-value-4", expected_event=3)
        verdict = self.decide()
        self.assertEqual(verdict["conclusion"], "continue")
        self.assertEqual(verdict["validity"], "current")
        self.assertEqual(verdict["disposition"]["action"], "keep_claims_and_dispatch_as_approved")
        self.assertTrue(verdict["disposition"]["claims_kept"])
        self.assertEqual(verdict["disposition"]["claims_released"], [])
        self.assertEqual(verdict["basis"]["facts"], {self.subject: 4})

    def test_downgrade_that_stays_lendable_still_allows_continuation(self):
        # 4 -> 2 remains at or above the loan threshold (condition >= 2, lendable).
        self.run_step(9, fact_id="downgrade-4", state={"lendable": True, "condition": 2},
                      expected_event=3)
        verdict = self.decide()
        self.assertEqual(verdict["validity"], "evidence_changed")
        self.assertEqual(verdict["conclusion"], "continue")

    def test_repair_hold_forces_a_single_withdrawal_conclusion(self):
        self.run_step(9, fact_id="hold-4", state={"lendable": False, "condition": 2},
                      expected_event=3)
        verdict = self.decide()
        self.assertEqual(verdict["validity"], "no_longer_recommended")
        self.assertEqual(verdict["conclusion"], "withdraw")
        self.assertEqual(verdict["disposition"]["action"], "release_claims_and_replan_before_departure")
        self.assertEqual(verdict["disposition"]["claims_kept"], [])
        self.assertTrue(verdict["disposition"]["claims_released"])

    def test_retry_returns_the_same_decision_and_never_adds_a_second_row(self):
        first = self.decide()
        second = self.decide()
        self.assertEqual(second, first)
        with self.app.storage.connection() as db:
            count = db.execute("SELECT count(*) FROM work_decisions WHERE handoff=?",
                               (self.handoff,)).fetchone()[0]
            detail = handoffs.decision_detail(db, {"handoff": self.handoff})
        self.assertEqual(count, 1)
        self.assertEqual(detail["conclusion"], first["conclusion"])

    def test_a_different_review_request_after_the_verdict_is_rejected(self):
        self.decide()
        with self.assertRaises(ServiceError) as failure:
            self.decide(note="另一个复核员试图改写结论")
        self.assertEqual(failure.exception.code, "decision_conflict")
        with self.app.storage.connection() as db:
            count = db.execute("SELECT count(*) FROM work_decisions WHERE handoff=?",
                               (self.handoff,)).fetchone()[0]
        self.assertEqual(count, 1)

    def test_adjudication_requires_an_approved_handoff(self):
        # first-review stays in review because its approval was blocked by the hold.
        with self.assertRaises(ServiceError) as failure:
            self.app.dispatch("adjudicate-tactile-loan",
                              {"handoff": "first-review", "actor": "op-mira", "at": self.at,
                               "note": "未审批不能判定"})
        self.assertEqual(failure.exception.code, "adjudication_unavailable")

    def test_adjudication_after_departure_is_refused(self):
        with self.assertRaises(ServiceError) as failure:
            self.decide(at=self.plan["start_at"] + 1)
        self.assertEqual(failure.exception.code, "window_started")

    def test_reading_an_unknown_decision_is_a_404(self):
        with self.assertRaises(ServiceError) as failure:
            self.app.dispatch("inspect-handoff-decision", {"handoff": self.handoff})
        self.assertEqual(failure.exception.status, 404)
        self.assertEqual(failure.exception.code, "decision_unknown")

    def test_a_decision_survives_application_restart(self):
        verdict = self.decide()
        from service.application import Application
        from service.domain.workflow import ACTIONS, READONLY_ACTIONS, REPLAY_ACTIONS, configure
        restarted = Application(self.app.storage.path, configure, ACTIONS, REPLAY_ACTIONS,
                                READONLY_ACTIONS)
        reread = restarted.dispatch("inspect-handoff-decision", {"handoff": self.handoff})[0]
        self.assertEqual(reread, verdict)

    def test_a_new_feed_publication_blocks_a_silent_verdict(self):
        # Publish a different feed after approval; the source of truth moved.
        self.run_step(0, feed="afternoon-feed")
        self.run_step(1, feed="afternoon-feed", expected_version=1)
        with self.assertRaises(ServiceError) as failure:
            self.decide()
        self.assertEqual(failure.exception.code, "feed_changed")
        with self.app.storage.connection() as db:
            count = db.execute("SELECT count(*) FROM work_decisions WHERE handoff=?",
                               (self.handoff,)).fetchone()[0]
        self.assertEqual(count, 0)

    def test_readonly_review_actions_are_not_audited(self):
        before = len(self.app.recent_actions(100))
        self.app.dispatch("recheck-proposal",
                          {"plan_id": "fresh-match", "option_id": "relief-panel+woven-grid",
                           "known_at": self.at})
        self.decide()
        self.app.dispatch("inspect-handoff-decision", {"handoff": self.handoff})
        audited = [event["action"] for event in self.app.recent_actions(100)]
        self.assertNotIn("recheck-proposal", audited)
        self.assertNotIn("inspect-handoff-decision", audited)
        self.assertIn("adjudicate-tactile-loan", audited)
        self.assertEqual(len(audited), before + 1)
