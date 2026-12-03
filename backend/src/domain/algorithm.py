"""Evaluate held-out covers against the reusable Tucker fixture basis."""
from collections import defaultdict

import numpy as np

from src.domain.tensor_model import MINUTE_MARKS, PRESS_SETTINGS, ZONES, build_cover, fit, project


def evaluate(rows, params):
    by_cover = defaultdict(list)
    for row in rows:
        by_cover[row["cover"]].append(row)
    if len(by_cover) < 3:
        raise ValueError("Provide at least three complete covers for a separate holdout and a fit set.")
    by_design = defaultdict(list)
    blocks = {}
    for cover, tests in sorted(by_cover.items()):
        designs = {row["design"] for row in tests}
        if len(designs) != 1:
            raise ValueError(f"Cover {cover} cannot change design during the fixture sweep.")
        by_design[designs.pop()].append(cover)
        blocks[cover] = build_cover(tests)
    holdout = {covers[-1] for covers in by_design.values() if len(covers) >= 2}
    train = [block for cover, block in blocks.items() if cover not in holdout]
    if not holdout or len(train) < 2:
        raise ValueError("At least two complete fit covers and one complete holdout are required.")
    factors = fit(np.stack(train), params.rank_limit)
    reconstructed, relative_errors, validation_error = {}, {}, []
    for cover, block in blocks.items():
        core, approximation = project(block, factors)
        reconstructed[cover] = approximation
        relative_errors[cover] = round(float(np.linalg.norm(block - approximation) / max(np.linalg.norm(block), 1e-9)), 8)
        if cover in holdout:
            validation_error.extend((block - approximation).ravel() ** 2)
    records = []
    for row in rows:
        cover = row["cover"]
        zone, t, pressure = row["zone"], row["time_step"], row["press_level"]
        estimate = float(reconstructed[cover][zone, t, pressure])
        residual = row["rise_c"] - estimate
        records.append({
            "id": row["id"], "cover": cover, "design": row["design"], "zone": ZONES[zone],
            "minute": MINUTE_MARKS[t], "press_setting": PRESS_SETTINGS[pressure], "rise_c": row["rise_c"],
            "reconstructed_c": round(estimate, 8), "residual_c": round(residual, 8),
            "held_out_cover": cover in holdout, "review": bool(abs(residual) > 0.42),
        })
    return {
        "metrics": {"holdout_reconstruction_rmse_c": round(float(np.sqrt(np.mean(validation_error))), 8),
                    "stored_core_to_fixture_ratio": round(params.rank_limit ** 3 / 36, 8)},
        "diagnostics": {"holdout_covers": sorted(holdout), "fit_covers": len(train),
                        "axes": {"zone": list(ZONES), "minutes": list(MINUTE_MARKS), "press": list(PRESS_SETTINGS)},
                        "factors": [factor.round(8).tolist() for factor in factors],
                        "error_by_cover": relative_errors},
        "records": records,
    }
