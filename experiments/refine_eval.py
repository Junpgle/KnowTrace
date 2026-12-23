"""Matched, time-ordered evaluation of fixed v2, the guard, v3 and v4.

From the project root with PYTHONPATH=backend and requirements-refine.txt:
    python -m experiments.refine_eval CACHE PRACTICE --mode crossfit
    python -m experiments.refine_eval CACHE PRACTICE --mode transfer
    python -m experiments.refine_eval CACHE PRACTICE --mode reserve --reserve RESERVED

CACHE, PRACTICE and RESERVED are temporary directories built by equal_replay,
practice_replay and reserve_data respectively. Only aggregate scores leave RAM.
The 'switch' key is the new v4 arm. The production evaluation never fits a model.
"""

import argparse
import json
from hashlib import sha256
from pathlib import Path

import numpy as np
from knowtrace import refine
from knowtrace.switch import TOL, WEIGHTS
from knowtrace.switch_tree import MODEL_FILE, forest

from . import reserve_data
from .equal_data import (
    CONFIRM,
    EDNET_FINAL,
    FRESH,
    JUNYI_FINAL,
    PRECHECK,
    REFERENCE,
    VALID,
)
from .equal_fit import FOLDS, calibrators, fit, predict, training_table
from .equal_replay import SOURCES, fingerprint
from .equal_score import Trajectories, evaluate, simulate
from .practice_replay import part
from .refine_fit import KEYS, TRAINING, Training, anchor, design, estimate, verify_fit

SUBJECTS = tuple(k for k in REFERENCE if k.startswith("slp_"))
FAMILIES = {
    "assist15": ("assist15", "challenge", "as_train"),
    "challenge": ("assist15", "challenge", "as_train"),
    "slp": SUBJECTS,
    "ednet": ("ednet", "ed1"),
    "statics": ("statics",),
    "forget": ("forget",),
    "eedi": ("eedi",),
    "junyi": ("junyi_train",),
}
SPLITS = {
    "crossfit": REFERENCE,
    "transfer": REFERENCE,
    "development": (*VALID, *FRESH, "junyi", *PRECHECK, "as", "ct"),
    "earlier": CONFIRM,
    "reserve": reserve_data.NAMES,
}


def check_people(cache, reserve=None):
    """Validate all learners, including students who never switched."""
    seen = {}
    for key in (*SOURCES, *(reserve_data.NAMES if reserve is not None else ())):
        sealed = key in reserve_data.NAMES
        folder = reserve if sealed else cache
        with np.load(folder / (key + ".npz"), allow_pickle=False) as f:
            if str(f["name"]) != key or str(f["version"]) != (
                reserve_data.version() if sealed else fingerprint()
            ):
                raise ValueError("Stale or mismatched split")
            users = set(f["user"].tolist())
            if len(users) != len(f["user"]):
                raise ValueError(f"Duplicate learner within {key}")
        for before, prior in seen.items():
            if key in SUBJECTS and before in SUBJECTS:
                continue
            if {key, before} == {"eedi", "eedi_day"}:
                continue
            if not users.isdisjoint(prior):
                raise ValueError(f"Overlapping learners in {key} and {before}")
        seen[key] = users
    if not seen["eedi_day"] <= seen["eedi"]:
        raise ValueError("Unexpected learners in alternate Eedi grouping")
    return {key: len(users) for key, users in seen.items()}


def portable(rows, x):
    runtime = forest()
    if runtime.keys != KEYS:
        raise ValueError("Feature order differs from installed tree")
    up, logit = anchor(rows)
    result = np.empty(len(rows))
    for i in range(0, len(rows), 8192):
        block = x[i : i + 8192].tolist()
        result[i : i + len(block)] = np.fromiter((runtime.margin(row) for row in block), float)
    q = 1 / (1 + np.exp(-np.clip(logit + result, -25, 25)))
    return np.where(up, q, 1 - q)


def replay(data, linear, tree):
    rows = data["items"]
    if not len(rows) or not np.array_equal(
        np.bincount(rows[:, 0].astype(int), minlength=len(data["pairs"])), data["pairs"][:, 5]
    ):
        raise ArithmeticError("Inconsistent baseline question set")
    p = rows[:, 5]
    if np.any(abs(rows[:, 7] - p) <= TOL):
        raise ArithmeticError("A guard decision left v2 unchanged on a matched question")
    v3, _, _ = simulate(rows, linear)
    q, limited, reversed_direction = simulate(rows, refine.blend(linear, tree), "refine")
    # Both simulations fail on any missing or additional change. The eligibility
    # gate is identical, including on questions excluded from the matched set.
    return Trajectories(
        data["user"],
        data["pairs"],
        rows,
        {"v2": p, "raw": rows[:, 6], "guard": rows[:, 7], "v3": v3, "switch": q},
        limited,
        reversed_direction,
        int(data["raw"]),
    )


def run(cache, practice, mode, reserve=None, repeats=2000):
    if mode == "reserve" and reserve is None:
        raise ValueError("Pass --reserve for independent confirmation")
    check_people(cache, reserve if mode == "reserve" else None)
    results = {}
    parts = {}

    def record(name, data, *, detailed=False):
        values = evaluate(data, repeats if detailed else 0, strata=detailed)
        same = values["same_items"]
        scores = same["models"]
        if any(scores[key]["changes"] != same["n"] for key in ("guard", "v3", "switch")):
            raise ArithmeticError("Mismatch between actual switches")
        results[name] = values
        print(
            name,
            same["n"],
            *(f"{scores[key]['macro_brier']:.7f}" for key in ("v2", "guard", "v3", "switch")),
            *(scores[key]["people_better"] for key in ("guard", "v3", "switch")),
            flush=True,
        )

    def combine(name, keys, detailed=False):
        record(name, Trajectories.combine([parts[k] for k in keys]), detailed=detailed)

    if mode == "crossfit":
        cv, _, _ = calibrators(cache)
        training = Training.load(cache, practice)
        verify_fit(training, training.fit())
        trees = [training.fit(fold=i) for i in range(FOLDS)]
    elif mode == "transfer":
        training = Training.load(cache, practice)
        table = training_table(cache)
        if not np.array_equal(table["user"], training.people):
            raise ValueError("Training orders differ")
        fits = {}
    else:
        weights = np.array(list(WEIGHTS.values()))

    for key in SPLITS[mode]:
        data = part(cache, reserve, key)
        rows = data["items"]
        x = design(data, practice, key)
        if mode == "crossfit":
            folds = data["user"][rows[:, 0].astype(int)] % FOLDS
            linear = predict(data, cv, crossfit=True)
            tree = np.empty(len(rows))
            for fold, booster in enumerate(trees):
                test = folds == fold
                if test.any():
                    tree[test] = estimate(booster, rows[test], x[test])
        elif mode == "transfer":
            excluded = FAMILIES["slp" if key in SUBJECTS else key]
            if excluded not in fits:
                mask = training.include(omit=excluded)
                fits[excluded] = (fit(table, mask), training.fit(omit=excluded))
            beta, booster = fits[excluded]
            linear = predict(data, beta, crossfit=False)
            tree = estimate(booster, rows, x)
        else:
            if key in TRAINING:
                raise ValueError("Production evaluation cannot reuse fitting learners")
            linear = predict(data, weights, crossfit=False)
            tree = portable(rows, x)
        parts[key] = replay(data, linear, tree)
        record(key, parts[key])
        del data, x

    if mode in ("crossfit", "transfer"):
        combine("slp", SUBJECTS)
        combine("all_new", REFERENCE, True)
    elif mode == "development":
        combine("ednet_extra", FRESH)
        combine("valid", VALID)
        combine("before", PRECHECK)
        combine("as_ct", ("as", "ct"))
    elif mode == "earlier":
        combine("ednet_confirm", EDNET_FINAL)
        combine("junyi_confirm", JUNYI_FINAL)
        combine("confirm", CONFIRM, True)
    else:
        combine("ednet_reserved", reserve_data.EDNET, True)
        combine("junyi_reserved", reserve_data.JUNYI, True)
        combine("reserved", reserve_data.NAMES, True)
    return {
        "policy": refine.POLICY,
        "tree_sha256": sha256(MODEL_FILE.read_bytes()).hexdigest(),
        "policy_sha256": sha256(Path(refine.__file__).read_bytes()).hexdigest(),
        "mode": mode,
        "repetitions": repeats,
        "datasets": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument("practice", type=Path)
    parser.add_argument("--mode", choices=SPLITS, required=True)
    parser.add_argument("--reserve", type=Path)
    parser.add_argument("--repeats", type=int, default=2000)
    parser.add_argument("--output", type=Path, help="Optional new JSON file of aggregate scores")
    args = parser.parse_args()
    if args.repeats < 0:
        parser.error("Repetitions must be nonnegative")
    metrics = run(args.cache, args.practice, args.mode, args.reserve, args.repeats)
    if args.output:
        with args.output.open("x", encoding="utf-8") as out:
            json.dump(metrics, out, allow_nan=False)
