"""Training estimators and validation-only model selection."""

from collections import defaultdict
from itertools import product

import numpy as np
from knowtrace.predictor import (
    Learner,
    Offset,
    calibrated,
    combine,
    log_ratio_step,
    metrics,
)


def fit(streams):
    """Training-only maximum likelihood grid fit, with 30 global pseudo-items per skill."""
    seq = defaultdict(list)
    for user, rows in streams.items():
        for k, y in rows:
            seq[user, k].append(y)
    grid = np.array(
        list(
            product(
                [0.05, 0.2, 0.5, 0.8, 0.95],
                [0.01, 0.05, 0.15, 0.3],
                [0.05, 0.15, 0.25, 0.45],
                [0.03, 0.1, 0.2, 0.35],
            )
        )
    )
    initial, learn, guess, slip = grid.T
    ids = {k: i for i, k in enumerate(dict.fromkeys(k for u, k in seq))}
    losses = np.zeros((len(ids), len(grid)))
    sizes = np.zeros(len(ids))
    # Group equal answer prefixes. The same BKT state is shared until a branch.
    for k, i in ids.items():
        paths = [v for (u, s), v in seq.items() if s == k]
        sizes[i] = sum(map(len, paths))
        todo = [(initial, paths, 0)]
        while todo:
            state, group, depth = todo.pop()
            yes = state * (1 - slip)
            no = state * slip
            pos = yes + (1 - state) * guess
            neg = no + (1 - state) * (1 - guess)
            for y in (0, 1):
                child = [x for x in group if x[depth] == y]
                if not child:
                    continue
                chance = pos if y else neg
                losses[i] -= len(child) * np.log(chance)
                remaining = [x for x in child if len(x) > depth + 1]
                if remaining:
                    post = (yes if y else no) / chance
                    todo.append((post + (1 - post) * learn, remaining, depth + 1))
    if not np.isfinite(losses).all():
        raise ValueError("Non-finite training likelihood")
    pooled = losses.sum(axis=0) / sizes.sum()
    common = grid[pooled.argmin()].tolist()
    known = {k: grid[(losses[i] + 30 * pooled).argmin()].tolist() for k, i in ids.items()}
    return common, known


def predict(streams, fitted=None, share=0.02):
    records = []
    for user, rows in streams.items():
        learner = Learner(share)
        states = {}
        for pos, (k, y) in enumerate(rows):
            cold = k not in learner.history
            pred = learner.observe(k, y)
            if fitted:
                common, known = fitted
                for label, pars in (("fit_global", common), ("fit_skill", known.get(k, common))):
                    p0, t, g, s = pars
                    p = states.get((label, k), p0)
                    q = p * (1 - s) + (1 - p) * g
                    pred[label] = q
                    post = p * (1 - s) / q if y else p * s / (p * s + (1 - p) * (1 - g))
                    states[label, k] = post + (1 - post) * t
            records.append((user, cold, pos, y, pred))
    return records


def score(records, models=None):
    if not records:
        return {}
    return {m: metrics([(r[4][m], r[3]) for r in records]) for m in models or records[0][4]}


def train_stack(datasets, share, penalty=0.002):
    """Balanced domain weights, L2-penalized logistic calibration on TRAIN users only."""
    from knowtrace.predictor import features

    blocks = []
    for ds in datasets:
        rows = predict(ds["train"], share=share)
        X = np.array([features(r[4], r[1]) for r in rows])
        y = np.array([r[3] for r in rows])
        blocks.append((X, y))
    beta = np.zeros(X.shape[1])
    ridge = penalty * np.eye(len(beta))
    ridge[0, 0] = 0
    for _ in range(40):
        grad = ridge @ beta
        hessian = ridge.copy()
        for x, y in blocks:
            p = 1 / (1 + np.exp(-(x @ beta)))
            scale = len(blocks) * len(y)
            grad += x.T @ (p - y) / scale
            hessian += (x.T * (p * (1 - p))) @ x / scale
        delta = np.linalg.solve(hessian, grad)
        beta -= delta
        if np.linalg.norm(delta) < 1e-9:
            return beta.round(10).tolist()
    raise RuntimeError("Calibration failed to converge")


def select(datasets):
    """Sequentially select the common hyperparameters by mean validation log loss."""

    def ranking(losses):
        mean = {k: sum(v.values()) / len(v) for k, v in losses.items()}
        return min(mean, key=mean.get)

    shares = {}
    for share in (0.0, 0.005, 0.02, 0.08):
        shares[share] = {}
        for name, ds in datasets.items():
            records = predict(ds["valid"], share=share)
            shares[share][name] = score(records, ["blend"])["blend"]["logloss"]
    share = ranking(shares)
    coeff = train_stack(list(datasets.values()), share)
    models = {}
    for name, ds in datasets.items():
        rows = predict(ds["valid"], share=share)
        for _, cold, pos, y, pr in rows:
            if pos == 0:
                offsets = {k: Offset(k) for k in (0.25, 1, 4, 16)}
            base = calibrated(pr, cold, coeff)
            pr["calibrated"] = base
            for k, learner in offsets.items():
                pr[k] = learner.predict(base)
                learner.update(pr[k], y)
        models[name] = rows

    def compare(grid):
        return {
            k: {name: score(rows, [k])[k]["logloss"] for name, rows in models.items()} for k in grid
        }

    offsets = compare(["calibrated", 0.25, 1, 4, 16])
    precision = ranking(offsets)
    for rows in models.values():
        for _, _, pos, y, pr in rows:
            if pos == 0:
                ratio = 0.0
            for gate in (0.0, 0.01, 0.05, 0.2, 0.5):
                pr[("gate", gate)] = (
                    combine(pr[precision], pr["history"], ratio, gate) if gate else pr[precision]
                )
            ratio += log_ratio_step(pr["history"], pr[precision], y)
    gates = {
        key[1]: v for key, v in compare([("gate", g) for g in (0.0, 0.01, 0.05, 0.2, 0.5)]).items()
    }
    return {
        "shares": shares,
        "offsets": offsets,
        "gates": gates,
        "chosen": [share, precision, ranking(gates)],
    }, coeff
