"""Five covers measured over zone, time and gentle bench pressure."""
from random import Random


def sample_rows():
    rng = Random(91291)
    rows = []
    for cover in range(5):
        design = ("large_square", "trim_hex")[int(cover >= 3)]
        for zone in range(3):
            for step in range(4):
                for press in range(3):
                    design_shift = 0.25 if design == "large_square" else -0.15
                    response = (
                        (0.78 + 0.15 * zone + design_shift) * (1.2 + 1.48 * step) * (0.89 + 0.145 * press)
                        + (1 - zone / 2) * (2.0 - step * 0.58) * (0.55 + 0.12 * press) * (0.9 + cover * 0.08)
                    )
                    if (zone, step, press) in ((1, 2, 2), (1, 3, 2)) and cover in (0, 2, 4):
                        response += 1.2 + 0.12 * cover
                    if (zone, step, press) == (2, 1, 0) and cover in (1, 3):
                        response -= 0.85
                    rows.append({"id": f"patch-{cover + 1}-{zone}-{step}-{press}", "cover": f"quilt-{cover + 1:02d}",
                                 "design": design, "zone": zone, "time_step": step, "press_level": press,
                                 "rise_c": round(max(0, response + rng.uniform(-0.07, 0.07)), 4)})
    return rows
