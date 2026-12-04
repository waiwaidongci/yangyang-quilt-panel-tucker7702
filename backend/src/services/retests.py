"""Retest service: wrap the pure domain state machine in one transaction."""

from src.database import pool
from src.domain import retest
from src.enums import Verdict
from src.errors import Problem
from src.models import audit, retests, runs


def _conflict(error: retest.EvidenceConflict):
    code = error.code
    if code in ("evidence_conflict", "receipt_conflict", "sheet_conflict", "clamp_id_conflict"):
        code = "evidence_conflict"
    return Problem(409, code, error.detail)


def _approved_run(run_id, conn):
    run = runs.require_run(conn, run_id)
    review = runs.fetch_review(conn, run_id)
    if review is None or review["verdict"] != Verdict.APPROVE:
        raise Problem(409, "release_not_approved",
                      "A retest reuses only the factors of an approved run.")
    return run["report"]


def create(run_id, actor_id, total_clamps, coupon_reference_c):
    with pool.connection() as conn:
        existing = retests.by_run(conn, run_id)
        if existing is not None:
            # An identical retry is the same campaign; different terms are a conflict.
            state = existing["state"]
            if state["total_clamps"] == total_clamps and \
                    state["coupon_reference_c"] == round(float(coupon_reference_c), 8):
                return _response(existing["id"], state)
            raise Problem(409, "retest_exists", "That run already has another retest campaign.")
        report = _approved_run(run_id, conn)
        try:
            state = retest.new_campaign(run_id, report, total_clamps, coupon_reference_c)
        except retest.EvidenceConflict as error:
            raise _conflict(error) from None
        campaign = retests.create(conn, run_id, actor_id, state)
        audit.record(conn, actor_id, "retest.created", campaign["id"],
                     {"run_id": str(run_id), "total_clamps": total_clamps,
                      "coupon_reference_c": coupon_reference_c})
    return _response(campaign["id"], state)


def _response(campaign_id, state):
    view = retest.readback(state)
    return {"id": campaign_id, "campaign": view["campaign"], "counts": view["counts"],
            "next_clamp": view["next_clamp"]}


def _mutate(campaign_id, actor_id, action, mutate, details):
    """Apply one ledgered transition atomically; nothing is booked twice."""
    with pool.connection() as conn:
        record = retests.retrieve(conn, campaign_id, lock=True)
        if record is None:
            raise Problem(404, "retest_missing", "Retest campaign was not found.")
        state = record["state"]
        before = state["sequence"]
        try:
            mutate(state)
        except retest.EvidenceConflict as error:
            # Persist a stop or any partial booking before surfacing the conflict so
            # a retry cannot slip past the evidence that already failed once.
            appended = _appended(state, before)
            if appended or state["sequence"] != before or state["status"] == retest.STOPPED:
                retests.save(conn, campaign_id, state, appended)
            raise _conflict(error) from None
        appended = _appended(state, before)
        retests.save(conn, campaign_id, state, appended)
        if appended:
            audit.record(conn, actor_id, action, campaign_id, details)
        response = _response(campaign_id, state)
    return response


def _appended(state, before):
    return [event for event in state["ledger"] if event["sequence"] > before]


def zeroing(campaign_id, actor_id, sheet_id, bias_c, tolerance_c):
    return _mutate(campaign_id, actor_id, "retest.zeroed",
                   lambda state: retest.book_zeroing(state, sheet_id, bias_c, tolerance_c),
                   {"sheet": sheet_id})


def open_clamp(campaign_id, actor_id, clamp_id, target):
    return _mutate(campaign_id, actor_id, "retest.clamp_opened",
                   lambda state: retest.open_clamp(state, clamp_id, target),
                   {"clamp": clamp_id})


def receipt(campaign_id, actor_id, clamp_id, reading_c):
    return _mutate(campaign_id, actor_id, "retest.receipt",
                   lambda state: retest.record_receipt(state, clamp_id, reading_c),
                   {"clamp": clamp_id})


def readback(campaign_id):
    with pool.connection() as conn:
        record = retests.retrieve(conn, campaign_id)
        events = retests.ledger(conn, campaign_id)
    if record is None:
        raise Problem(404, "retest_missing", "Retest campaign was not found.")
    view = retest.readback(record["state"])
    view["id"] = record["id"]
    view["run_id"] = record["run_id"]
    view["ledger"] = events
    return view


def next_clamp(campaign_id):
    with pool.connection() as conn:
        record = retests.retrieve(conn, campaign_id)
    if record is None:
        raise Problem(404, "retest_missing", "Retest campaign was not found.")
    return retest.next_clamp(record["state"])


def list_campaigns(limit, offset):
    with pool.connection() as conn:
        return retests.latest(conn, limit, offset)
