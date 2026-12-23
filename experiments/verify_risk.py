"""Independent implementation of the policies and the paired evaluation.

Only the data readers and the frozen four candidate forecasts are shared. In
particular this does not call the app's selector, clipping or statistical code.
"""

import argparse
import csv
import json
from array import array
from math import sqrt
from pathlib import Path

import numpy as np
from knowtrace.predictor import Learner

from .risk_data import EXTERNAL, HOLDOUT, dataset

KEYS = ("v2", "pooled", "history", "fixed")
COSTS = (0, 0.2, 3.2, 6.2)
MODELS = (*KEYS, "raw", "old", "half", "no_limit", "balanced", "stable", "direction", "guard")
TOL = 1e-12


def check(a, b, what, tol=TOL):
    if not np.allclose(a, b, atol=tol, rtol=0):
        raise ValueError(f"{what}: {a} != {b}")


def audit(batches, values):
    """Keep a list of all finished batches, recomputing suffixes directly."""
    learner = Learner()
    history = []
    losses = [0.0] * 4
    variability = [0.0] * 4
    excess = [0.0] * 4
    switched = 0
    previous = n = clipped = 0

    def suffix(size, column):
        count, total = 0, 0.0
        for m, row in reversed(history):
            count += m
            total += row[column]
            if count >= size:
                break
        return total / count

    for batch in batches:
        options = range(4) if n >= 10 else range(1)
        raw = min(options, key=lambda j: losses[j])
        old = min(options, key=lambda j: losses[j] + COSTS[j])
        ok = (
            old != 0
            and suffix(5, old) > 0
            and losses[0] - losses[old] >= 0.75 * sqrt(variability[old])
        )
        stable = ok and previous == old
        bias = suffix(10, 4) if stable else 0.0
        # Divide available total risk after this batch by its size.
        caps = [max(0.0, ((n + len(batch)) * 0.002 - s) / len(batch)) for s in excess]
        post = max(0.0, ((switched + len(batch)) * 0.005 - excess[3]) / len(batch))
        caps[3] = min(caps[3], post)
        forecasts = [learner.predict(skill) for skill, _ in batch]
        increment = [0.0] * 5
        for (skill, y), pred in zip(batch, forecasts, strict=True):
            p = [pred[key] for key in KEYS]
            base = p[0]
            delta = p[old] - base
            use = stable and abs(bias) >= 0.1 and bias * delta > 0
            result = []
            for j, w in enumerate((0.75 * ok, 0.5 * stable, 0.5 * use, 0.5 * use)):
                # Solve both binary-outcome inequalities as a feasible interval.
                lower = 1 - sqrt((1 - base) ** 2 + caps[j])
                upper = sqrt(base**2 + caps[j])
                proposed = base + w * delta
                served = max(lower, min(upper, proposed)) if w else base
                if j == 3 and abs(proposed - served) > TOL:
                    clipped += 1
                excess[j] += (served - y) ** 2 - (base - y) ** 2
                result.append(served)
            n += 1
            if switched or result[3] != base:
                switched += 1
            if excess[3] > 0.005 * switched + 1e-10:
                raise ArithmeticError("Independent post-change check failed")
            if max(excess) > 0.002 * n + 1e-10:
                raise ArithmeticError("Independent prefix check failed")
            values.extend(
                (
                    y,
                    *p,
                    p[raw],
                    p[old],
                    (base + p[old]) / 2,
                    base + 0.5 * use * delta,
                    *result,
                    len(history),
                )
            )
            for j, probability in enumerate(p):
                loss = (y - probability) ** 2
                benefit = (y - base) ** 2 - loss
                losses[j] += loss
                variability[j] += benefit**2
                increment[j] += benefit
            increment[4] += y - base
        history.append((len(batch), increment))
        previous = old
        for skill, y in batch:
            learner.observe(skill, y)
    return n, clipped


def auc(p, y):
    """Count concordant pairs by tie group, without rank libraries."""
    order = np.argsort(p)
    idx = np.flatnonzero(np.r_[True, np.diff(p[order]) != 0])
    hits = np.add.reduceat(y[order], idx)
    misses = np.diff(np.r_[idx, len(p)]) - hits
    if hits.sum() == 0 or misses.sum() == 0:
        return None
    return (hits * (misses.cumsum() - misses / 2)).sum() / (hits.sum() * misses.sum())


def bootstrap(record, users, length, old, new):
    unique = {}
    # Accumulate student contributions, then resample with multiplicity counts.
    for user, n, a, b in zip(users, length, old, new, strict=True):
        unique.setdefault(user, np.zeros(8))
        unique[user] += (
            n,
            1,
            (b - a) * n,
            b * n,
            b - a,
            int(b > TOL) - int(a > TOL),
            max(b, 0) - max(a, 0),
            b,
        )
    table = np.array(list(unique.values()))
    rng = np.random.default_rng(20261220)
    draws = [table.sum(axis=0)]
    for _ in range(2000):
        freq = np.bincount(rng.integers(len(table), size=len(table)), minlength=len(table))
        draws.append(np.einsum("i,ij->j", freq, table))
    totals = np.array(draws)
    for j, key in enumerate(
        (
            "brier_vs_old",
            "brier_vs_v2",
            "macro_vs_old",
            "harm_rate_vs_old",
            "positive_excess_vs_old",
            "macro_vs_v2",
        )
    ):
        ratios = totals[:, j + 2] / totals[:, int(j >= 2)]
        check(record["ci"][key], [ratios[0], *np.percentile(ratios[1:], [2.5, 97.5])], key)


def windows(expected, a, sizes):
    """Reference slices made independently within each learner's ordered sequence."""
    by_group = {}
    methods = ("v2", "old", "direction", "guard")
    positions = [MODELS.index(key) + 1 for key in methods]
    for rows in np.split(a, np.cumsum(sizes)[:-1]):
        places = {}
        for key, col in zip(methods[1::2], positions[1::2], strict=True):
            changed = np.flatnonzero(abs(rows[:, col] - rows[:, 1]) > TOL)
            if not len(changed):
                continue
            tick = rows[changed[0], -1]
            first, end, five = np.searchsorted(rows[:, -1], [tick, tick + 1, tick + 5])
            places[key + "_first"] = slice(first, end)
            places[key + "_first5"] = slice(first, five)
            places[key + "_remaining"] = slice(first, None)
            if key == "old":
                label = ("1_3", "4_10", "11_30", "31_plus")[
                    int(np.searchsorted([3, 10, 30], len(changed)))
                ]
                places["old_count_" + label] = slice(None)
        for key, limits in places.items():
            group = rows[limits]
            sums = ((group[:, positions] - group[:, 0:1]) ** 2).sum(axis=0)
            by_group.setdefault(key, []).append((len(group), *sums))
    if set(expected) != set(by_group):
        raise ValueError("Switch windows differ")
    for key, records in by_group.items():
        row = expected[key]
        length, *errors = np.array(records).T
        check([row["courses"], row["n"]], [len(length), length.sum()], key)
        for method, loss in zip(methods, errors, strict=True):
            s = row[method]
            d = (loss - errors[0]) / length
            check(
                [s["brier"], s["macro_brier"], s["worse"], s["better"], s["over_005"]],
                [
                    loss.sum() / length.sum(),
                    (loss / length).mean(),
                    (d > TOL).sum(),
                    (d < -TOL).sum(),
                    (d > 0.005 + TOL).sum(),
                ],
                key + "/" + method,
            )


def verify(name, record, parts, matched=None):
    raw = sum(x[0] for x in parts)
    users = [uid for x in parts for uid in x[1]]
    sizes = np.array([n for x in parts for n in x[2]])
    clipped = sum(x[3] for x in parts)
    a = parts[0][4] if len(parts) == 1 else np.concatenate([x[4] for x in parts])
    y = a[:, 0]
    check(
        [record[k] for k in ("raw", "n", "courses", "people", "correct", "clipped")],
        [raw, len(a), len(users), len(set(users)), y.sum(), clipped],
        name,
    )
    start = sizes.cumsum() - sizes
    delta = {}
    for j, model in enumerate(MODELS, 1):
        row = record["models"][model]
        p = a[:, j]
        sq = (p - y) ** 2
        means = np.add.reduceat(sq, start) / sizes
        group = name + "/" + model
        for metric, value in [
            ("brier", sq.mean()),
            ("macro_brier", means.mean()),
            ("logloss", -(y * np.log(p) + (1 - y) * np.log1p(-p)).mean()),
            ("ece", np.abs(np.bincount((p * 10).astype(int), weights=y - p)).sum() / len(p)),
        ]:
            check(row[metric], value, group + "/" + metric, 1e-10)
        if row["auc"] is not None:
            check(row["auc"], auc(p, y), group + "/auc", 1e-10)
        if j == 1:
            base = means
        d = means - base
        delta[model] = d
        different = abs(p - a[:, 1]) > TOL
        for metric, value in [
            ("active", np.maximum.reduceat(different, start).sum()),
            ("changes", different.sum()),
            ("better", (d < -TOL).sum()),
            ("same", (abs(d) <= TOL).sum()),
            ("worse", (d > TOL).sum()),
            ("over_002", (d > 0.002 + TOL).sum()),
            ("over_005", (d > 0.005 + TOL).sum()),
            ("mean_positive_excess", np.clip(d, 0, None).mean()),
            ("worst_excess", max(0, d.max())),
        ]:
            check(row[metric], value, group + "/" + metric)
    old, new = delta["old"], delta["guard"]
    worse = old > TOL
    for key, mask in {
        "old_worse_now_better": worse & (new < -TOL),
        "old_worse_now_same": worse & (abs(new) <= TOL),
        "old_worse_now_smaller": worse & (new > TOL) & (old - new > TOL),
        "old_worse_now_no_improvement": worse & (old - new <= TOL),
        "newly_worse": ~worse & (new > TOL),
        "kept_benefit": (old < -TOL) & (new < -TOL),
    }.items():
        check(record["transition"][key], mask.sum(), name + "/" + key)
    windows(record["windows"], a, sizes)
    bootstrap(record, users, sizes, old, new)
    if matched is not None:
        verify_matched(name, users, sizes, a, *matched)
    print(name, "verified", len(y), "observations,", len(users), "sequences", flush=True)


def indexed_csv(file, keys):
    result = {}
    with file.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            key = tuple(row.pop(col) for col in keys)
            if key in result:
                raise ValueError(f"Duplicate record {key}")
            result[key] = {col: float(x) for col, x in row.items()}
    return result


def verify_matched(name, users, sizes, a, scores, intervals):
    """Rebuild per-question predictions on four masks without reusing cohort totals."""
    p, y = a[:, 1], a[:, 0]
    old = a[:, 1 + MODELS.index("old")]
    new = a[:, 1 + MODELS.index("guard")]
    changed = abs(new - p) > TOL
    starts = np.cumsum(sizes) - sizes
    active = np.logical_or.reduceat(changed, starts)
    skipped = np.logical_or.reduceat(abs(old - p) > TOL, starts) & ~active
    if np.any(changed & (abs(old - p) <= TOL)):
        raise ValueError("Unexpected intervention")
    scopes = {
        "all": np.ones(len(y), bool),
        "shared": np.repeat(active, sizes),
        "skipped": np.repeat(skipped, sizes),
        "same_items": changed,
    }
    methods = {
        "v2": p,
        "old": old,
        "retained": np.where(scopes["shared"], old, p),
        "gate": np.where(changed, old, p),
        "no_limit": np.where(changed, (old + p) * 0.5, p),
        "direction": a[:, 1 + MODELS.index("direction")],
        "guard": new,
    }
    for scope, mask in scopes.items():
        if not mask.any():
            continue
        length = np.add.reduceat(mask, starts, dtype=np.int64)
        keys = [u for u, n in zip(users, length, strict=True) if n]
        length = length[length > 0]
        offsets = np.cumsum(length) - length
        diff = {}
        for key, pred in methods.items():
            if scope == "skipped" and key not in ("v2", "old", "guard"):
                continue
            if key == "retained" and scope != "all" or key == "gate" and scope == "same_items":
                continue
            sq = (pred[mask] - y[mask]) ** 2
            means = np.add.reduceat(sq, offsets) / length
            if key == "v2":
                ref = means
            d = diff[key] = means - ref
            expected = scores.pop((name, scope, key))
            actual = {
                "people": len(set(keys)),
                "courses": len(keys),
                "n": len(sq),
                "changes": np.count_nonzero(mask & (abs(pred - p) > TOL)),
                "brier": sq.mean(),
                "macro_brier": means.mean(),
                "better": (d < -TOL).sum(),
                "same": (abs(d) <= TOL).sum(),
                "worse": (d > TOL).sum(),
                "over_002": (d > 0.002 + TOL).sum(),
                "over_005": (d > 0.005 + TOL).sum(),
                "worst_excess": max(0, d.max()),
                "mean_positive_excess": d.clip(min=0).mean(),
                "mean_improvement": -d.clip(max=0).mean(),
            }
            if set(actual) != set(expected):
                raise ValueError("Unexpected matched statistics")
            check([expected[k] for k in actual], list(actual.values()), f"{name}/{scope}/{key}")
        if scope in ("shared", "same_items") and len(set(keys)) > 1:
            ci = {}
            for k in list(intervals):
                if k[:2] == (name, scope):
                    values = intervals.pop(k)
                    ci[k[2]] = [values[j] for j in ("difference", "low", "high")]
            bootstrap({"ci": ci}, keys, length, diff["old"], diff["guard"])


def run(data, extra, out, check_matched=False):
    matched = None
    if check_matched:
        matched = (
            indexed_csv(out / "risk_matched.csv", ("dataset", "scope", "method")),
            indexed_csv(out / "risk_matched_intervals.csv", ("dataset", "scope", "measure")),
        )

    report = json.loads((out / "risk.json").read_text(encoding="utf-8"))
    records = report["datasets"]
    for file, count in (("risk_validation", 72), ("risk_direction", 40)):
        with (out / (file + ".csv")).open(encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        flag = "protective" if count == 72 else "eligible"
        if len(rows) != count or rows[0] != min(
            (r for r in rows if r[flag] == "True"),
            key=lambda r: (float(r["objective"]), -float(r["mean_gain"])),
        ):
            raise ValueError("Validation winner differs")
        for key, x in report["stable" if count == 72 else "rule"].items():
            check(float(rows[0][key]), x, "validation/" + key)
    extras, fresh, subjects, final = [], [], [], []
    for name in ("ednet", "as", "ct", *EXTERNAL, *HOLDOUT, "eedi_day"):
        raw, streams = dataset(name, data, extra)
        values, users, length, clips = array("d"), [], [], 0
        scope = "slp" if name.startswith("slp_") else name
        for uid, batches in streams:
            n, limited = audit(batches, values)
            users.append((scope, uid))
            length.append(n)
            clips += limited
        part = (
            raw,
            users,
            length,
            clips,
            np.frombuffer(values, dtype=np.float64).reshape(-1, 2 + len(MODELS)),
        )
        verify(name, records[name], [part], matched)
        if name == "ednet":
            final.append(part)
        if name in EXTERNAL:
            extras.append(part)
        if name in HOLDOUT:
            fresh.append(part)
        if scope == "slp":
            subjects.append(part)
    del part, values
    for name, parts in [
        ("slp", subjects),
        ("external", extras),
        ("holdout", fresh),
        ("new", extras + fresh),
        ("all_new", extras + fresh + final),
    ]:
        verify(name, records[name], parts, matched)
    if matched is not None:
        if any(matched):
            raise ValueError("Unexpected rows remain in matched statistics")
        print("Matched cohorts, identical items and clustered intervals verified")
    if set(records) != {
        "as",
        "ct",
        *EXTERNAL,
        *HOLDOUT,
        "eedi_day",
        "slp",
        "external",
        "holdout",
        "new",
        "all_new",
        "ednet",
    }:
        raise ValueError("Unexpected dataset list")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("data", "extra", "out"):
        parser.add_argument("--" + arg, required=True, type=Path)
    parser.add_argument("--matched", action="store_true", help="Check risk_matched tables too")
    args = parser.parse_args()
    run(args.data, args.extra, args.out, args.matched)
