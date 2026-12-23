"""Validation-only policy search followed by learner-disjoint chronological evaluation."""

import argparse
import csv
import json
from collections import Counter
from itertools import combinations, product
from pathlib import Path

import numpy as np
from knowtrace.predictor import VERSION
from knowtrace.selector import COST, MODELS, POLICY, WARMUP, Selector

from .compare import predict
from .data import personal, public
from .evaluate import bootstrap, summarize


def grid(rows):
    """Vectorized validation. Prefix sums restart at each learner; row i is excluded."""
    positions = np.asarray([row[2] for row in rows])
    loss = np.array([[(pr[m] - y) ** 2 for m in MODELS] for _, _, _, y, pr in rows])
    index = np.arange(len(rows))
    prefix = np.zeros_like(loss)
    starts = np.flatnonzero(positions == 0)
    for a, b in zip(starts, [*starts[1:], len(loss)], strict=True):
        prefix[a + 1 : b] = np.cumsum(loss[a : b - 1], axis=0)
    scores = {}
    for window in (20, 50, 100, None):
        prior = prefix if window is None else prefix - prefix[index - np.minimum(positions, window)]
        for warmup, margin, step in product(
            (5, 10, 20, 40), (0, 0.05, 0.1, 0.2, 0.4, 0.8, 1.6), (0, 0.25, 0.5, 1, 3)
        ):
            costs = [0, margin, margin + step, margin + 2 * step]
            choices = (prior + costs).argmin(axis=1)
            choices[positions < warmup] = 0
            scores[window, warmup, margin, step] = float(loss[index, choices].mean())
    return scores


def validation(datasets):
    if MODELS != ("v2", "pooled", "history", "fixed"):
        raise ValueError("Review selector candidate order before searching")
    scores = {name: grid(predict(ds["valid"])) for name, ds in datasets.items()}
    trials = []
    for config in scores["as"]:
        row = dict(zip(("window", "warmup", "margin", "step"), config, strict=True))
        values = {name: scores[name][config] for name in datasets}
        trials.append({**row, **values, "mean_brier": sum(values.values()) / len(values)})
    trials.sort(key=lambda v: v["mean_brier"])
    best = trials[0]
    margin, step = best["margin"], best["step"]
    costs = (0, margin, margin + step, margin + 2 * step)
    if best["window"] or best["warmup"] != WARMUP or costs != tuple(COST.values()):
        raise ValueError("Validation winner differs from application policy. Check inputs.")
    return trials


def replay(streams):
    """Reset at learner (or private course) boundaries. The outcome is used last."""
    selected, next_models, changes, raw_changes, outcomes = Counter(), Counter(), 0, 0, Counter()
    rows, switched = [], 0
    for user, stream in enumerate(streams.values()):
        if not stream:
            continue
        selector = Selector()
        previous = previous_raw = None
        user_delta = 0.0
        changed = False
        for _, cold, pos, y, pred in predict({user: stream}):
            model = selector.pick()
            raw = min(MODELS, key=selector.errors.get) if pos >= WARMUP else "v2"
            if previous and previous != model:
                changes += 1
                changed = True
            raw_changes += int(previous_raw is not None and previous_raw != raw)
            previous, previous_raw = model, raw
            selected[model] += 1
            pr = {key: pred[key] for key in MODELS}
            rows.append((user, cold, pos, y, {**pr, "auto": pr[model], "raw": pr[raw]}))
            user_delta += (pr[model] - y) ** 2 - (pr["v2"] - y) ** 2
            selector.observe(pr, y)
        switched += int(changed)
        outcomes["better" if user_delta < 0 else "worse" if user_delta > 0 else "equal"] += 1
        next_models[selector.pick()] += 1

    metrics = summarize(rows)
    post = [r for r in rows if r[2] >= WARMUP]
    if post:
        metrics["after_warmup"] = summarize(post)["all"]
    return {
        "metrics": metrics,
        "ci": bootstrap(rows, target="auto", refs=(*MODELS, "raw")),
        "usage": dict(selected),
        "switches": changes,
        "raw_switches": raw_changes,
        "switched_users": switched,
        "vs_v2_users": dict(outcomes),
        "next_models": dict(next_models),
    }


def write_csv(path, records):
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def save(out, trials, results):
    out.mkdir(parents=True, exist_ok=True)
    summary = {
        "policy": POLICY,
        "forecast_version": VERSION,
        "costs": COST,
        "validation": trials[0],
        "trial_count": len(trials),
        "datasets": results,
    }
    (out / "selection.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8"
    )
    write_csv(out / "validation.csv", trials)
    values = []
    for name, result in results.items():
        for segment, stats in result["metrics"].items():
            for key, vals in stats["models"].items():
                values.append(
                    {
                        "dataset": name,
                        "segment": segment,
                        "n": stats["n"],
                        "users": stats["users"],
                        "correct": stats["correct"],
                        "model": key,
                        **vals,
                    }
                )
    write_csv(out / "selection.csv", values)


def evaluate(folder, out, db=None):
    datasets = {name: public(folder, name) for name in ("as", "ct")}
    for ds in datasets.values():
        if any(set(a).intersection(b) for a, b in combinations(ds.values(), 2)):
            raise ValueError("Overlapping learners in partitions")
    trials = validation(datasets)
    print("validation", len(trials), trials[0], flush=True)
    results = {name: replay(ds["test"]) for name, ds in datasets.items()}
    if db:
        for i, stream in enumerate(personal(db).values(), 1):
            results[f"local_{i}"] = replay({0: stream})
    save(out, trials, results)
    for name, result in results.items():
        values = result["metrics"]["all"]
        print(name, values["n"], result["usage"], result["next_models"])
        print({m: round(s["brier"], 7) for m, s in values["models"].items()})
        print("paired auto minus v2", result["ci"].get("v2"))
        print("switches", result["switches"], result["raw_switches"], result["vs_v2_users"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--db", type=Path, help="Optional read-only, per-course personal replay")
    args = parser.parse_args()
    evaluate(args.data, args.out, args.db)
