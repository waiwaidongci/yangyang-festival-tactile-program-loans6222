"""Turn one live recommendation into a reviewed handoff, booking its claim atomically."""
import json

from ..codec import encode
from ..errors import ServiceError
from . import feeds, planning


STATES = {"review": {"approve": "approved", "reject": "declined", "cancel": "cancelled"},
          "approved": {"complete": "completed", "cancel": "cancelled"},
          "declined": {}, "cancelled": {}, "completed": {}}

# Recheck outcomes that still permit the saved shipment; every other outcome
# forces the single withdrawal conclusion before departure.
CONTINUE_OUTCOMES = {"current", "evidence_changed"}
WITHDRAW_OUTCOMES = {"no_longer_recommended", "capacity_taken", "window_started"}
DISPOSAL = {
    "continue": "keep_claims_and_dispatch_as_approved",
    "no_longer_recommended": "release_claims_and_replan_before_departure",
    "capacity_taken": "release_claims_and_negotiate_another_window",
    "window_started": "hold_departure_and_escalate_for_manual_settlement",
}


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS work_handoffs (
            id TEXT PRIMARY KEY, plan_id TEXT NOT NULL REFERENCES business_plans(plan_id), option_id TEXT NOT NULL,
            opened_by TEXT NOT NULL, touched_at INTEGER NOT NULL, state TEXT NOT NULL, sequence INTEGER NOT NULL,
            UNIQUE(plan_id, option_id)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS work_transitions (
            handoff TEXT NOT NULL REFERENCES work_handoffs(id), sequence INTEGER NOT NULL, action TEXT NOT NULL,
            actor TEXT NOT NULL, at INTEGER NOT NULL, note TEXT NOT NULL, to_state TEXT NOT NULL,
            PRIMARY KEY(handoff, sequence)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS work_claims (
            handoff TEXT NOT NULL REFERENCES work_handoffs(id), subject TEXT NOT NULL, start_at INTEGER NOT NULL,
            end_at INTEGER NOT NULL, PRIMARY KEY(handoff, subject, start_at), CHECK(start_at < end_at)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS work_decisions (
            handoff TEXT PRIMARY KEY REFERENCES work_handoffs(id), sequence INTEGER NOT NULL,
            actor TEXT NOT NULL, at INTEGER NOT NULL, note TEXT NOT NULL, validity TEXT NOT NULL,
            conclusion TEXT NOT NULL, basis TEXT NOT NULL, disposition TEXT NOT NULL
        )
    """)


def occupied(db, start, end, except_id=None):
    return [dict(row) for row in db.execute("""
        SELECT c.subject, c.start_at, c.end_at FROM work_claims c JOIN work_handoffs h ON c.handoff=h.id
        WHERE h.state IN ('approved', 'completed') AND c.start_at<? AND c.end_at>?
          AND (? IS NULL OR h.id<>?) ORDER BY c.subject, c.start_at, c.end_at
    """, (end, start, except_id, except_id))]


def get(db, identity):
    row = db.execute("SELECT * FROM work_handoffs WHERE id=?", (identity,)).fetchone()
    if not row:
        raise ServiceError(404, "handoff_unknown", "No handoff with this identifier")
    return row


def present(db, row):
    plan = planning.get(db, row["plan_id"])
    return dict(row) | {"version": plan["version"], "feed": plan["feed"],
                        "option": planning.selected(plan, row["option_id"])}


def open_review(db, data):
    feeds.fields(data, ("handoff", "plan_id", "option_id", "actor", "at"))
    identity = feeds.token(data["handoff"], "handoff")
    actor = feeds.token(data["actor"], "actor")
    at = feeds.timestamp(data["at"], "at")
    plan = planning.get(db, feeds.token(data["plan_id"], "plan_id"))
    option = planning.selected(plan, data["option_id"])
    if not plan["known_at"] <= at <= plan["start_at"]:
        raise ValueError("Open review between planning and the start of the service window")
    before = db.execute("SELECT * FROM work_handoffs WHERE id=?", (identity,)).fetchone()
    if before:
        initial = db.execute("SELECT * FROM work_transitions WHERE handoff=? AND sequence=1", (identity,)).fetchone()
        if (before["plan_id"], before["option_id"], before["opened_by"], initial["at"]) != (
                plan["plan_id"], option["id"], actor, at):
            raise ServiceError(409, "handoff_conflict", "Handoff identifier already names a different review")
        return present(db, before)
    db.execute("INSERT INTO work_handoffs VALUES (?, ?, ?, ?, ?, 'review', 1)",
               (identity, plan["plan_id"], option["id"], actor, at))
    db.execute("INSERT INTO work_transitions VALUES (?, 1, 'open', ?, ?, '', 'review')", (identity, actor, at))
    return present(db, get(db, identity))


def transition(db, data, rules):
    feeds.fields(data, ("handoff", "expected_sequence", "action", "actor", "at", "note"))
    identity = feeds.token(data["handoff"], "handoff")
    actor = feeds.token(data["actor"], "actor")
    action = feeds.token(data["action"], "action")
    sequence = feeds.number(data["expected_sequence"], "expected_sequence", 1, 2**62)
    at = feeds.timestamp(data["at"], "at")
    note = feeds.text(data["note"], "note", 200)
    current = get(db, identity)
    if current["sequence"] != sequence:
        prior = db.execute("SELECT * FROM work_transitions WHERE handoff=? AND sequence=?", (identity, sequence + 1)).fetchone()
        if prior and (prior["actor"], prior["action"], prior["at"], prior["note"]) == (actor, action, at, note):
            return present(db, current)
        raise ServiceError(409, "handoff_moved", "Review the most recent handoff transition")
    following = STATES[current["state"]].get(action)
    if not following:
        raise ServiceError(409, "transition_denied", "Action is unavailable from the current handoff state")
    if at < current["touched_at"]:
        raise ServiceError(409, "clock_conflict", "Handoff action predates the current handoff state")
    plan = planning.get(db, current["plan_id"])
    if action == "approve":
        if actor == current["opened_by"]:
            raise ServiceError(422, "second_review_required", "Approval must be performed by another operator")
        booked = occupied(db, plan["start_at"], plan["end_at"], identity)
        validity, confirmed = planning.recheck(db, plan, current["option_id"], at, rules, booked)
        if validity != "current":
            raise ServiceError(409, validity, "This recommendation needs to be refreshed before approval")
        db.executemany("INSERT INTO work_claims VALUES (?, ?, ?, ?)", [(identity, claim["subject"], claim["start_at"],
                      claim["end_at"]) for claim in confirmed["claims"]])
    if action == "complete" and at < plan["start_at"]:
        raise ServiceError(409, "completion_early", "Completion cannot predate the service window")
    db.execute("UPDATE work_handoffs SET state=?, sequence=?, touched_at=? WHERE id=?", (following, sequence + 1, at, identity))
    db.execute("INSERT INTO work_transitions VALUES (?, ?, ?, ?, ?, ?, ?)",
               (identity, sequence + 1, action, actor, at, note, following))
    return present(db, get(db, identity))


def detail(db, data):
    feeds.fields(data, ("handoff",))
    identity = feeds.token(data["handoff"], "handoff")
    current = get(db, identity)
    history = db.execute("SELECT sequence, action, actor, at, note, to_state FROM work_transitions WHERE handoff=? ORDER BY sequence",
                         (identity,))
    return present(db, current) | {"history": [dict(row) for row in history]}


def inbox(db, data):
    feeds.fields(data, (), ("state", "limit"))
    state = data.get("state", "review")
    if not isinstance(state, str) or state not in STATES:
        raise ValueError("Unknown handoff state")
    limit = feeds.number(data.get("limit", 20), "limit", 1, 100)
    items = db.execute("""
        SELECT h.id, h.plan_id, h.option_id, h.opened_by, h.sequence, p.start_at, p.end_at, p.version
        FROM work_handoffs h JOIN business_plans p USING(plan_id) WHERE h.state=?
        ORDER BY p.start_at, h.touched_at, h.id LIMIT ?
    """, (state, limit))
    return {"state": state, "handoffs": [dict(item) for item in items]}


def conflicts(db, data):
    feeds.fields(data, ("start_at", "end_at"), ("subject",))
    start, end = feeds.interval(data)
    claimed = occupied(db, start, end)
    if "subject" in data:
        target = feeds.token(data["subject"], "subject")
        claimed = [item for item in claimed if item["subject"] == target]
    return {"start_at": start, "end_at": end, "claims": claimed}


def decision_present(db, row):
    handoff = get(db, row["handoff"])
    plan = planning.get(db, handoff["plan_id"])
    return {"decision": row["handoff"], "handoff": row["handoff"], "sequence": row["sequence"],
            "actor": row["actor"], "at": row["at"], "note": row["note"], "validity": row["validity"],
            "conclusion": row["conclusion"], "basis": json.loads(row["basis"]),
            "disposition": json.loads(row["disposition"]),
            "plan_id": plan["plan_id"], "option_id": handoff["option_id"]}


def adjudicate(db, data, rules):
    feeds.fields(data, ("handoff", "actor", "at", "note"))
    identity = feeds.token(data["handoff"], "handoff")
    actor = feeds.token(data["actor"], "actor")
    at = feeds.timestamp(data["at"], "at")
    note = feeds.text(data["note"], "note", 200)
    current = get(db, identity)
    if current["state"] != "approved":
        raise ServiceError(409, "adjudication_unavailable",
                           "A review decision is only recorded for an approved handoff")
    plan = planning.get(db, current["plan_id"])
    if at > plan["start_at"]:
        raise ServiceError(409, "window_started",
                           "The shipment window has started; settle the handoff manually")
    previous = db.execute("SELECT * FROM work_decisions WHERE handoff=?", (identity,)).fetchone()
    if previous:
        # Retries must never produce a second decision for the same handoff.
        if (previous["actor"], previous["at"], previous["note"]) != (actor, at, note):
            raise ServiceError(409, "decision_conflict",
                               "This handoff already carries a review decision")
        return decision_present(db, previous)
    booked = occupied(db, plan["start_at"], plan["end_at"], identity)
    validity, candidate = planning.recheck(db, plan, current["option_id"], at, rules, booked)
    if validity in CONTINUE_OUTCOMES:
        conclusion = "continue"
    elif validity in WITHDRAW_OUTCOMES:
        conclusion = "withdraw"
    else:
        # A new feed publication changes the source of truth: no silent verdict.
        raise ServiceError(409, validity, "Refresh the plan and open a new review before deciding")
    facts = {subject: event for subject, event in sorted(candidate["facts"].items())}
    basis = {"validity": validity, "plan_id": plan["plan_id"], "option_id": current["option_id"],
             "feed_version": plan["version"], "reviewed_at": at, "departure_at": plan["start_at"],
             "facts": facts, "evidence": candidate["evidence"], "claims": candidate["claims"]}
    if conclusion == "continue":
        disposition = {"action": DISPOSAL["continue"], "claims_released": [],
                       "claims_kept": [claim["subject"] for claim in candidate["claims"]]}
    else:
        disposition = {"action": DISPOSAL[validity],
                       "claims_released": [claim["subject"] for claim in candidate["claims"]],
                       "claims_kept": []}
    db.execute("INSERT INTO work_decisions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
               (identity, current["sequence"], actor, at, note, validity, conclusion,
                encode(basis), encode(disposition)))
    return decision_present(db, db.execute("SELECT * FROM work_decisions WHERE handoff=?",
                                           (identity,)).fetchone())


def decision_detail(db, data):
    feeds.fields(data, ("handoff",))
    identity = feeds.token(data["handoff"], "handoff")
    row = db.execute("SELECT * FROM work_decisions WHERE handoff=?", (identity,)).fetchone()
    if not row:
        raise ServiceError(404, "decision_unknown", "No review decision is recorded for this handoff")
    return decision_present(db, row)
