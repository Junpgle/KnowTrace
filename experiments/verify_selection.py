"""Independent check of the selection experiment, including chronological decisions."""

import csv
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
from knowtrace.predictor import Learner
from knowtrace.selector import COST, MODELS, POLICY, WARMUP

from .data import personal, public


def independent_replay(streams):
    """Use direct prediction and array operations instead of Selector and compare.predict."""
    groups = []
    picks, next_counts, changes = Counter(), Counter(), Counter()
    per_user = Counter()
    for uid, stream in enumerate(streams.values()):
        if not stream:
            continue
        learner = Learner()
        predictions, cold = [], []
        for skill, correct in stream:
            cold.append(skill not in learner.history)
            pred = learner.predict(skill)
            predictions.append([pred[m] for m in MODELS])
            assert learner.observe(skill, correct) == pred
        y = np.array([r[1] for r in stream])
        pr = np.asarray(predictions)
        loss = (pr - y[:, None]) ** 2
        sums = np.vstack((np.zeros(len(MODELS)), np.cumsum(loss, axis=0)))
        adjusted = np.argmin(sums + [COST[m] for m in MODELS], axis=1)
        raw = np.argmin(sums, axis=1)
        adjusted[:WARMUP] = raw[:WARMUP] = 0
        next_counts[MODELS[adjusted[-1]]] += 1
        index = np.arange(len(y))
        auto = adjusted[:-1]
        picks.update(MODELS[i] for i in auto)
        switches = int(np.count_nonzero(np.diff(auto)))
        changes["switches"] += switches
        changes["switched_users"] += int(switches > 0)
        changes["raw_switches"] += int(np.count_nonzero(np.diff(raw[:-1])))
        diff = (loss[index, auto] - loss[:, 0]).sum()
        per_user["better" if diff < 0 else "worse" if diff > 0 else "equal"] += 1
        df = pd.DataFrame(pr, columns=MODELS)
        groups.append(
            df.assign(
                auto=pr[index, auto], raw=pr[index, raw[:-1]], y=y, cold=cold, pos=index, uid=uid
            )
        )
    return pd.concat(groups, ignore_index=True), {
        "next_models": dict(next_counts),
        "usage": dict(picks),
        "vs_v2_users": dict(per_user),
        **changes,
    }


def check_dataset(streams, result):
    df, expected = independent_replay(streams)
    for k, v in expected.items():
        assert result[k] == v, (k, result[k], v)
    groups = {
        "all": df,
        "cold": df[df.cold],
        "repeat": df[~df.cold],
        "after_warmup": df[df.pos >= WARMUP],
    }
    for name, group in groups.items():
        if group.empty:
            assert name not in result["metrics"]
            continue
        stats = result["metrics"][name]
        y = group.y
        assert (len(y), y.sum(), group.uid.nunique()) == (
            stats["n"],
            stats["correct"],
            stats["users"],
        )
        for model in (*MODELS, "auto", "raw"):
            p = group[model]
            assert ((0 < p) & (p < 1)).all()
            values = stats["models"][model]
            loss = (p - y) ** 2
            np.testing.assert_allclose(
                [
                    loss.mean(),
                    loss.groupby(group.uid).mean().mean(),
                    -np.log(np.where(y, p, 1 - p)).mean(),
                    (p - y).groupby(np.floor(p * 10)).sum().abs().sum() / len(p),
                ],
                [values[k] for k in ("brier", "macro_brier", "logloss", "ece")],
                atol=1e-12,
                rtol=0,
            )
            if y.nunique() == 1:
                assert values["auc"] is None
            else:
                ranks = p.rank(method="average")
                wins = ranks[y == 1].sum() - y.sum() * (y.sum() + 1) / 2
                assert abs(values["auc"] - wins / (y.sum() * (len(y) - y.sum()))) < 1e-12

    count = df.uid.nunique()
    if count < 2:
        assert not result["ci"]
        return
    # Use a resampled count matrix so that all answers of a learner stay together.
    indices = np.random.default_rng(20261219).integers(count, size=(2000, count))
    weights = np.array([np.bincount(row, minlength=count) for row in indices])
    denom = weights @ df.groupby("uid").size().to_numpy()
    for model in (*MODELS, "raw"):
        for key in ("brier", "logloss"):
            if key == "brier":
                delta = (df.auto - df.y) ** 2 - (df[model] - df.y) ** 2
            else:
                delta = pd.Series(
                    np.log(np.where(df.y, df[model], 1 - df[model]))
                    - np.log(np.where(df.y, df.auto, 1 - df.auto))
                )
            means = (weights @ delta.groupby(df.uid).sum().to_numpy()) / denom
            np.testing.assert_allclose(
                result["ci"][model][key],
                [delta.mean(), *np.quantile(means, [0.025, 0.975])],
                atol=1e-12,
                rtol=0,
            )


def verify(data, out, db=None):
    report = json.loads((out / "selection.json").read_text(encoding="utf-8"))
    assert report["policy"] == POLICY and report["costs"] == COST
    with (out / "validation.csv").open(encoding="utf-8") as f:
        grid = list(csv.DictReader(f))
    assert len(grid) == report["trial_count"] == 560
    assert len({(r["window"], r["warmup"], r["margin"], r["step"]) for r in grid}) == len(grid)
    scores = [(float(r["as"]) + float(r["ct"])) / 2 for r in grid]
    assert scores == sorted(scores) and scores[0] == report["validation"]["mean_brier"]
    for name in ("as", "ct"):
        ds = public(data, name)
        assert sum(len(x) for x in ds.values()) == len(set().union(*ds.values()))
        validation, _ = independent_replay(ds["valid"])
        for key, margin, step in (("auto", 0.2, 3), ("raw", 0, 0)):
            ref = next(
                r
                for r in grid
                if not r["window"]
                and int(r["warmup"]) == WARMUP
                and float(r["margin"]) == margin
                and float(r["step"]) == step
            )
            assert abs(((validation[key] - validation.y) ** 2).mean() - float(ref[name])) < 1e-12
        check_dataset(ds["test"], report["datasets"][name])
        print(name, "validation, choices, switches, metrics and paired intervals passed")
    if db:
        for i, stream in enumerate(personal(db).values(), 1):
            check_dataset({0: stream}, report["datasets"][f"local_{i}"])
            print(f"local_{i}", "personal replay passed")
    else:
        assert set(report["datasets"]) == {"as", "ct"}, "Private data in public output"


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]) if len(sys.argv) > 3 else None)
