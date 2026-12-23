"""Paired prediction scores and learner-level regressions. Never export raw answers."""

import numpy as np
import pandas as pd

from .risk_replay import CANDIDATES

TOL = 1e-12
SEED = 20261220


def scores(p, y, idx, lengths):
    if not np.all((p > 0) & (p < 1)):
        raise ValueError("Invalid probability")
    square = (p - y) ** 2
    gaps = np.bincount(np.floor(p * 10).astype(int), weights=p - y)
    ranks = pd.Series(p).rank(method="average").to_numpy()
    hits = y.sum()
    wins = ranks[y == 1].sum() - hits * (hits + 1) / 2
    by_user = np.add.reduceat(square, idx) / lengths
    return {
        "brier": float(square.mean()),
        "logloss": float(-np.log(np.where(y, p, 1 - p)).mean()),
        "auc": float(wins / (hits * (len(y) - hits))) if 0 < hits < len(y) else None,
        "ece": float(np.abs(gaps).sum() / len(y)),
        "macro_brier": float(by_user.mean()),
    }, by_user


def regressions(delta):
    return {
        "better": int((delta < -TOL).sum()),
        "same": int((np.abs(delta) <= TOL).sum()),
        "worse": int((delta > TOL).sum()),
        "over_002": int((delta > 0.002 + TOL).sum()),
        "over_005": int((delta > 0.005 + TOL).sum()),
        "worst_excess": float(max(0.0, delta.max())),
        "mean_positive_excess": float(np.maximum(0.0, delta).mean()),
        "mean_improvement": float(np.maximum(0.0, -delta).mean()),
    }


def paired(users, lengths, old, new, iterations=2000):
    """Resample whole learners, retaining all of their subjects and time steps."""
    codes, unique = pd.factorize(np.asarray(users), sort=False)
    if len(unique) < 2:
        return {}
    columns = [
        lengths,
        np.ones(len(users)),
        (new - old) * lengths,
        new * lengths,
        new - old,
        (new > TOL).astype(int) - (old > TOL).astype(int),
        np.maximum(new, 0) - np.maximum(old, 0),
        new,
    ]
    cluster = np.column_stack([np.bincount(codes, weights=x) for x in columns])
    names = (
        "brier_vs_old",
        "brier_vs_v2",
        "macro_vs_old",
        "harm_rate_vs_old",
        "positive_excess_vs_old",
        "macro_vs_v2",
    )

    def ratio(a):
        return a[..., 2:] / a[..., [0, 0, 1, 1, 1, 1]]

    draws = []
    rng = np.random.default_rng(SEED)
    for k in range(0, iterations, 16):
        samples = rng.integers(len(unique), size=(min(16, iterations - k), len(unique)))
        draws.append(ratio(cluster[samples].sum(axis=1)))
    bounds = np.quantile(np.concatenate(draws), [0.025, 0.975], axis=0)
    return dict(zip(names, np.vstack([ratio(cluster.sum(axis=0)), bounds]).T.tolist(), strict=True))


def switch_windows(rows, idx, lengths, batches):
    """Keep exactly the same learners and questions across policies in each row.

    First intervention is observable without labels. Episode length, in contrast,
    is only available retrospectively and must never be used to choose a model.
    """
    result = {}
    epoch = np.cumsum(batches)
    y = rows["y"]

    def record(label, mask):
        count = np.add.reduceat(mask.astype(int), idx)
        used = count > 0
        if not used.any():
            return
        item = {"courses": int(used.sum()), "n": int(count.sum())}
        for model in ("v2", "old", "direction", "guard"):
            loss = np.where(mask, (rows[model] - y) ** 2, 0.0)
            means = np.add.reduceat(loss, idx)[used] / count[used]
            if model == "v2":
                base = means
            item[model] = {
                "brier": float(loss.sum() / item["n"]),
                "macro_brier": float(means.mean()),
                **regressions(means - base),
            }
        result[label] = item

    for anchor in ("old", "guard"):
        changed = np.abs(rows[anchor] - rows["v2"]) > TOL
        first = np.minimum.reduceat(np.where(changed, epoch, len(y) + 1), idx)
        offset = epoch - np.repeat(first, lengths)
        record(anchor + "_first", offset == 0)
        record(anchor + "_first5", (offset >= 0) & (offset < 5))
        record(anchor + "_remaining", offset >= 0)
        if anchor == "old":
            changes = np.add.reduceat(changed.astype(int), idx)
            for low, high in ((1, 3), (4, 10), (11, 30), (31, None)):
                group = changes >= low
                if high:
                    group &= changes <= high
                record(f"old_count_{low}_{high or 'plus'}", np.repeat(group, lengths))
    return result


def evaluate(rows, users, raw, iterations=2000):
    y, series = rows["y"], rows["sequence"]
    idx = np.flatnonzero(np.r_[True, np.diff(series) != 0])
    lengths = np.diff(np.r_[idx, len(y)])
    if not np.array_equal(series[idx], np.arange(len(users))):
        raise ValueError("Noncontiguous or empty sequences")
    batches = np.r_[True, (np.diff(series) != 0) | (np.diff(rows["prefix"]) != 0)]
    groups = {
        "cold": rows["cold"] > 0,
        "repeat": rows["cold"] == 0,
        "after_warmup": rows["prefix"] >= 10,
    }
    result = {
        "raw": raw,
        "n": len(y),
        "correct": int(y.sum()),
        "courses": len(lengths),
        "people": len(set(users)),
        "batches": int(batches.sum()),
        "eligible": int(np.maximum.reduceat(groups["after_warmup"], idx).sum()),
        "segments": {k: int(m.sum()) for k, m in groups.items()},
        "models": {},
        "clipped": int(rows["clipped"].sum()),
    }
    values = {}
    for model in CANDIDATES:
        p = rows[model]
        record, by_user = scores(p, y, idx, lengths)
        values[model] = by_user
        delta = by_user - values["v2"]
        diff = np.abs(p - rows["v2"]) > TOL
        active = int(np.maximum.reduceat(diff, idx).sum())
        square = (p - y) ** 2
        record.update(regressions(delta))
        record.update(
            {
                "active": active,
                "changes": int(diff.sum()),
                "conditional_harm_rate": record["worse"] / active if active else None,
                "changed_brier_delta": float(
                    (square[diff] - (rows["v2"][diff] - y[diff]) ** 2).mean()
                )
                if diff.any()
                else None,
                "by_segment": {
                    key: float(square[mask].mean()) if mask.any() else None
                    for key, mask in groups.items()
                },
            }
        )
        result["models"][model] = record
    old = values["old"] - values["v2"]
    new = values["guard"] - values["v2"]
    affected = old > TOL
    # Matched trajectories, including anyone the new policy no longer switches.
    result["transition"] = {
        "old_worse_now_better": int((affected & (new < -TOL)).sum()),
        "old_worse_now_same": int((affected & (abs(new) <= TOL)).sum()),
        "old_worse_now_smaller": int((affected & (new > TOL) & (new < old - TOL)).sum()),
        "old_worse_now_no_improvement": int((affected & (new >= old - TOL)).sum()),
        "newly_worse": int(((~affected) & (new > TOL)).sum()),
        "kept_benefit": int(((old < -TOL) & (new < -TOL)).sum()),
    }
    result["vs_old"] = regressions(new - old)
    result["windows"] = switch_windows(rows, idx, lengths, batches)
    result["ci"] = paired(users, lengths, old, new, iterations)
    return result
