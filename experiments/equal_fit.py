"""Ridge logistic adjustment trained only on rows where the guard makes a change."""

import argparse
import json
from pathlib import Path

import numpy as np
from knowtrace.switch import WEIGHTS

from .equal_data import REFERENCE, TRAIN
from .equal_replay import read

FOLDS = 5
ALPHA = 0.35
JUNYI_WEIGHT = 0.50
PILOT_FEATURES = 157
PENALTY = 0.0003
PRECISION = 10


def training_table(cache, *, pilot=False):
    source_names = (*REFERENCE, *TRAIN) if pilot else (*REFERENCE, *TRAIN, "junyi_train")
    data = [read(cache, key) for key in source_names]
    scale = []
    source_index = []
    counts, users, anchor, outcomes, reference = [], [], [], [], []
    for i, part in enumerate(data):
        rows = part["items"]
        group = rows[:, 0].astype(int)
        scale.append(np.full(len(rows), JUNYI_WEIGHT if source_names[i] == "junyi_train" else 1.0))
        source_index.append(np.full(len(rows), i))
        counts.append(part["pairs"][group, 5])
        users.append(part["user"][group])
        up = rows[:, 6] > rows[:, 5]
        anchor.append(np.where(up, rows[:, 5], 1 - rows[:, 5]))
        outcomes.append(np.where(up, rows[:, 8], 1 - rows[:, 8]))
        reference.append(np.full(len(rows), i < len(REFERENCE)))
    return {
        "x": np.concatenate([d["x"][:, :PILOT_FEATURES] if pilot else d["x"] for d in data]),
        "scale": np.concatenate(scale),
        "source": np.concatenate(source_index),
        "count": np.concatenate(counts),
        "user": np.concatenate(users),
        "anchor": np.concatenate(anchor),
        "target": np.concatenate(outcomes),
        "reference": np.concatenate(reference),
    }


def loss_weights(count, alpha=ALPHA, scale=None):
    # k is the size of a TRAINING group, never a live predictor input.
    # Normalize *after* splitting, without using even the size of a held-out fold.
    if not len(count) or not np.all(np.isfinite(count) & (count >= 1)) or not 0 <= alpha <= 1:
        raise ValueError("Invalid training group sizes or weight")
    if scale is None:
        scale = np.ones(len(count))
    if scale.shape != count.shape or not np.all(np.isfinite(scale) & (scale > 0)):
        raise ValueError("Invalid source weights")
    inverse = scale / count
    return alpha * inverse / inverse.sum() + (1 - alpha) * scale / scale.sum()


def fit(table, mask, alpha=ALPHA, penalty=PENALTY):
    x = table["x"][mask]
    y = table["target"][mask]
    anchor = np.clip(table["anchor"][mask], 1e-12, 1 - 1e-12)
    offsets = np.log(anchor / (1 - anchor))
    weights = loss_weights(table["count"][mask], alpha, table["scale"][mask])
    coefficients = np.zeros(x.shape[1])
    ridge = penalty * np.eye(len(coefficients))
    for _ in range(30):
        p = 1 / (1 + np.exp(-np.clip(offsets + x @ coefficients, -25, 25)))
        grad = x.T @ (weights * (y - p)) - penalty * coefficients
        hessian = x.T @ ((weights * p * (1 - p))[:, None] * x) + ridge
        step = np.linalg.solve(hessian, grad)
        coefficients += step
        if np.max(np.abs(step)) < 1e-10:
            return np.round(coefficients, PRECISION)
    raise ArithmeticError("No convergence in the switch calibrator")


def calibrators(cache, alpha=ALPHA, *, verify=True, pilot=False, penalty=PENALTY):
    if pilot:
        alpha, penalty = 0.25, 0.001
    data = training_table(cache, pilot=pilot)
    folds = data["user"] % FOLDS
    weights = []
    info = []
    for fold in range(FOLDS):
        hold = (folds == fold) & data["reference"]
        train = ~hold
        if np.intersect1d(data["user"][train], data["user"][hold]).size:
            raise ValueError("A test learner has entered the training fold")
        weights.append(fit(data, train, alpha, penalty))
        info.append(
            {
                "fold": fold,
                "fit_items": int(train.sum()),
                "test_items": int(hold.sum()),
                "held_out_learners": len(np.unique(data["user"][hold])),
            }
        )
    production = fit(data, np.ones(len(folds), dtype=bool), alpha, penalty)
    if (
        verify
        and not pilot
        and alpha == ALPHA
        and penalty == PENALTY
        and not np.allclose(production, np.array(list(WEIGHTS.values())), rtol=0, atol=1.01e-10)
    ):
        raise ValueError("Application coefficients differ from the reproduced fit")
    return np.array(weights), production, info


def predict(part, weights, *, crossfit):
    # The reference study uses individual out-of-fold models, the additional
    # checks and application use the same single frozen vector on every learner.
    rows = part["items"]
    design = part["x"][:, : weights.shape[-1]]
    if crossfit:
        folds = part["user"][rows[:, 0].astype(int)] % FOLDS
        scores = np.zeros(len(rows))
        for fold in range(FOLDS):
            mask = folds == fold
            scores[mask] = design[mask] @ weights[fold]
    else:
        scores = design @ weights
    up = rows[:, 6] > rows[:, 5]
    p = np.clip(np.where(up, rows[:, 5], 1 - rows[:, 5]), 1e-12, 1 - 1e-12)
    z = np.clip(np.log(p / (1 - p)) + scores, -25.0, 25.0)
    q = 1 / (1 + np.exp(-z))
    return np.where(up, q, 1 - q)


def as_python(params):
    lines = [
        '"""Frozen logistic residual calibrator. Regenerate with experiments.equal_fit."""',
        "",
        "# No source, student, course or knowledge-point identifiers in the feature vector.",
        "WEIGHTS = {",
    ]
    lines.extend(f'    "{k}": {v},' for k, v in zip(WEIGHTS, params.tolist(), strict=True))
    return "\n".join([*lines, "}", ""])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument(
        "--export", type=Path, help="Write a freshly fitted Python module to a NEW file"
    )
    args = parser.parse_args()
    _, production, info = calibrators(args.cache, verify=args.export is None)
    if args.export:
        with args.export.open("x", encoding="utf-8") as f:
            f.write(as_python(production))
    print(json.dumps(info, indent=2))
