"""Independent, untrained baselines and v7 on all answers and identical changes.

PYTHONPATH=backend python -m experiments.compare_candidates EXTRA DOWNLOADS CACHE OUTPUT
The directories are the same as for independent_data. Only aggregates leave RAM.
"""

import argparse
import json
from pathlib import Path

import numpy as np
from knowtrace.predictor import Learner

from . import independent_data
from .equal_replay import cluster
from .independent_eval import evaluate
from .risk_stats import TOL, scores

BASELINES = ("chance", "history", "fixed", "skill", "independent", "pooled", "v2")


def replay(extra, downloads, cache, key):
    trial = evaluate(None, None, {"independent": cache}, "independent", key)
    namespace = "xes3g5m" if key in independent_data.XES else "ednet"
    lengths = trial.pairs[:, 0].astype(np.int64)
    offsets = np.r_[0, lengths.cumsum()]
    values = np.empty((len(BASELINES) + 1, offsets[-1]))
    _, streams = independent_data.source(extra, downloads, key)
    n = 0
    for g, (user, batches) in enumerate(streams):
        if n != offsets[g] or cluster(namespace, user) != trial.user[g]:
            raise ArithmeticError("Unaligned learners")
        learner = Learner()
        for batch in batches:
            if not batch:
                continue
            if len(batch) == 1:
                forecasts = [learner.observe(*batch[0])]
            else:
                # Commit only when every prediction in the batch exists.
                forecasts = [learner.predict(k) for k, _ in batch]
                for skill, y in batch:
                    learner.observe(skill, y)
            for (_, y), pred in zip(batch, forecasts, strict=True):
                values[0, n] = y
                for m, name in enumerate(BASELINES, 1):
                    values[m, n] = pred[name]
                n += 1
    if n != offsets[-1]:
        raise ArithmeticError("Missing learners or answers")
    rows = trial.items
    at = offsets[rows[:, 0].astype(int)] + (rows[:, 1] + rows[:, 3]).astype(int)
    p = values[-1]
    loss = np.add.reduceat((p - values[0]) ** 2, offsets[:-1])
    changed = trial.predictions["switch"]
    if not (
        np.allclose(loss, trial.pairs[:, 2], rtol=1e-10, atol=1e-10)
        and np.all(np.diff(at) > 0)
        and np.array_equal(values[0, at], rows[:, 8])
        and np.max(np.abs(p[at] - rows[:, 5])) <= TOL
        and np.min(np.abs(p[at] - changed)) > TOL
    ):
        raise ArithmeticError(
            "V2, outcomes, order or change mask differs from the frozen evaluation"
        )
    return lengths, values, at, changed


def aggregate(parts):
    lengths = np.concatenate([a for a, *_ in parts])
    starts = np.r_[0, lengths.cumsum()[:-1]]
    positions = np.concatenate(
        [
            x[2] + s
            for x, s in zip(
                parts, np.r_[0, np.cumsum([p[1].shape[1] for p in parts[:-1]])], strict=True
            )
        ]
    )
    matched = np.diff(np.searchsorted(positions, np.r_[starts, lengths.sum()]))
    matched = matched[matched > 0]
    y = np.concatenate([a[1][0] for a in parts])
    result = {}
    for name, counts in (("all", lengths), ("same_items", matched)):
        result[name] = {"n": int(counts.sum()), "courses": len(counts), "models": {}}
    for i, key in enumerate((*BASELINES, "switch"), 1):
        if key == "switch":
            p = np.concatenate([a[1][BASELINES.index("v2") + 1] for a in parts])
            p[positions] = np.concatenate([a[3] for a in parts])
        else:
            p = np.concatenate([a[1][i] for a in parts])
        result["all"]["models"][key] = scores(p, y, starts, lengths)[0]
        result["same_items"]["models"][key] = scores(
            p[positions], y[positions], np.r_[0, matched.cumsum()[:-1]], matched
        )[0]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for path in ("extra", "downloads", "cache", "output"):
        parser.add_argument(path, type=Path)
    args = parser.parse_args()
    parts = []
    for key in independent_data.NAMES:
        parts.append(replay(args.extra, args.downloads, args.cache, key))
        print(key, parts[-1][1].shape[1], "answers", len(parts[-1][2]), "changes", flush=True)
    split = len(independent_data.XES)
    result = {
        key: aggregate(data)
        for key, data in (("xes", parts[:split]), ("ednet", parts[split:]), ("independent", parts))
    }
    with args.output.open("x", encoding="utf-8") as out:
        json.dump(result, out, allow_nan=False, indent=2)
        out.write("\n")


if __name__ == "__main__":
    main()
