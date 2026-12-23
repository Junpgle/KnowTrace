"""Train, export and check the switch residual model on development learners only.

Use PYTHONPATH=backend and experiments/requirements-refine.txt. Input directories
are built by experiments.equal_replay and experiments.practice_replay. This
module never reads a validation or confirmation partition during fitting.
"""

import argparse
import json
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

import lightgbm as lgb
import numpy as np
from knowtrace.switch import WEIGHTS
from knowtrace.switch_tree import BASE_KEYS, MODEL_FILE, Forest

from .equal_data import REFERENCE, TRAIN
from .equal_fit import ALPHA, FOLDS, JUNYI_WEIGHT, loss_weights
from .equal_replay import read
from .practice_replay import PRACTICE_KEYS, read_features

TRAINING = (*REFERENCE, *TRAIN, "junyi_train")
KEYS = (*BASE_KEYS, *PRACTICE_KEYS)
COLUMNS = [tuple(WEIGHTS).index(k) for k in BASE_KEYS]
ROUNDS = 320
PARAMETERS = {
    "objective": "binary",
    "boost_from_average": False,
    "learning_rate": 0.065,
    "num_leaves": 32,
    "min_data_in_leaf": 180,
    "lambda_l2": 15,
    "max_depth": 6,
    "max_bin": 127,
    "verbosity": -1,
    "num_threads": 3,
    "deterministic": True,
    "force_col_wise": True,
    "feature_fraction": 0.85,
    "seed": 372,
}


def design(part, practice, name):
    rows = part["items"]
    extra = read_features(practice, name, rows)
    x = np.column_stack((part["x"][:, COLUMNS], extra))
    if x.shape != (len(rows), len(KEYS)) or not np.isfinite(x).all():
        raise ValueError("Invalid design matrix")
    return np.ascontiguousarray(x)


def anchor(rows):
    up = rows[:, 6] > rows[:, 5]
    p = np.where(up, rows[:, 5], 1 - rows[:, 5])
    if not (np.isfinite(p) & (p > 0) & (p < 1)).all():
        raise ValueError("A v2 probability is outside the open unit interval")
    return up, np.log(p / (1 - p))


def estimate(model, rows, x):
    up, offset = anchor(rows)
    residual = model.predict(x, raw_score=True, num_threads=3)
    probabilities = 1 / (1 + np.exp(-np.clip(offset + residual, -25, 25)))
    return np.where(up, probabilities, 1 - probabilities)


@dataclass
class Training:
    features: np.ndarray
    target: np.ndarray
    offsets: np.ndarray
    people: np.ndarray
    counts: np.ndarray
    scale: np.ndarray
    sources: np.ndarray

    @classmethod
    def load(cls, cache, practice):
        blocks = []
        for key in TRAINING:
            part = read(cache, key)
            rows = part["items"]
            group = rows[:, 0].astype(int)
            up, offset = anchor(rows)
            blocks.append(
                (
                    design(part, practice, key),
                    np.where(up, rows[:, 8], 1.0 - rows[:, 8]),
                    offset,
                    part["user"][group],
                    part["pairs"][group, 5],
                    np.full(len(rows), JUNYI_WEIGHT if key == "junyi_train" else 1.0),
                    np.full(len(rows), key),
                )
            )
        return cls(*(np.concatenate(values) for values in zip(*blocks, strict=True)))

    def include(self, *, fold=None, omit=()):
        if fold is None:
            return ~np.isin(self.sources, omit)
        if omit or not 0 <= fold < FOLDS:
            raise ValueError("Choose one exclusion scheme")
        return ~((self.people % FOLDS == fold) & np.isin(self.sources, REFERENCE))

    def fit(self, *, fold=None, omit=(), alpha=ALPHA, params=None, rounds=ROUNDS):
        keep = self.include(fold=fold, omit=omit)
        if np.intersect1d(self.people[keep], self.people[~keep]).size:
            raise ValueError("Held-out learner entered training")
        # Counts affect only the training loss, after whole-person exclusions.
        weights = loss_weights(self.counts[keep], alpha, self.scale[keep]) * int(keep.sum())
        train = lgb.Dataset(
            self.features[keep],
            label=self.target[keep],
            init_score=self.offsets[keep],
            weight=weights,
        )
        return lgb.train(
            dict(PARAMETERS if params is None else params), train, num_boost_round=rounds
        )


def serialize(booster):
    """Retain numeric splits and leaf log-odds only. No native library at runtime."""

    def compact(node):
        if "leaf_value" in node:
            return node["leaf_value"]
        if node["decision_type"] != "<=":
            raise ValueError("Only ordered splits on finite values are supported")
        return [
            node["split_feature"],
            node["threshold"],
            compact(node["left_child"]),
            compact(node["right_child"]),
        ]

    info = booster.dump_model()
    if info["num_tree_per_iteration"] != 1 or info["average_output"]:
        raise ValueError("Expected a binary additive model")
    nodes = [
        json.dumps(compact(t["tree_structure"]), allow_nan=False, separators=(",", ":"))
        for t in info["tree_info"]
    ]
    header = '{"format":1,"keys":' + json.dumps(KEYS, separators=(",", ":"))
    return (header + ',"trees":[\n' + ",\n".join(nodes) + "\n]}\n").encode("ascii")


def check_export(booster, payload, matrix):
    portable = Forest.load(payload)
    if portable.keys != KEYS:
        raise ValueError("Invalid feature order")
    expected = booster.predict(matrix, raw_score=True, num_threads=3)
    actual = np.fromiter((portable.margin(row) for row in matrix.tolist()), dtype=float)
    if not np.allclose(expected, actual, atol=1e-12, rtol=0):
        raise ArithmeticError("Exported and native tree predictions disagree")
    return float(np.max(np.abs(actual - expected)))


def verify_fit(table, model, export=None):
    payload = serialize(model)
    if export is None and payload != MODEL_FILE.read_bytes():
        raise ValueError("The installed tree differs from this fit")
    worst = max(
        check_export(model, payload, table.features[i : i + 8192])
        for i in range(0, len(table.target), 8192)
    )
    if export is not None:
        with export.open("xb") as out:
            out.write(payload)
    print(
        "training rows",
        len(table.target),
        "max margin error",
        worst,
        sha256(payload).hexdigest(),
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument("practice", type=Path)
    parser.add_argument(
        "--export", type=Path, help="Export to a new file instead of checking the packaged tree"
    )
    args = parser.parse_args()
    data = Training.load(args.cache, args.practice)
    verify_fit(data, data.fit(), args.export)
