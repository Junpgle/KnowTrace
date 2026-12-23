"""Evaluate locked policies on the previous splits and seven new datasets."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path

import numpy as np
from knowtrace.guard import (
    BALANCED_RULE,
    DEFAULT_RULE,
    LIMIT,
    POLICY,
    POST_LIMIT,
    STABLE_RULE,
)
from knowtrace.predictor import VERSION
from knowtrace.selector import POLICY as PREVIOUS

from .risk_data import EXTERNAL, HOLDOUT, dataset
from .risk_replay import replay
from .risk_stats import SEED, evaluate
from .selection import write_csv


def combine(parts):
    """Concatenate independent learner-course sequences, preserving learner clusters."""
    columns, learners, raw = {}, [], 0
    for observations, users, total in parts:
        for key, arr in observations.items():
            x = arr + len(learners) if key == "sequence" else arr
            columns.setdefault(key, []).append(x)
        learners.extend(users)
        raw += total
    return {k: np.concatenate(parts) for k, parts in columns.items()}, learners, raw


def save(out, results):
    out.mkdir(parents=True, exist_ok=True)
    report = {
        "policy": POLICY,
        "previous": PREVIOUS,
        "forecast": VERSION,
        "rule": asdict(DEFAULT_RULE),
        "balanced": asdict(BALANCED_RULE),
        "stable": asdict(STABLE_RULE),
        "limit": LIMIT,
        "post_limit": POST_LIMIT,
        "bootstrap": {"seed": SEED, "iterations": 2000},
        "datasets": results,
    }
    (out / "risk.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    records, intervals, windows = [], [], []
    for name, r in results.items():
        for model, metrics in r["models"].items():
            records.append(
                {
                    "dataset": name,
                    "model": model,
                    **{
                        k: r[k]
                        for k in ["n", "courses", "people", "eligible", "correct", "batches"]
                    },
                    **{k: v for k, v in metrics.items() if k != "by_segment"},
                    **{k + "_brier": v for k, v in metrics["by_segment"].items()},
                }
            )
        for window, group in r["windows"].items():
            for model in ("v2", "old", "direction", "guard"):
                windows.append(
                    {
                        "dataset": name,
                        "window": window,
                        "model": model,
                        "courses": group["courses"],
                        "n": group["n"],
                        **group[model],
                    }
                )
        for measure, (delta, lo, hi) in r["ci"].items():
            intervals.append(
                {"dataset": name, "metric": measure, "difference": delta, "low": lo, "high": hi}
            )
    write_csv(out / "risk.csv", records)
    write_csv(out / "risk_intervals.csv", intervals)
    write_csv(out / "risk_windows.csv", windows)


def run(old, folder, out):
    results, external, slp, holdout, final = {}, [], [], [], []

    def score(name, parts):
        r = evaluate(*parts)
        results[name] = r
        print(
            name,
            r["n"],
            r["courses"],
            r["people"],
            [
                (m, round(r["models"][m]["brier"], 7), r["models"][m]["worse"])
                for m in ("v2", "old", "guard")
            ],
            flush=True,
        )

    for name in ("ednet", "as", "ct", *EXTERNAL, *HOLDOUT, "eedi_day"):
        raw, streams = dataset(name, old, folder)
        obs, ids = replay(streams)
        # IDs are only used for within-source cluster bootstraps. No cross-source matching.
        scope = "slp" if name.startswith("slp_") else name
        part = (obs, [f"{scope}/{u}" for u in ids], raw)
        score(name, part)
        if name == "ednet":
            final.append(part)
        if name in EXTERNAL:
            external.append(part)
        if name in HOLDOUT:
            holdout.append(part)
        if scope == "slp":
            slp.append(part)
    del obs, ids, part
    score("slp", combine(slp))
    score("external", combine(external))
    score("holdout", combine(holdout))
    score("new", combine(external + holdout))
    score("all_new", combine(external + holdout + final))
    save(out, results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--extra", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    run(args.data, args.extra, args.out)
