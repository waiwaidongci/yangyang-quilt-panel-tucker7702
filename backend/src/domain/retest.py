"""Re-test review cells on top of an approved Tucker model.

A campaign freezes one approved run: its factors and the reference reconstruction
never change, so every estimate reuses the approved tensor factors.  Clamps are
opened in ledger order and each clamp is bound to the calibration sheet (one
zeroing session) that was current when it was opened.  All readings on a sheet
share one zero offset; the zeroing bounds it, and a standard coupon narrows it.

A cell is judged by ``reading - offset - reconstruction``.  Because the offset is
only bounded, that difference is an interval: if it lies wholly beyond the review
line the deviation is confirmed, if it lies wholly inside the line the cell is
cleared, and otherwise the cell stays uncertain ("先留疑").  The next clamp is the
target that settles the most cells even under its least favourable reading: a
standard coupon while it still narrows the offset enough to decide cells already
measured on its sheet, otherwise the pending cell with the largest approved
residual, preferring covers not yet re-tested.

Any contradiction in the recorded evidence stops dispatch; readback keeps working.
"""
from src.domain.tensor_model import MINUTE_MARKS, PRESS_SETTINGS, ZONES


REVIEW_LINE_C = 0.42
COUPON_TOLERANCE_C = 0.02
ZEROING_TOLERANCE_MAX_C = 5.0
BIAS_LIMIT_C = 25.0
READING_MIN_C = 0.0
READING_MAX_C = 25.0
CAPACITY_MAX = 500

CELL_TARGET = "cover_cell"
COUPON_TARGET = "standard_coupon"

ACTIVE = "active"
COMPLETED = "completed"
EXHAUSTED = "exhausted"
STOPPED = "stopped"

PENDING = "pending"
MEASURING = "measuring"
CLEARED = "cleared"
CONFIRMED = "confirmed"
UNCERTAIN = "uncertain"
OUT_OF_SCOPE = "out_of_scope"

LINE = REVIEW_LINE_C
EPS = 1e-7

_ZONE = {name: index for index, name in enumerate(ZONES)}
_MINUTE = {mark: index for index, mark in enumerate(MINUTE_MARKS)}
_PRESS = {name: index for index, name in enumerate(PRESS_SETTINGS)}


class EvidenceConflict(Exception):
    """Recorded evidence cannot describe the same physical situation."""

    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code
        self.detail = detail


def cell_key(cover, zone, minute, press):
    return f"{cover}|{zone}|{minute}|{press}"


def build_snapshot(run_id, report):
    """Freeze approved factors, reference cells and the review scope."""
    records = report["artifact"]["records"]
    cells = {}
    for row in records:
        key = cell_key(row["cover"], row["zone"], row["minute"], row["press_setting"])
        if key in cells:
            raise EvidenceConflict("invalid_report", "The approved report repeats a fixture cell.")
        cells[key] = {
            "cover": row["cover"], "design": row["design"], "zone": row["zone"],
            "minute": row["minute"], "press_setting": row["press_setting"],
            "rise_c": row["rise_c"], "reconstructed_c": row["reconstructed_c"],
            "residual_c": row["residual_c"], "in_scope": bool(row["review"]),
        }
    if not cells:
        raise EvidenceConflict("invalid_report", "The approved report carries no fixture cells.")
    return {
        "run_id": str(run_id),
        "dataset_sha256": report["dataset_sha256"],
        "review_line_c": REVIEW_LINE_C,
        "holdout_reconstruction_rmse_c": report["metrics"]["holdout_reconstruction_rmse_c"],
        "factor_basis": report["diagnostics"]["factors"],
        "cell_order": sorted(cells),
        "cells": cells,
    }


def new_campaign(run_id, report, total_clamps, coupon_reference_c=0.0):
    if total_clamps < 0 or total_clamps > CAPACITY_MAX:
        raise EvidenceConflict("invalid_capacity", f"Clamp capacity must lie between 0 and {CAPACITY_MAX}.")
    if not READING_MIN_C <= coupon_reference_c <= READING_MAX_C:
        raise EvidenceConflict("invalid_coupon_reference",
                               "The standard coupon reference must lie between 0 and 25 °C.")
    state = {
        **build_snapshot(run_id, report),
        "total_clamps": int(total_clamps),
        "coupon_reference_c": round(float(coupon_reference_c), 8),
        "opened_clamps": 0,
        "sequence": 0,
        "status": ACTIVE,
        "stop_reason": None,
        "stop_detail": None,
        "current_sheet": None,
        "sheets": {},
        "clamps": {},
        "ledger": [],
    }
    state["status"] = progress_status(state)
    return state


def _require_active(state):
    if state["status"] == STOPPED:
        raise EvidenceConflict("campaign_stopped", state["stop_detail"] or "The campaign is stopped.")
    if state["status"] == COMPLETED:
        raise EvidenceConflict("campaign_completed", "Every review cell already has a final decision.")


def _require_dispatch(state):
    """Opening a new clamp or a new sheet needs a live budget."""
    _require_active(state)
    if state["status"] == EXHAUSTED:
        raise EvidenceConflict("clamp_budget_exhausted", "No clamp slots remain for this campaign.")


def stop(state, reason, detail):
    """Stop dispatch immediately; the readback stays available."""
    state["status"] = STOPPED
    state["stop_reason"] = reason
    state["stop_detail"] = detail
    return state


def _limit(value, low, high, label):
    if not low <= value <= high:
        raise EvidenceConflict("value_out_of_range", f"{label} must lie between {low} and {high} °C.")
    return round(float(value), 8)


def _sheet(state):
    sheet = state["sheets"].get(state["current_sheet"] or "")
    if sheet is None:
        raise EvidenceConflict("no_calibration_sheet", "Book a zeroing before opening a clamp.")
    return sheet


def sheet_interval(sheet):
    return sheet["bias_low_c"], sheet["bias_high_c"]


def remaining_clamps(state):
    return state["total_clamps"] - state["opened_clamps"]


def book_zeroing(state, sheet_id, bias_c, tolerance_c):
    """Book a zeroing session; it binds subsequent clamps.  Retries are no-ops."""
    existing = state["sheets"].get(sheet_id)
    if existing is not None:
        if (existing["zeroed_bias_c"] == round(float(bias_c), 8)
                and existing["tolerance_c"] == round(float(tolerance_c), 8)):
            return state
        stop(state, "evidence_conflict", "A retried zeroing reports a different zero offset.")
        raise EvidenceConflict("sheet_conflict", "That calibration sheet already has another zeroing.")
    _require_dispatch(state)
    _limit(bias_c, -BIAS_LIMIT_C, BIAS_LIMIT_C, "The zero offset")
    if not 0 <= tolerance_c <= ZEROING_TOLERANCE_MAX_C:
        raise EvidenceConflict("value_out_of_range",
                               f"Zeroing tolerance must lie between 0 and {ZEROING_TOLERANCE_MAX_C} °C.")
    state["sequence"] += 1
    sequence = state["sequence"]
    low = round(bias_c - tolerance_c, 8)
    high = round(bias_c + tolerance_c, 8)
    state["sheets"][sheet_id] = {
        "sheet_id": sheet_id, "zeroing_sequence": sequence,
        "zeroed_bias_c": round(float(bias_c), 8), "tolerance_c": round(float(tolerance_c), 8),
        "bias_low_c": low, "bias_high_c": high, "bounds_history": [], "readings": [],
    }
    state["current_sheet"] = sheet_id
    state["ledger"].append({"sequence": sequence, "kind": "zeroing", "sheet": sheet_id,
                            "bias_low_c": low, "bias_high_c": high})
    state["status"] = progress_status(state)
    return state


def _clamp_for_cell(state, key):
    for clamp in state["clamps"].values():
        if _target_cell(clamp) == key:
            return clamp
    return None


def _target_cell(clamp):
    target = clamp["target"]
    return target.get("cell") if target["kind"] == CELL_TARGET else None


def _normalize_target(state, target):
    kind = target.get("kind")
    if kind == CELL_TARGET:
        key = cell_key(target["cover"], target["zone"], target["minute"], target["press_setting"])
        cell = state["cells"].get(key)
        if cell is None:
            raise EvidenceConflict("unknown_cell", "That cover cell is not in the approved fixture.")
        if not cell["in_scope"]:
            raise EvidenceConflict("cell_out_of_scope", "Only review cells can be re-tested.")
        return {"kind": CELL_TARGET, "cell": key, "cover": cell["cover"],
                "zone": cell["zone"], "minute": cell["minute"],
                "press_setting": cell["press_setting"]}
    if kind == COUPON_TARGET:
        reference = target.get("reference_c")
        if reference is None:
            reference = state["coupon_reference_c"]
        return {"kind": COUPON_TARGET, "reference_c": round(float(reference), 8)}
    raise EvidenceConflict("invalid_target", "Choose a cover cell or the standard coupon.")


def open_clamp(state, clamp_id, target):
    """Open one clamp.  The slot is deducted now, even before the receipt arrives."""
    normalized = _normalize_target(state, target)
    existing = state["clamps"].get(clamp_id)
    if existing is not None:
        if existing["target"] == normalized:
            return state
        stop(state, "evidence_conflict", "A retried clamp reports a different target.")
        raise EvidenceConflict("clamp_id_conflict", "That clamp ID already has another target.")
    _require_dispatch(state)
    if remaining_clamps(state) <= 0:
        raise EvidenceConflict("clamp_budget_exhausted", "No clamp slots remain for this campaign.")
    sheet = _sheet(state)
    if normalized["kind"] == CELL_TARGET and _clamp_for_cell(state, normalized["cell"]) is not None:
        raise EvidenceConflict("cell_already_clamped", "That cover cell already has a clamp.")
    state["sequence"] += 1
    sequence = state["sequence"]
    state["opened_clamps"] += 1
    clamp = {
        "clamp_id": clamp_id, "open_sequence": sequence, "sheet_id": sheet["sheet_id"],
        "target": normalized, "remaining_clamps": remaining_clamps(state),
        "receipt": None,
    }
    state["clamps"][clamp_id] = clamp
    state["ledger"].append({"sequence": sequence, "kind": "clamp_opened", "clamp_id": clamp_id,
                            "sheet": sheet["sheet_id"], "target": normalized,
                            "remaining_clamps": remaining_clamps(state)})
    state["status"] = progress_status(state)
    return state


def _commit_narrow(sheet, bounds, source):
    low, high = bounds
    sheet["bias_low_c"], sheet["bias_high_c"] = low, high
    sheet["bounds_history"].append({"source": source, "bias_low_c": low, "bias_high_c": high})


def record_receipt(state, clamp_id, reading_c):
    """Record one reading once.  Retries with the same value do not duplicate."""
    clamp = state["clamps"].get(clamp_id)
    if clamp is None:
        raise EvidenceConflict("unknown_clamp", "That clamp was never opened.")
    reading = round(float(reading_c), 8)
    existing = clamp["receipt"]
    if existing is not None:
        if existing["reading_c"] == reading:
            return state
        stop(state, "evidence_conflict", "A retried receipt reports a different reading.")
        raise EvidenceConflict("receipt_conflict", "A clamp cannot carry two different readings.")
    _require_active(state)
    _limit(reading_c, READING_MIN_C, READING_MAX_C, "A clamp reading")
    sheet = state["sheets"][clamp["sheet_id"]]
    target = clamp["target"]
    narrowed = None
    if target["kind"] == COUPON_TARGET:
        # The coupon's known reference identifies the shared offset; a receipt that
        # contradicts the sheet is a proof problem, not a wider tolerance.
        low = max(round(reading - target["reference_c"] - COUPON_TOLERANCE_C, 8),
                  sheet["bias_low_c"])
        high = min(round(reading - target["reference_c"] + COUPON_TOLERANCE_C, 8),
                   sheet["bias_high_c"])
        if low > high + EPS:
            stop(state, "evidence_conflict",
                 f"Standard coupon {clamp_id} bounds the zero offset outside its calibration sheet.")
            raise EvidenceConflict("evidence_conflict",
                                   "A coupon reading contradicts the calibration sheet's zero offset.")
        narrowed = (low, high)
    if narrowed is not None:
        _commit_narrow(sheet, narrowed, f"standard coupon {clamp_id}")
    state["sequence"] += 1
    sequence = state["sequence"]
    clamp["receipt"] = {"reading_c": reading, "sequence": sequence}
    sheet["readings"].append({"clamp_id": clamp_id, "sequence": sequence,
                              "kind": target["kind"], "reading_c": reading,
                              "reference_c": target.get("reference_c")})
    state["ledger"].append({"sequence": sequence, "kind": "receipt", "clamp_id": clamp_id,
                            "sheet": sheet["sheet_id"], "reading_c": reading})
    state["status"] = progress_status(state)
    return state


def verdict(reading, low, high, reconstructed):
    """Decision from a reading under a bounded offset, plus the possible delta."""
    delta_low = round(reading - high - reconstructed, 8)
    delta_high = round(reading - low - reconstructed, 8)
    if delta_low > LINE or delta_high < -LINE:
        return CONFIRMED, delta_low, delta_high
    if delta_low >= -LINE and delta_high <= LINE:
        return CLEARED, delta_low, delta_high
    return UNCERTAIN, delta_low, delta_high


def cell_status(state, key):
    """Decision, possible delta interval and evidence for one cell."""
    cell = state["cells"][key]
    if not cell["in_scope"]:
        return {"decision": OUT_OF_SCOPE, "decision_range_c": None,
                "clamp_id": None, "sheet_id": None}
    clamp = _clamp_for_cell(state, key)
    if clamp is None:
        return {"decision": PENDING, "decision_range_c": None,
                "clamp_id": None, "sheet_id": None}
    if clamp["receipt"] is None:
        return {"decision": MEASURING, "decision_range_c": None,
                "clamp_id": clamp["clamp_id"], "sheet_id": clamp["sheet_id"]}
    sheet = state["sheets"][clamp["sheet_id"]]
    low, high = sheet_interval(sheet)
    decision, delta_low, delta_high = verdict(
        clamp["receipt"]["reading_c"], low, high, cell["reconstructed_c"],
    )
    return {"decision": decision, "decision_range_c": [delta_low, delta_high],
            "clamp_id": clamp["clamp_id"], "sheet_id": clamp["sheet_id"],
            "reading_c": clamp["receipt"]["reading_c"],
            "estimate_range_c": [round(clamp["receipt"]["reading_c"] - high, 8),
                                 round(clamp["receipt"]["reading_c"] - low, 8)],
            "bias_low_c": low, "bias_high_c": high}


def scope_cells(state):
    return [key for key in state["cell_order"] if state["cells"][key]["in_scope"]]


def _decision_map(state):
    return {key: cell_status(state, key)["decision"] for key in scope_cells(state)}


def settled_count(state):
    return sum(1 for decision in _decision_map(state).values()
               if decision in (CLEARED, CONFIRMED))


def uncertain_count(state):
    return sum(1 for decision in _decision_map(state).values() if decision == UNCERTAIN)


def pending_count(state):
    return sum(1 for decision in _decision_map(state).values()
               if decision in (PENDING, MEASURING))


def awaiting_receipt(state):
    """Opened clamps whose receipt has not arrived yet (always known to the caller)."""
    return sum(1 for clamp in state["clamps"].values() if clamp["receipt"] is None)


def progress_status(state):
    if state["status"] == STOPPED:
        return STOPPED
    # "先留疑" is a valid final outcome: a decided-uncertain cell is not pending.
    if pending_count(state) == 0:
        return COMPLETED
    if state["opened_clamps"] >= state["total_clamps"] and awaiting_receipt(state) == 0:
        return EXHAUSTED
    return ACTIVE


def _measured_on_sheet(state, sheet_id):
    return [clamp for clamp in state["clamps"].values()
            if clamp["receipt"] is not None and clamp["sheet_id"] == sheet_id
            and _target_cell(clamp) is not None]


def _decided(reading, low, high, reconstructed):
    decision, _, _ = verdict(reading, low, high, reconstructed)
    return decision in (CLEARED, CONFIRMED)


def _coupon_window(state):
    """The offset a standard coupon would confirm, with its own worst reading error.

    Mirrors the receipt rule: reference accuracy is COUPON_TOLERANCE_C regardless of
    which coupon is clamped.
    """
    sheet = _sheet(state)
    nominal = sheet["zeroed_bias_c"]
    low = max(round(nominal - COUPON_TOLERANCE_C, 8), sheet["bias_low_c"])
    high = min(round(nominal + COUPON_TOLERANCE_C, 8), sheet["bias_high_c"])
    return low, high


def _coupon_forecast(state):
    """Cells a coupon finalises under the least favourable coupon reading.

    A coupon confirms the sheet's zero offset within its own tolerance; it cannot
    settle a cell that has not been read.  The worst reading is its largest error in
    either direction, i.e. the tightened window around the zeroed bias.
    """
    sheet = _sheet(state)
    low, high = sheet_interval(sheet)
    window_low, window_high = _coupon_window(state)
    if (window_low, window_high) == (low, high):
        return 0
    gain = 0
    for clamp in _measured_on_sheet(state, sheet["sheet_id"]):
        key = _target_cell(clamp)
        reading = clamp["receipt"]["reading_c"]
        reconstructed = state["cells"][key]["reconstructed_c"]
        if not _decided(reading, low, high, reconstructed) and \
                _decided(reading, window_low, window_high, reconstructed):
            gain += 1
    return gain


def _cell_forecast(state, key):
    """One cell finalised if its re-reading repeats the approved worst reading."""
    sheet = _sheet(state)
    low, high = sheet_interval(sheet)
    cell = state["cells"][key]
    return 1 if _decided(cell["rise_c"], low, high, cell["reconstructed_c"]) else 0


def next_clamp(state):
    """Rank the next clamp by cells settled under its least favourable reading."""
    current = progress_status(state)
    if current == STOPPED:
        return {"available": False, "reason": "campaign_stopped", "detail": state["stop_detail"]}
    if current == COMPLETED:
        return {"available": False, "reason": "campaign_completed",
                "detail": "Every review cell has a final decision."}
    if remaining_clamps(state) <= 0:
        return {"available": False, "reason": "clamp_budget_exhausted",
                "detail": "No clamp slots remain for this campaign."}
    if state["current_sheet"] is None:
        # Dispatch cannot name a clamp yet: a clamp binds the sheet open at its time.
        return {"available": False, "reason": "no_calibration_sheet",
                "detail": "Book a zeroing before opening a clamp."}
    sheet = _sheet(state)
    decisions = _decision_map(state)
    settled = settled_count(state)
    candidates = []
    coupon_gain = _coupon_forecast(state)
    if coupon_gain:
        candidates.append({
            "kind": COUPON_TARGET,
            "target": {"kind": COUPON_TARGET, "reference_c": state["coupon_reference_c"]},
            "worst_case_settled_cells": settled + coupon_gain,
            "new_cells": coupon_gain,
        })
    clamped_covers = {state["cells"][_target_cell(clamp)]["cover"]
                      for clamp in state["clamps"].values()
                      if _target_cell(clamp) is not None}
    for key in scope_cells(state):
        if decisions[key] != PENDING:
            continue
        cell = state["cells"][key]
        candidates.append({
            "kind": CELL_TARGET,
            "target": {"kind": CELL_TARGET, "cell": key, "cover": cell["cover"],
                       "zone": cell["zone"], "minute": cell["minute"],
                       "press_setting": cell["press_setting"]},
            "worst_case_settled_cells": settled + _cell_forecast(state, key),
        })
    if not candidates:
        return {"available": False, "reason": "no_remaining_targets",
                "detail": "No unmeasured review cell or useful coupon remains."}
    def rank(candidate):
        is_cell = candidate["kind"] == CELL_TARGET
        target = candidate["target"]
        fresh_cover = 0 if is_cell and target["cover"] not in clamped_covers else 1
        residual = abs(state["cells"][target["cell"]]["residual_c"]) if is_cell else 0.0
        # Most settled cells first; then a cover not yet re-tested, then the cell
        # with the worst approved reading; the coupon yields on an exact tie.
        return (-candidate["worst_case_settled_cells"], fresh_cover, -residual,
                1 if not is_cell else 0, target.get("cell") or "")
    winner = min(candidates, key=rank)
    return {
        "available": True, "kind": winner["kind"], "target": winner["target"],
        "worst_case_settled_cells": winner["worst_case_settled_cells"],
        "current_sheet": sheet["sheet_id"], "remaining_clamps": remaining_clamps(state),
        "settled_cells": settled, "uncertain_cells": uncertain_count(state),
        "pending_cells": pending_count(state),
    }


def readback(state):
    """Readback of every cell's decision range, sheet bounds and the clamp ledger."""
    cells = []
    for key in scope_cells(state):
        cell = state["cells"][key]
        status = cell_status(state, key)
        cells.append({
            "cell": key, "cover": cell["cover"], "zone": cell["zone"],
            "minute": cell["minute"], "press_setting": cell["press_setting"],
            "approved_residual_c": cell["residual_c"],
            "approved_reconstructed_c": cell["reconstructed_c"],
            "decision": status["decision"],
            "decision_range_c": status["decision_range_c"],
            "estimate_range_c": status.get("estimate_range_c"),
            "clamp_id": status["clamp_id"], "sheet_id": status["sheet_id"],
            "reading_c": status.get("reading_c"),
        })
    sheets = []
    for sheet in state["sheets"].values():
        sheets.append({**{key: sheet[key] for key in (
            "sheet_id", "zeroing_sequence", "zeroed_bias_c", "tolerance_c",
            "bias_low_c", "bias_high_c", "bounds_history", "readings")}})
    clamps = list(state["clamps"].values())
    return {
        "campaign": {key: state[key] for key in (
            "run_id", "dataset_sha256", "review_line_c",
            "holdout_reconstruction_rmse_c", "total_clamps", "coupon_reference_c",
            "opened_clamps", "sequence", "status", "stop_reason", "stop_detail",
            "current_sheet")},
        "factor_basis": state["factor_basis"],
        "counts": {"in_scope": len(scope_cells(state)), "settled": settled_count(state),
                   "uncertain": uncertain_count(state), "pending": pending_count(state),
                   "remaining_clamps": remaining_clamps(state)},
        "next_clamp": next_clamp(state),
        "sheets": sheets,
        "clamps": clamps,
        "ledger": state["ledger"],
        "cells": cells,
    }
