"""Domain tests for the approved-factor re-test campaign."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.domain import algorithm, retest
from src.domain.contract import Parameters
from src.domain.fixture import sample_rows


def approved_report():
    rows = sample_rows()
    result = algorithm.evaluate(rows, Parameters())
    return {
        "dataset_sha256": "0" * 64,
        "metrics": result["metrics"],
        "diagnostics": result["diagnostics"],
        "artifact": {"columns": list(result["records"][0]), "records": result["records"]},
    }


def build(**kwargs):
    return retest.new_campaign("run-1", approved_report(), **kwargs)


def worst_key(state):
    return max(retest.scope_cells(state),
               key=lambda key: abs(state["cells"][key]["residual_c"]))


def test_snapshot_freezes_approved_factors_and_scope():
    state = build(total_clamps=5)
    assert len(retest.scope_cells(state)) == 11
    assert state["cell_order"] == sorted(state["cells"])
    # The frozen factors are exactly the approved ones.
    assert state["factor_basis"] == approved_report()["diagnostics"]["factors"]


def test_next_clamp_requires_zeroing_and_uses_worst_residual():
    state = build(total_clamps=5)
    assert retest.next_clamp(state)["reason"] == "no_calibration_sheet"
    state = retest.book_zeroing(state, "A", 0.0, 0.3)
    choice = retest.next_clamp(state)
    assert choice["available"] and choice["kind"] == retest.CELL_TARGET
    assert choice["target"]["cell"] == worst_key(state)


def test_opened_clamp_deducts_before_receipt():
    state = retest.book_zeroing(build(total_clamps=3), "A", 0.0, 0.3)
    target = retest.next_clamp(state)["target"]
    state = retest.open_clamp(state, "c1", target)
    assert state["opened_clamps"] == 1 and retest.remaining_clamps(state) == 2
    assert retest.cell_status(state, target["cell"])["decision"] == retest.MEASURING


def test_uncertain_when_delta_straddles_line():
    state = retest.book_zeroing(build(total_clamps=2), "A", 0.0, 0.6)
    key = worst_key(state)
    state = retest.open_clamp(state, "c1", {
        "kind": retest.CELL_TARGET, "cover": state["cells"][key]["cover"],
        "zone": state["cells"][key]["zone"], "minute": state["cells"][key]["minute"],
        "press_setting": state["cells"][key]["press_setting"]})
    reading = state["cells"][key]["reconstructed_c"] + 0.42
    state = retest.record_receipt(state, "c1", reading)
    status = retest.cell_status(state, key)
    assert status["decision"] == retest.UNCERTAIN
    assert status["decision_range_c"] == [round(-0.18, 8), round(1.02, 8)]


def test_retried_receipt_is_not_recorded_twice():
    state = retest.book_zeroing(build(total_clamps=2), "A", 0.0, 0.3)
    target = retest.next_clamp(state)["target"]
    state = retest.open_clamp(state, "c1", target)
    state = retest.record_receipt(state, "c1", 5.0)
    sequence = state["sequence"]
    ledger = len(state["ledger"])
    state = retest.record_receipt(state, "c1", 5.0)
    assert state["sequence"] == sequence and len(state["ledger"]) == ledger
    assert state["sheets"]["A"]["readings"][0]["reading_c"] == 5.0


def test_retried_receipt_with_new_value_stops_dispatch():
    state = retest.book_zeroing(build(total_clamps=2), "A", 0.0, 0.3)
    target = retest.next_clamp(state)["target"]
    state = retest.open_clamp(state, "c1", target)
    state = retest.record_receipt(state, "c1", 5.0)
    try:
        retest.record_receipt(state, "c1", 5.7)
    except retest.EvidenceConflict as error:
        assert error.code == "receipt_conflict"
    else:
        raise AssertionError("A conflicting retry must fail")
    assert state["status"] == retest.STOPPED
    assert retest.next_clamp(state)["available"] is False
    # Readback still answers for every cell after a stop.
    assert len(retest.readback(state)["cells"]) == 11


def test_zeroing_and_clamp_concurrency_is_ordered_by_sequence():
    state = build(total_clamps=3)
    state = retest.book_zeroing(state, "A", 0.0, 0.3)
    state = retest.book_zeroing(state, "B", 0.4, 0.3)
    # Opening the first clamp binds sheet B (the sheet current at that moment).
    target = retest.next_clamp(state)["target"]
    state = retest.open_clamp(state, "c1", target)
    assert state["clamps"]["c1"]["sheet_id"] == "B"
    # A late receipt still narrows the sheet bound at opening time.
    state = retest.record_receipt(state, "c1", state["cells"][target["cell"]]["reconstructed_c"])
    assert retest.cell_status(state, target["cell"])["sheet_id"] == "B"


def test_coupon_narrows_shared_bias_and_settles_measured_cells():
    state = retest.book_zeroing(build(total_clamps=3, coupon_reference_c=8.0), "A", 0.3, 0.6)
    target = retest.next_clamp(state)["target"]
    state = retest.open_clamp(state, "c1", target)
    state = retest.record_receipt(state, "c1",
                                  state["cells"][target["cell"]]["reconstructed_c"] + 0.9)
    assert retest.cell_status(state, target["cell"])["decision"] == retest.UNCERTAIN
    # The coupon settles the cell already measured on the sheet.
    coupon = retest.next_clamp(state)
    assert coupon["kind"] == retest.COUPON_TARGET
    state = retest.open_clamp(state, "c2", coupon["target"])
    state = retest.record_receipt(state, "c2", 8.31)
    status = retest.cell_status(state, target["cell"])
    assert status["decision"] == retest.CONFIRMED
    assert status["decision_range_c"] == [0.57, 0.61]


def test_contradictory_coupon_stops_dispatch():
    state = retest.book_zeroing(build(total_clamps=2, coupon_reference_c=8.0), "A", 0.3, 0.1)
    state = retest.open_clamp(state, "c1", {"kind": retest.COUPON_TARGET})
    try:
        retest.record_receipt(state, "c1", 9.0)
    except retest.EvidenceConflict as error:
        assert error.code == "evidence_conflict"
    else:
        raise AssertionError("A coupon outside the sheet must fail")
    assert state["status"] == retest.STOPPED


def test_duplicate_receipt_before_stop_of_zeroing_concurrency():
    # Two zeroings for the same sheet with different values is a conflict.
    state = build(total_clamps=2)
    state = retest.book_zeroing(state, "A", 0.0, 0.3)
    same = retest.book_zeroing(state, "A", 0.0, 0.3)
    assert same["sequence"] == state["sequence"]
    try:
        retest.book_zeroing(state, "A", 0.2, 0.3)
    except retest.EvidenceConflict as error:
        assert error.code == "sheet_conflict"
    else:
        raise AssertionError("A different retried zeroing must fail")
    assert state["status"] == retest.STOPPED


def test_zero_clamps_yields_empty_plan():
    state = build(total_clamps=0)
    assert retest.next_clamp(state)["reason"] == "clamp_budget_exhausted"
    assert retest.readback(state)["counts"]["remaining_clamps"] == 0


def test_out_of_scope_cells_cannot_be_clamped():
    state = retest.book_zeroing(build(total_clamps=2), "A", 0.0, 0.3)
    key = next(key for key in state["cell_order"] if not state["cells"][key]["in_scope"])
    cell = state["cells"][key]
    try:
        retest.open_clamp(state, "c1", {"kind": retest.CELL_TARGET, "cover": cell["cover"],
                                        "zone": cell["zone"], "minute": cell["minute"],
                                        "press_setting": cell["press_setting"]})
    except retest.EvidenceConflict as error:
        assert error.code == "cell_out_of_scope"
    else:
        raise AssertionError("Non-review cells are outside the retest")
