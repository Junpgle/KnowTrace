"""Disentangle group coverage, item choice, mixing and limits on frozen predictions.

No fitted parameters. Retrospective membership in a cohort must never enter a forecast.
"""

import argparse
import json
from pathlib import Path

import numpy as np

from .risk_data import EXTERNAL, HOLDOUT, dataset
from .risk_replay import replay
from .risk_stats import TOL, paired, regressions
from .selection import write_csv


def totals(rows, ids, name):
    """Reduce to one row per learner/course before concatenating sources."""
    seq = rows["sequence"]
    idx = np.flatnonzero(np.r_[True, np.diff(seq) != 0])
    if not np.array_equal(seq[idx], np.arange(len(ids))):
        raise ValueError("Missing or noncontiguous course")
    ref, old, guard = rows["v2"], rows["old"], rows["guard"]
    changed = np.abs(guard - ref) > TOL
    previously = np.abs(old - ref) > TOL
    if np.any(changed & ~previously):
        raise ValueError("Guard is no longer a subset of the old choices")
    for key in ("no_limit", "direction"):
        if not np.array_equal(changed, np.abs(rows[key] - ref) > TOL):
            raise ValueError("Protected variants do not change the same items")
    # All candidates pass the same gate. Check the uncapped half mix independently.
    if not np.allclose(rows["no_limit"], np.where(changed, (ref + old) / 2, ref), rtol=0, atol=TOL):
        raise ValueError("Uncapped mixture disagrees with the old proposal")
    group = "slp" if name.startswith("slp_") else name

    def aggregate(x):
        return np.add.reduceat(x, idx, dtype=np.float64)

    data = {
        "cluster": np.array([f"{group}/{i}" for i in ids]),
        "n": np.diff(np.r_[idx, len(seq)]),
        "changed": aggregate(changed),
        "old_changed": aggregate(previously),
        "clipped": aggregate(rows["clipped"]),
    }
    for key in ("v2", "old", "no_limit", "direction", "guard"):
        err = (rows[key] - rows["y"]) ** 2
        data[key] = aggregate(err)
        data["on_" + key] = aggregate(err * changed)
    data["gate"] = data["v2"] + data["on_old"] - data["on_v2"]
    # A diagnostic decomposition only. Whether a student *ever* changes is not
    # knowable online and therefore cannot be used to choose their early forecasts.
    data["retained"] = np.where(data["changed"] > 0, data["old"], data["v2"])
    return data


def join(parts):
    return {key: np.concatenate([p[key] for p in parts]) for key in parts[0]}


def compare(name, data, ref, iterations=2000):
    active = data["changed"] > 0
    previous = data["old_changed"] > 0
    samples = {
        "all": np.ones(len(active), dtype=bool),
        "skipped": previous & ~active,
        "shared": active,
        "same_items": active,
    }
    results, intervals = [], []
    scores = {}
    for scope, mask in samples.items():
        if not mask.any():
            continue
        restricted = scope == "same_items"
        length = data["changed" if restricted else "n"][mask]
        labels = ["v2", "old", "no_limit", "direction", "guard"]
        if scope in ("all", "shared"):
            labels.insert(2, "gate")
        if scope == "all":
            labels.insert(2, "retained")
        if scope == "skipped":
            labels = ["v2", "old", "guard"]
        cohort = data["cluster"][mask]
        people = len(np.unique(cohort))
        delta = {}
        for key in labels:
            total = data[("on_" if restricted else "") + key][mask]
            each = total / length
            if key == "v2":
                baseline = each
            delta[key] = each - baseline
            adjusted = data["changed"]
            if key == "v2":
                adjusted = np.zeros_like(adjusted)
            elif not restricted and key == "old":
                adjusted = data["old_changed"]
            elif key == "retained":
                adjusted = np.where(active, data["old_changed"], 0)
            result = {
                "dataset": name,
                "scope": scope,
                "method": key,
                "people": people,
                "courses": len(length),
                "n": int(length.sum()),
                "changes": int(adjusted[mask].sum()),
                "brier": float(total.sum() / length.sum()),
                "macro_brier": float(each.mean()),
                **regressions(delta[key]),
            }
            results.append(result)
            scores[scope, key] = result
        if scope in ("shared", "same_items"):
            ci = paired(cohort, length, delta["old"], delta["guard"], iterations)
            for measure, (point, low, high) in ci.items():
                intervals.append(
                    {
                        "dataset": name,
                        "scope": scope,
                        "measure": measure,
                        "difference": point,
                        "low": low,
                        "high": high,
                    }
                )
    for key in ("v2", "old", "no_limit", "direction", "guard"):
        actual = scores["all", key]
        expect = ref["models"][key]
        for k in (
            "changes",
            "brier",
            "macro_brier",
            "worse",
            "better",
            "same",
            "over_002",
            "over_005",
        ):
            if abs(actual[k] - expect[k]) > TOL:
                raise ValueError(f"{name} {key} {k} differs from frozen run")
    final = scores["all", "guard"]
    if (final["people"], final["courses"], final["n"], int(data["clipped"].sum())) != (
        ref["people"],
        ref["courses"],
        ref["n"],
        ref["clipped"],
    ):
        raise ValueError(f"{name} has different clusters or event counts")
    if ("same_items", "guard") in scores:
        for key in ("no_limit", "direction", "guard"):
            delta = scores["same_items", key]["brier"] - scores["same_items", "v2"]["brier"]
            if abs(delta - ref["models"][key]["changed_brier_delta"]) > TOL:
                raise ValueError(f"Changed-item error mismatch in {name}")
        if scores["shared", "old"]["worse"] != (
            ref["models"]["old"]["worse"] - ref["transition"]["old_worse_now_same"]
        ):
            raise ValueError("Inconsistent transition matrix")
    return results, intervals


def analyze(parts, out):
    ref = json.loads((out / "risk.json").read_text(encoding="utf-8"))["datasets"]
    additional = {
        "slp": [n for n in EXTERNAL if n.startswith("slp_")],
        "external": EXTERNAL,
        "holdout": HOLDOUT,
        "new": (*EXTERNAL, *HOLDOUT),
        "all_new": (*EXTERNAL, *HOLDOUT, "ednet"),
    }
    for name, keys in additional.items():
        parts[name] = join([parts[k] for k in keys])
    if set(parts) != set(ref):
        raise ValueError("Main and matched evaluations must contain the same datasets")
    all_scores, all_intervals = [], []
    for name in ref:
        records, intervals = compare(name, parts[name], ref[name])
        all_scores.extend(records)
        all_intervals.extend(intervals)
    write_csv(out / "risk_matched.csv", all_scores)
    write_csv(out / "risk_matched_intervals.csv", all_intervals)


def run(data, extra, out):
    parts = {}
    for name in ("ednet", "as", "ct", *EXTERNAL, *HOLDOUT, "eedi_day"):
        _, streams = dataset(name, data, extra)
        rows, ids = replay(streams)
        parts[name] = totals(rows, ids, name)
        print(name, len(ids), len(rows["y"]), flush=True)
        del rows, ids
    analyze(parts, out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("data", "extra", "out"):
        parser.add_argument("--" + arg, required=True, type=Path)
    args = parser.parse_args()
    run(args.data, args.extra, args.out)
