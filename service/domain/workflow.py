"""Bind the online feed, facts, planning and review operations."""
from . import feeds, handoffs, operations, planning
from . import tactile_logistics as rules


def configure(db):
    feeds.configure(db)
    operations.configure(db)
    planning.configure(db)
    handoffs.configure(db)


def stage(db, data):
    return feeds.stage(db, data, rules.normalize)


def submit(db, data):
    return operations.submit(db, data, rules.fact)


def recommend(db, data):
    return planning.make(db, data, rules, handoffs.occupied)


def recheck(db, data):
    return planning.compare(db, data, rules, handoffs.occupied)


def transition(db, data):
    return handoffs.transition(db, data, rules)


def adjudicate(db, data):
    return handoffs.adjudicate(db, data, rules)


ACTIONS = {
    "stage-tactile-replicas": stage,
    "publish-tactile-inventory": feeds.publish,
    "record-replica-condition": submit,
    "recommend-tactile-cargo": recommend,
    "open-tactile-loan": handoffs.open_review,
    "review-tactile-loan": transition,
    "adjudicate-tactile-loan": adjudicate,
    "inspect-handoff-decision": handoffs.decision_detail,
    "inspect-proposal": planning.inspect,
    "recheck-proposal": recheck,
    "list-proposals": planning.review_queue,
    "inspect-handoff": handoffs.detail,
    "list-pending-handoffs": handoffs.inbox,
    "inspect-claimed-slots": handoffs.conflicts,
    "feed-publications": feeds.history,
    "fact-history": operations.timeline,
    "facts-at": operations.by_subject,
    "feed-fact-changes": operations.changes,
    "compare-live-facts": operations.reconcile,
    **rules.ACTIONS,
}

REPLAY_ACTIONS = set()

# These actions only observe committed state and never mutate the database,
# so the application serves them from a parallel WAL snapshot read path.
READONLY_ACTIONS = {
    "inspect-proposal",
    "recheck-proposal",
    "list-proposals",
    "inspect-handoff",
    "inspect-handoff-decision",
    "list-pending-handoffs",
    "inspect-claimed-slots",
    "feed-publications",
    "fact-history",
    "facts-at",
    "feed-fact-changes",
    "compare-live-facts",
    "inspect-replica-carrier-fit",
}
