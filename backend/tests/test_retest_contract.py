"""Contract and route-level tests that do not need a database."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from src.domain import retest


class Body:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)

    def model_dump(self):
        return dict(self.__dict__)


def test_create_campaign_body_rejects_negative_capacity():
    from src.routes.retests import CreateCampaign
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        CreateCampaign(total_clamps=-1)


def test_create_campaign_accepts_capacity_envelope():
    from src.routes.retests import CreateCampaign
    assert CreateCampaign(total_clamps=500).total_clamps == 500
    assert CreateCampaign(total_clamps=0).total_clamps == 0


def test_open_clamp_body_requires_a_target_kind():
    from src.routes.retests import ClampOpen
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        ClampOpen(clamp_id="c1", target={"cover": "quilt-01"})


def test_zeroing_body_ranges():
    from src.routes.retests import Zeroing
    from pydantic import ValidationError
    assert Zeroing(sheet_id="A", bias_c=0.2, tolerance_c=0.3).tolerance_c == 0.3
    with pytest.raises(ValidationError):
        Zeroing(sheet_id="A", bias_c=0.2, tolerance_c=-0.1)
    with pytest.raises(ValidationError):
        Zeroing(sheet_id="A", bias_c=0.2, tolerance_c=6)


def test_receipt_body_bounds_reading():
    from src.routes.retests import Receipt
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        Receipt(clamp_id="c1", reading_c=25.1)


def test_stop_survives_and_readback_still_answers():
    from tests.test_retest import build
    state = build(total_clamps=2)
    retest.stop(state, "evidence_conflict", "Evidence cannot be reconciled.")
    assert retest.next_clamp(state)["available"] is False
    assert retest.readback(state)["campaign"]["stop_reason"] == "evidence_conflict"
    for key in retest.scope_cells(state):
        assert retest.cell_status(state, key)["decision"] != retest.MEASURING
