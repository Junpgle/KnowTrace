"""Reproduce five exploratory challengers on training/validation users only.

The deployed guard, its four inputs and the external evaluation remain frozen.
Only anonymous metrics leave this process.
"""

import argparse
from collections import deque
from math import log, log1p, sqrt
from pathlib import Path

import numpy as np
import pandas as pd
from knowtrace.guard import Account, Guard, bounded_prediction
from knowtrace.predictor import Learner

from .data import public
from .risk_stats import TOL
from .selection import write_csv

CASES = (
    "guard",
    "loss_response",
    "stronger_confidence",
    "preserve_surplus",
    "smaller_weight",
    "context_adjusted",
)


def odds(p):
    return log(p) - log1p(-p)


def examples(streams):
    """The contextual challenger learns a correction on the logit scale."""
    rows, design = [], []
    uid = 0
    for source, students in enumerate(streams):
        for seq in students.values():
            learner, guard, account = Learner(), Guard(), Account()
            last, residuals = {}, []
            hits = misses = run = 0
            for n, (skill, y) in enumerate(seq):
                tried, right = learner.history.get(skill, (0, 0))
                frequency = right / max(1, tried)
                pred = learner.predict(skill)
                p = pred["v2"]
                q = guard.predict(pred, account)[0]
                previous, answer = last.get(skill, (n, 0))
                same = skill in last and previous == n - 1
                feature = [
                    1,
                    odds(p),
                    not tried,
                    log1p(tried),
                    log1p(n),
                    log1p(len(learner.history)),
                    log1p(n - previous),
                    same,
                    hits > 0,
                    misses > 0,
                    min(6, hits) / 6,
                    min(6, misses) / 6,
                    log1p(hits),
                    log1p(misses),
                    min(run, 6) / 6 if same else 0,
                    (answer - p) if tried else 0,
                    (answer - p) if same else 0,
                    (frequency - p) if tried else 0,
                    (frequency - pred["history"]) if tried else 0,
                ]
                feature.extend(
                    odds(pred[m]) - odds(p)
                    for m in (
                        "pooled",
                        "history",
                        "fixed",
                        "shrink",
                        "independent",
                        "calibrated",
                        "offset",
                    )
                )
                feature.extend(
                    sum(residuals[-w:]) / max(1, min(n, w)) for w in (1, 3, 5, 10, 20, 50)
                )
                design.append(feature)
                rows.append(
                    (
                        uid,
                        source,
                        n,
                        y,
                        p,
                        pred[guard.proposal],
                        guard.proposal != "v2",
                        guard.pick(pred) != "v2",
                        q,
                    )
                )
                account.record(p, q, y)
                guard.observe(pred, y)
                learner.observe(skill, y)
                last[skill] = (n, y)
                residuals.append(y - p)
                hits, misses, run = (hits + 1) * y, (misses + 1) * (1 - y), run + 1 if same else 1
            uid += 1
    return pd.DataFrame(
        rows, columns=["uid", "source", "n", "y", "p", "alt", "proposed", "picked", "q"]
    ), np.array(design, dtype=float)


def fit(x, y, source):
    """Equal source weights and L2=0.01. v2 is an offset, not a new target."""
    weight = 0.5 / np.bincount(source)[source]
    ridge = 0.01 * np.eye(x.shape[1])
    ridge[0, 0] = 0
    beta = np.zeros(x.shape[1])
    for _ in range(20):
        p = 1 / (1 + np.exp(-x[:, 1] - x @ beta))
        grad = ridge @ beta + x.T @ ((p - y) * weight)
        hessian = ridge + (x.T * (p * (1 - p) * weight)) @ x
        step = np.linalg.solve(hessian, grad)
        beta -= step
        if np.linalg.norm(step) < 1e-8:
            return beta
    raise ArithmeticError("Context fit did not converge")


def contextual(train, x, valid, xv):
    # Only the added residual regression is cross-fitted. The released base
    # forecast already used these training users, so use validation to compare.
    y, source = train.y.to_numpy(), train.source.to_numpy()
    folds = np.random.default_rng(20261220).integers(0, 5, size=train.uid.nunique())[train.uid]
    logits = x[:, 1].copy()
    for k in range(5):
        keep = folds != k
        logits[~keep] += x[~keep] @ fit(x[keep], y[keep], source[keep])
    train["context"] = 1 / (1 + np.exp(-logits))
    valid["context"] = 1 / (1 + np.exp(-xv[:, 1] - xv @ fit(x, y, source)))


def losses_by_course(records):
    """All conditions are evaluated before adding this observation."""
    losses = []
    for _, frame in records.groupby("uid", sort=False):
        accounts = {method: Account() for method in CASES}
        recent = deque(maxlen=5)
        gain = squares = 0.0
        for r in frame.itertuples(index=False):
            use_context = (
                r.proposed and r.n >= 11 and sum(recent) > 0 and gain >= sqrt(max(1e-14, squares))
            )
            for method, a in accounts.items():
                q = r.p
                contextual_move = method == "context_adjusted" and use_context
                if r.picked or contextual_move:
                    target = r.context if contextual_move else r.alt
                    budget = a.allowance()
                    weight = 0.5
                    if method == "loss_response" and a.excess > 0:
                        budget = min(budget, 0.5 * budget + 0.01)
                    if method == "stronger_confidence" and (target - r.p) * (r.p - 0.5) > 0:
                        budget = min(budget, 0.05 + 0.5 * max(-a.excess, 0))
                    if method in ("preserve_surplus", "context_adjusted") and a.excess < -0.02:
                        budget = min(
                            budget, -a.excess * (0.75 if method == "preserve_surplus" else 0.90)
                        )
                    if method == "smaller_weight" and a.excess < 0:
                        weight = 0.25
                    q = bounded_prediction(r.p, target, weight, budget)[0]
                if method == "guard" and abs(r.q - q) > TOL:
                    raise AssertionError("Baseline disagrees with the application")
                a.record(r.p, q, r.y)
                if a.excess > min(0.002 * a.n, 0.005 * a.post_n) + 1e-10:
                    raise AssertionError("Risk threshold exceeded")
            d = (r.p - r.y) ** 2 - (r.context - r.y) ** 2
            gain += d
            squares += d * d
            recent.append(d)
        losses.append((frame.source.iloc[0], len(frame), *(accounts[m].excess for m in CASES)))
    return pd.DataFrame(losses, columns=["source", "n", *CASES])


def summarize(split, rows):
    result = []
    for method in CASES:
        delta = rows[method] / rows.n
        record = {"split": split, "method": method, "courses": len(rows), "n": int(rows.n.sum())}
        for name, part in zip(
            ("as", "ct"), (rows[rows.source == 0], rows[rows.source == 1]), strict=True
        ):
            record[name + "_gain"] = -part[method].sum() / part.n.sum()
        record.update(
            micro_gain=-rows[method].sum() / rows.n.sum(),
            macro_gain=-delta.mean(),
            mean_positive_excess=delta.clip(lower=0).mean(),
        )
        for name, t in (("", 0.0), ("_0001", 0.0001), ("_0005", 0.0005)):
            record["better" + name] = int((delta < -t - TOL).sum())
            record["worse" + name] = int((delta > t + TOL).sum())
        result.append(record)
    return result


def run(data, out):
    sets = [public(data, k) for k in ("as", "ct")]
    train, x = examples([d["train"] for d in sets])
    valid, xv = examples([d["valid"] for d in sets])
    contextual(train, x, valid, xv)
    records = []
    for split, rows in (("train", train), ("valid", valid)):
        records.extend(summarize(split, losses_by_course(rows)))
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / "risk_challengers.csv", records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    run(args.data, args.out)
