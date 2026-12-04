"""Retest campaign persistence: the campaign document plus an append-only ledger."""

from uuid import uuid4

from psycopg.types.json import Jsonb

SUMMARY = (
    "id, run_id, created_by, (state->>'status') AS status, "
    "(state->>'stop_reason') AS stop_reason, created_at, updated_at"
)


def create(conn, run_id, actor_id, campaign):
    record = conn.execute(
        f"INSERT INTO retest_campaigns(id,run_id,created_by,state) "
        f"VALUES (%s,%s,%s,%s) RETURNING {SUMMARY}",
        (uuid4(), run_id, actor_id, Jsonb(campaign)),
    ).fetchone()
    # The caller keeps the exact in-memory document, not just the column summary.
    return {**record, "state": campaign}


def retrieve(conn, campaign_id, *, lock=False):
    statement = "SELECT * FROM retest_campaigns WHERE id=%s"
    if lock:
        statement += " FOR UPDATE"
    record = conn.execute(statement, (campaign_id,)).fetchone()
    if record is None:
        return None
    return record


def by_run(conn, run_id):
    return conn.execute(
        f"SELECT {SUMMARY}, state FROM retest_campaigns WHERE run_id=%s", (run_id,),
    ).fetchone()


def save(conn, campaign_id, state, appended):
    conn.execute(
        "UPDATE retest_campaigns SET state=%s, updated_at=now() WHERE id=%s",
        (Jsonb(state), campaign_id),
    )
    for event in appended:
        conn.execute(
            "INSERT INTO retest_events(campaign_id,sequence,kind,details) "
            "VALUES (%s,%s,%s,%s) ON CONFLICT(campaign_id,sequence) DO NOTHING",
            (campaign_id, event["sequence"], event["kind"], Jsonb(event)),
        )


def ledger(conn, campaign_id):
    return conn.execute(
        "SELECT sequence, kind, details, created_at FROM retest_events "
        "WHERE campaign_id=%s ORDER BY sequence", (campaign_id,),
    ).fetchall()


def latest(conn, limit, offset):
    return conn.execute(
        f"SELECT {SUMMARY} FROM retest_campaigns ORDER BY created_at DESC, id DESC "
        "LIMIT %s OFFSET %s", (limit, offset),
    ).fetchall()
