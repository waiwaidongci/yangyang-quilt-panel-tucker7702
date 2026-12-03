"""Turn nearby reconstruction misses into one practical clamp replay per setting."""
from collections import defaultdict
from itertools import groupby


def _peak(run):
    return max(abs(row["residual_c"]) for row in run)


def plan(records, capacity):
    groups = defaultdict(list)
    for row in records:
        if row["review"]:
            groups[row["cover"], row["zone"], row["press_setting"]].append(row)
    candidates = []
    for group, points in groups.items():
        points.sort(key=lambda row: row["minute"])
        by_run = groupby(enumerate(points), key=lambda pair: pair[1]["minute"] - 2 * pair[0])
        runs = [[point for _, point in pairs] for _, pairs in by_run]
        best = max(runs, key=lambda run: (_peak(run), len(run), -run[0]["minute"]))
        cover, zone, setting = group
        candidates.append({"id": best[0]["id"], "cover": cover, "zone": zone, "press_setting": setting,
                           "from_minute": best[0]["minute"], "to_minute": best[-1]["minute"],
                           "extra_minutes": 2 * len(best), "peak_absolute_residual_c": round(_peak(best), 8)})
    chosen, scheduled = [], set()
    while candidates and len(chosen) < capacity:
        winner = min(candidates, key=lambda row: (row["cover"] in scheduled, -row["peak_absolute_residual_c"],
                                                 -row["extra_minutes"], row["id"]))
        candidates.remove(winner)
        chosen.append(winner)
        scheduled.add(winner["cover"])
    return {"items": chosen, "capacity_unit": "one_localized_clamp_replay",
            "scheduled_cover_count": len(scheduled), "estimated_fixture_minutes": sum(row["extra_minutes"] for row in chosen),
            "pending_segments": candidates}
