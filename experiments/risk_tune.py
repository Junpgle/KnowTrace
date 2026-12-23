"""Select risk controls on the original validation users only."""

import argparse
from dataclasses import asdict, replace
from itertools import product
from pathlib import Path

from knowtrace.guard import (
    BALANCED_RULE,
    DEFAULT_RULE,
    LIMIT,
    POST_LIMIT,
    STABLE_RULE,
    Account,
    Guard,
    Rule,
)
from knowtrace.predictor import Learner

from .data import public
from .selection import write_csv

TOL = 1e-12


def validation_rows(data):
    groups = []
    for name in ("as", "ct"):
        streams = public(data, name)["valid"]
        learners = []
        for responses in streams.values():
            learner = Learner()
            learners.append([(learner.observe(k, y), y) for k, y in responses])
        groups.append(learners)
    return groups


def measure(groups, rule, post_limit=None):
    after = []
    micro_gains, deltas = [], []
    for learners in groups:
        count = 0
        gain = 0.0
        for rows in learners:
            guard, account = Guard(rule or DEFAULT_RULE), Account(post_limit=post_limit)
            for pred, y in rows:
                p = pred[guard.proposal] if rule is None else guard.predict(pred, account)[0]
                account.record(pred["v2"], p, y)
                guard.observe(pred, y)
                if rule and account.excess > LIMIT * account.n + TOL:
                    raise ArithmeticError("Broken per-learner risk limit")
                if post_limit and account.excess > post_limit * account.post_n + TOL:
                    raise ArithmeticError("Broken post-change bound")
            if account.post_n:
                after.append(account.excess / account.post_n)
            count += account.n
            gain -= account.excess
            deltas.append(account.excess / account.n)
        micro_gains.append(gain / count)
    n = len(deltas)
    worse = sum(d > TOL for d in deltas)
    harm = sum(max(d, 0) for d in deltas) / n
    return {
        "as_gain": micro_gains[0],
        "ct_gain": micro_gains[1],
        "mean_gain": sum(micro_gains) / 2,
        "macro_gain": -sum(deltas) / n,
        "users": n,
        "worse": worse,
        "better": sum(d < -TOL for d in deltas),
        "positive_excess": harm,
        "maximum": max(deltas),
        "objective": worse / n + harm / LIMIT,
        "post_over_005": sum(x > 0.005 + TOL for x in after),
        "post_maximum": max(after, default=0.0),
    }


def eligible(row, old, protective):
    """Reject trivial no-switch policies before minimizing individual harm."""
    return (
        min(row["as_gain"], row["ct_gain"]) > 0
        and row["mean_gain"] >= (0.50 if protective else 0.80) * old["mean_gain"]
        and row["macro_gain"] >= (0.50 if protective else 0.75) * old["macro_gain"]
        and row["better"] >= (1.0 if protective else 0.75) * old["better"]
        and row["maximum"] <= LIMIT + TOL
    )


def tune(data, out):
    groups = validation_rows(data)
    old = measure(groups, None)
    print("old", old, flush=True)
    trials = []
    for args in product((1, 2), (0, 5, 10), (0.0, 0.75, 1.0, 1.25), (0.5, 0.75, 1.0)):
        rule = Rule(*args)
        row = measure(groups, rule)
        trials.append(
            {
                **asdict(rule),
                **row,
                "protective": eligible(row, old, True),
                "balanced": eligible(row, old, False),
            }
        )
    trials.sort(key=lambda t: (not t["protective"], t["objective"], -t["mean_gain"]))
    out.mkdir(exist_ok=True, parents=True)
    write_csv(out / "risk_validation.csv", trials)
    for name, rule in [("protective", STABLE_RULE), ("balanced", BALANCED_RULE)]:
        pool = [r for r in trials if r[name]]
        winner = min(pool, key=lambda t: (t["objective"], -t["mean_gain"]))
        print(name, "eligible", len(pool), "winner", winner)
        if any(winner[k] != v for k, v in asdict(rule).items()):
            raise ValueError("Revalidate the deployed rules before external testing")
    base = trials[0]
    # Follow-up exploration after the initial external evaluation. No external labels
    # enter this search. Reserve fresh datasets to evaluate the complete procedure.
    directions = []
    for window, threshold, weight in product(
        (3, 5, 10, 20, 50), (0.0, 0.05, 0.1, 0.15), (0.5, 0.75)
    ):
        rule = replace(STABLE_RULE, bias_window=window, min_bias=threshold, weight=weight)
        row = measure(groups, rule)
        ok = (
            min(row["as_gain"], row["ct_gain"]) > 0
            and row["mean_gain"] >= 0.75 * base["mean_gain"]
            and row["macro_gain"] >= 0.75 * base["macro_gain"]
            and row["better"] >= 0.90 * base["better"]
            and row["worse"] <= base["worse"]
            and row["maximum"] <= LIMIT + TOL
        )
        directions.append({**asdict(rule), **row, "eligible": ok})
    directions.sort(key=lambda t: (not t["eligible"], t["objective"], -t["mean_gain"]))
    write_csv(out / "risk_direction.csv", directions)
    print("direction", directions[0])
    if not directions[0]["eligible"] or any(
        directions[0][k] != v for k, v in asdict(DEFAULT_RULE).items()
    ):
        raise ValueError("The deployed correction is not the validation winner")
    # Sensitivity study. The second tolerance is the same 0.005 threshold
    # used to flag large regressions; after activation there is no warm-up credit.
    limits = [
        {"post_limit": limit, **measure(groups, DEFAULT_RULE, limit)}
        for limit in (None, 0.002, 0.003, POST_LIMIT)
    ]
    write_csv(out / "risk_limits.csv", limits)
    print("post-change bound", limits[-1])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    tune(args.data, args.out)
