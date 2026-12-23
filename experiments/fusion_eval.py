"""Prospective, paired evaluation of the fixed fusion policy.

From the project root with PYTHONPATH=backend and requirements-refine.txt:
  python -m experiments.fusion_eval CACHE PRACTICE --mode crossfit
  python -m experiments.fusion_eval CACHE PRACTICE --mode transfer
  python -m experiments.fusion_eval CACHE PRACTICE --mode reserve --reserve RESERVED
  python -m experiments.fusion_eval CACHE PRACTICE --mode year --reserve RESERVED --external X --year Y

Build X and Y with external_data and year_data. "switch" always means v5 here.
Only crossfit and transfer refit models. Other modes run packaged coefficients
and trees, never fitting or reusing their learners. Earlier checks are included
for reproducibility. Year is the prospective test for this policy.
"""

import argparse
import json
from hashlib import sha256
from pathlib import Path

import numpy as np
from knowtrace import fusion
from knowtrace.switch import WEIGHTS
from knowtrace.switch_tree import MODEL_FILE

from . import external_data, reserve_data, year_data
from .equal_data import CONFIRM, FRESH, REFERENCE, VALID
from .equal_fit import FOLDS, calibrators, fit, predict, training_table
from .equal_score import Trajectories
from .external_eval import check_split, compare, summary
from .fusion_fit import FIT_SOURCES, Dataset
from .fusion_fit import estimate as fusion_estimate
from .practice_replay import part
from .refine_eval import FAMILIES, SUBJECTS, check_people, portable
from .refine_fit import COLUMNS, KEYS, Training, design, estimate

PARTS = {
    "crossfit": (*REFERENCE, *FRESH),
    "transfer": REFERENCE,
    "development": (*VALID, "junyi"),
    "earlier": CONFIRM,
    "reserve": reserve_data.NAMES,
    "external": external_data.NAMES,
    "year": year_data.NAMES,
}


def bundled(rows, x):
    if any(model.keys != KEYS for model in fusion.models().values()):
        raise ValueError("Installed feature order mismatch")
    if x.shape != (len(rows), len(KEYS)) or not np.isfinite(x).all():
        raise ValueError("Missing or invalid practice context")
    result = np.empty(len(rows))
    for i in range(0, len(rows), 8192):
        features = x[i : i + 8192].tolist()
        result[i : i + len(features)] = np.fromiter(
            (
                fusion.probability(float(r[5]), r[6] > r[5], values)
                for r, values in zip(rows[i : i + len(features)], features, strict=True)
            ),
            float,
        )
    return result


def evaluate(data, matrix, weights, old=None, new=None):
    rows = data["items"]
    linear = predict(data, weights, crossfit=False)
    if old is None and new is None:
        previous = portable(rows, matrix)
        current = bundled(rows, matrix)
    else:
        previous = estimate(old, rows, matrix)
        current = fusion_estimate(new, rows, matrix)
    return compare(data, linear, previous, alternative=current)


def validation(cache, practice, mode):
    training = Training.load(cache, practice)
    current = Dataset.load(cache, practice)
    weights = np.array(list(WEIGHTS.values()))
    if mode == "transfer":
        table = training_table(cache)
        if not np.array_equal(table["user"], training.people):
            raise ValueError("Different training populations for prior calibrators")
        for omit in sorted(set(FAMILIES.values())):
            held = [k for k in omit if k in REFERENCE]
            if not held:
                continue
            # All extra practice data from this same source must also stay out.
            exclude = (*omit, *FRESH) if "ednet" in omit else omit
            beta = fit(table, training.include(omit=omit))
            old = training.fit(omit=omit)
            new = current.fit(omit=exclude)
            for key in held:
                data = part(cache, None, key)
                yield key, evaluate(data, design(data, practice, key), beta, old, new)
        return

    cv, _, _ = calibrators(cache)
    models = [(training.fit(fold=i), current.fit(fold=i)) for i in range(FOLDS)]
    full = training.fit()
    for key in PARTS["crossfit"]:
        data = part(cache, None, key)
        matrix = design(data, practice, key)
        rows = data["items"]
        folds = data["user"][rows[:, 0].astype(int)] % FOLDS
        reference = key in REFERENCE
        linear = predict(data, cv if reference else weights, crossfit=reference)
        previous, current_tree = np.empty(len(rows)), np.empty(len(rows))
        for fold, (old, new) in enumerate(models):
            keep = folds == fold
            if keep.any():
                previous[keep] = estimate(old if reference else full, rows[keep], matrix[keep])
                current_tree[keep] = fusion_estimate(new, rows[keep], matrix[keep])
        yield key, compare(data, linear, previous, alternative=current_tree)


def production(cache, practice, mode, reserve, external, year):
    weights = np.array(list(WEIGHTS.values()))
    for key in PARTS[mode]:
        if key in FIT_SOURCES:
            raise ValueError("Cannot test an installed model on a development learner")
        if mode in ("external", "year"):
            data = (
                year_data.read(year, key)
                if mode == "year"
                else external_data.read_external(external, key)
            )
            matrix = np.column_stack((data["x"][:, COLUMNS], data["practice"]))
        else:
            data = part(cache, reserve, key)
            matrix = design(data, practice, key)
        yield key, evaluate(data, matrix, weights)
        del data, matrix


def check_conditions(same):
    """Predeclared primary endpoints on the union of the new cohorts."""
    scores = same["models"]
    current = scores["switch"]
    out = {}
    for key in ("v2", "v4", "v41"):
        other = scores[key]
        out[key] = {
            "lower_micro": current["brier"] < other["brier"],
            "lower_macro": current["macro_brier"] < other["macro_brier"],
        }
        if key != "v2":
            out[key].update(
                maintained_people=current["people_better"] >= other["people_better"],
                no_more_large_losses=current["people_over_002"] <= other["people_over_002"],
            )
    return out


def run(cache, practice, mode, *, reserve=None, external=None, year=None, repeats=2000):
    if mode in ("reserve", "external", "year") and reserve is None:
        raise ValueError("Pass --reserve to verify disjoint learners")
    if mode in ("external", "year"):
        if external is None or (mode == "year" and year is None):
            raise ValueError("Missing test caches")
        check_split(cache, reserve, external, year if mode == "year" else None)
    else:
        check_people(cache, reserve)
    if repeats < 0:
        raise ValueError("Negative resampling count")
    chunks = {}
    sets = {}

    def record(key, group, iterations=0):
        values = summary(group, iterations)
        same = values["same_items"]
        metrics = same["models"]
        sets[key] = values
        print(
            key,
            same["n"],
            same["people"],
            *(
                f"{metrics[k]['macro_brier']:.7f}/{metrics[k]['brier']:.7f}/{metrics[k]['people_better']}/{metrics[k]['people_over_002']}"
                for k in ("v2", "v3", "v4", "v41", "switch")
            ),
            flush=True,
        )

    def merge(key, names):
        record(key, Trajectories.combine([chunks[k] for k in names]), repeats)

    stream = (
        validation(cache, practice, mode)
        if mode in ("crossfit", "transfer")
        else production(cache, practice, mode, reserve, external, year)
    )
    for key, group in stream:
        chunks[key] = group
        record(key, group)
    if set(chunks) != set(PARTS[mode]):
        raise ArithmeticError("Incomplete cohort")
    if mode in ("crossfit", "transfer"):
        merge("slp", SUBJECTS)
        merge("reference", REFERENCE)
        if mode == "crossfit":
            merge("extra", FRESH)
    elif mode == "year":
        merge("ednet", year_data.EDNET)
        for name in year_data.MATH:
            merge(name, [k for k, (label, _) in year_data.KDD.items() if label == name])
        merge("tutors", year_data.KDD)
    elif mode == "external":
        merge("ednet", external_data.EDNET)
        merge("tutors", external_data.KDD)
    elif mode == "reserve":
        merge("ednet", reserve_data.EDNET)
        merge("junyi_combined", reserve_data.JUNYI)
    merge(mode, PARTS[mode])
    files = [MODEL_FILE, Path(fusion.__file__), *(fusion.model_path(k) for k in fusion.MODELS)]
    result = {
        "switch": fusion.POLICY,
        "mode": mode,
        "repetitions": repeats,
        "datasets": sets,
        "sha256": {path.name: sha256(path.read_bytes()).hexdigest() for path in files},
    }
    if mode == "year":
        result["acceptance"] = check_conditions(sets[mode]["same_items"])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument("practice", type=Path)
    parser.add_argument("--mode", choices=PARTS, required=True)
    for key in ("reserve", "external", "year", "output"):
        parser.add_argument("--" + key, type=Path)
    parser.add_argument("--repeats", type=int, default=2000)
    args = parser.parse_args()
    result = run(
        args.cache,
        args.practice,
        args.mode,
        reserve=args.reserve,
        external=args.external,
        year=args.year,
        repeats=args.repeats,
    )
    if args.output:
        with args.output.open("x") as out:
            json.dump(result, out, allow_nan=False)
