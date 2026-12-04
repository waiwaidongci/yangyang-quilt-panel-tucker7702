"""Service-level tests using an in-memory stand-in for the database models."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from src.errors import Problem
from src.services import retests as service
from tests.test_retest import approved_report


class FakeConn:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakePool:
    def connection(self):
        return FakeConn()


@pytest.fixture()
def store(monkeypatch):
    records = {}

    class FakeRuns:
        @staticmethod
        def require_run(conn, run_id):
            return {"id": run_id, "report": approved_report()}

        @staticmethod
        def fetch_review(conn, run_id):
            return {"verdict": "approve"}

    class FakeModel:
        @staticmethod
        def by_run(conn, run_id):
            for record in records.values():
                if str(record["run_id"]) == str(run_id):
                    return {**record, "state": record["state"]}
            return None

        @staticmethod
        def create(conn, run_id, actor_id, state):
            record = {"id": "campaign-1", "run_id": run_id, "created_by": actor_id,
                      "state": state}
            records[record["id"]] = record
            return record

        @staticmethod
        def retrieve(conn, campaign_id, *, lock=False):
            return records.get(str(campaign_id))

        @staticmethod
        def save(conn, campaign_id, state, appended):
            records[str(campaign_id)]["state"] = state

        @staticmethod
        def ledger(conn, campaign_id):
            return []

        @staticmethod
        def latest(conn, limit, offset):
            return list(records.values())

    class FakeAudit:
        @staticmethod
        def record(*args, **kwargs):
            return None

    monkeypatch.setattr(service, "pool", FakePool())
    monkeypatch.setattr(service, "retests", FakeModel)
    monkeypatch.setattr(service, "runs", FakeRuns)
    monkeypatch.setattr(service, "audit", FakeAudit)
    return records


def test_service_create_and_mutate(store):
    created = service.create("run-1", "actor-1", 3, 0.0)
    assert created["campaign"]["status"] == "active"
    assert created["counts"]["remaining_clamps"] == 3
    assert created["next_clamp"]["reason"] == "no_calibration_sheet"
    zeroed = service.zeroing("campaign-1", "actor-1", "S1", 0.0, 0.3)
    assert zeroed["campaign"]["current_sheet"] == "S1"
    assert zeroed["next_clamp"]["available"] is True


def test_service_rejects_bad_clamp_and_persists_stop(store):
    service.create("run-1", "actor-1", 2, 0.0)
    service.zeroing("campaign-1", "actor-1", "S1", 0.0, 0.3)
    choice = service.next_clamp("campaign-1")
    target = choice["target"]
    service.open_clamp("campaign-1", "actor-1", "c1", target)
    assert service.readback("campaign-1")["campaign"]["opened_clamps"] == 1
    service.receipt("campaign-1", "actor-1", "c1", 2.0)
    with pytest.raises(Problem) as second:
        service.receipt("campaign-1", "actor-1", "c1", 3.0)
    assert second.value.status == 409
    assert store["campaign-1"]["state"]["status"] == "stopped"


def test_service_identical_create_is_idempotent(store):
    first = service.create("run-1", "actor-1", 2, 0.0)
    second = service.create("run-1", "actor-1", 2, 0.0)
    assert first == second
    with pytest.raises(Problem) as error:
        service.create("run-1", "actor-1", 5, 0.0)
    assert error.value.code == "retest_exists"


def test_service_requires_approved_run(store, monkeypatch):
    class Unapproved:
        @staticmethod
        def require_run(conn, run_id):
            return {"id": run_id, "report": approved_report()}

        @staticmethod
        def fetch_review(conn, run_id):
            return {"verdict": "reject"}

    monkeypatch.setattr(service, "runs", Unapproved)
    with pytest.raises(Problem) as error:
        service.create("run-1", "actor-1", 2, 0.0)
    assert error.value.code == "release_not_approved"
