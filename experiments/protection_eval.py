"""Pair the new prefix guarantee with v5 on the original switch positions.

From the root, with PYTHONPATH=backend and requirements-refine.txt:
python -m experiments.protection_eval CACHE PRACTICE --mode crossfit
python -m experiments.protection_eval CACHE PRACTICE --mode transfer
python -m experiments.protection_eval CACHE PRACTICE --mode final --reserve R --external X --year Y --final Z

Use the caches of equal_replay, practice_replay, reserve_data, external_data,
year_data and protection_data respectively. Only crossfit and transfer fit
models. Z is the prospective cohort. Other test modes are historical checks.
Optional output is aggregate only. "switch" denotes the protected policy here.
"""

import argparse
import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import numpy as np
from knowtrace import fusion, protection, refine
from knowtrace.guard import LIMIT, POST_LIMIT
from knowtrace.selector import MODELS
from knowtrace.switch import CHANGE_LIMIT, TOL, WEIGHTS, Offer

from . import (
    external_data,
    external_eval,
    fusion_eval,
    protection_data,
    reserve_data,
    year_data,
)
from .equal_data import FRESH, REFERENCE
from .equal_fit import FOLDS, calibrators, fit, predict, training_table
from .equal_replay import SOURCES
from .equal_score import Trajectories, by_person, intervals, transition, windows
from .fusion_fit import FIT_SOURCES, Dataset
from .fusion_fit import estimate as fusion_estimate
from .practice_replay import part
from .refine_eval import FAMILIES, SUBJECTS, check_people, portable
from .refine_fit import COLUMNS, Training, design, estimate

PARTS = dict(fusion_eval.PARTS, final=protection_data.NAMES)


def check_split(cache, reserve, external, year, final):
    """Do not assume that different years or parquet shards imply different people."""
    external_eval.check_split(cache, reserve, external, year)
    people = set()
    for path, keys in (
        (cache, SOURCES),
        (reserve, reserve_data.NAMES),
        (external, external_data.NAMES),
        (year, year_data.NAMES),
    ):
        for key in keys:
            with np.load(path / f"{key}.npz", allow_pickle=False) as f:
                people.update(f["user"].tolist())
    prior = len(people)
    for key in protection_data.NAMES:
        with np.load(final / f"{key}.npz", allow_pickle=False) as f:
            if str(f["name"]) != key or str(f["version"]) != protection_data.signature():
                raise ValueError("Unexpected protection data or invalid signature")
            users = set(f["user"].tolist())
            if len(users) != len(f["user"]) or not people.isdisjoint(users):
                raise ValueError(f"Overlapping or repeated learners in {key}")
            people.update(users)
    return {"prior": prior, "new": len(people) - prior}


def simulate(rows, linear, tree, previous):
    """Issue the entire batch, then charge answers. v5 has its own independent replay."""
    if not len(rows) or any(len(rows) != len(v) for v in (linear, tree, previous)):
        raise ValueError("Missing or unmatched predictions")
    current = np.empty(len(rows))
    limited = np.empty(len(rows), bool)
    starts = np.flatnonzero(np.r_[True, (np.diff(rows[:, 0]) != 0) | (np.diff(rows[:, 1]) != 0)])
    last = None
    for left, right in zip(starts, np.r_[starts[1:], len(rows)], strict=True):
        group, prefix, size, position, count = map(int, rows[left, :5])
        if group != last:
            account = protection.ProtectedAccount()
            first = prefix + position
            last = group
        if account.n > prefix or account.changed_n != count:
            raise ArithmeticError("Non-causal feedback order or change clock")
        account.n, account.post_n = prefix, max(0, prefix - first)
        history = float(rows[left, 10])
        proposals = int(right - left)
        room = refine.allowance(account.reference(), history, size, proposals)
        ahead = account.reference_excess < 0
        for i in range(left, right):
            _, _, _, pos, j, p, raw, _, _, key, rate, attempts = rows[i].tolist()
            if j != count or history != rate or not 0 <= pos < size:
                raise ArithmeticError("Incorrect feedback boundary")
            offer = Offer(MODELS[int(key)], p, raw, {}, rate, int(attempts))
            shadow = fusion.serve(offer, float(linear[i]), float(tree[i]), count, room, ahead)
            if abs(previous[i] - shadow.probability) > TOL:
                raise ArithmeticError("The shadow does not match independent v5")
            result = protection.project(
                account,
                p,
                shadow.probability,
                shadow.corrected,
                shadow.target_weight,
                shadow.calibration is None,
                size,
                proposals,
            )
            current[i], limited[i] = result.probability, result.limited
            if (
                not 0 < current[i] < 1
                or abs(current[i] - p) <= TOL
                or (current[i] - p) * (previous[i] - p) <= 0
            ):
                raise ArithmeticError("Adjusted questions or direction changed")
        for i in range(left, right):
            account.n = prefix + int(rows[i, 3])
            account.post_n = account.n - first
            account.record(
                float(rows[i, 5]), float(current[i]), int(rows[i, 8]), reference=float(previous[i])
            )
            bound = min(
                protection.envelope(account.reference_excess),
                LIMIT * account.n,
                POST_LIMIT * account.post_n,
                CHANGE_LIMIT * account.changed_n,
            )
            if account.excess > bound + 1e-10:
                raise ArithmeticError("Invalid paired loss at a learner-course prefix")
    return current, limited


def compare(data, linear, old, tree):
    trial = external_eval.compare(data, linear, old, alternative=tree)
    prior = trial.predictions.pop("switch")
    trial.predictions["v5"] = prior
    trial.predictions["switch"], trial.limited = simulate(trial.items, linear, tree, prior)
    return trial


def summary(group, repeats=0):
    values = external_eval.summary(group, repeats)
    same = values["same_items"]
    rows = group.items
    start = np.flatnonzero(np.r_[True, np.diff(rows[:, 0]) != 0])
    counts = np.diff(np.r_[start, len(rows)])
    user = group.user[rows[start, 0].astype(int)]
    base, y = rows[:, 5], rows[:, 8]

    def delta(key):
        loss = (group.predictions[key] - y) ** 2 - (base - y) ** 2
        return np.add.reduceat(loss, start) / counts

    old, new = delta("v5"), delta("switch")
    for key, before, after in (
        ("learners_vs_v5", by_person(user, old), by_person(user, new)),
        ("courses_vs_v5", old, new),
    ):
        changes = transition(before, after)
        same[key] = {k.replace("guard", "v5"): v for k, v in changes.items()}
    if repeats:
        ci = intervals(user, counts, old, new, repeats)
        same.setdefault("intervals", {}).update(
            {k.replace("guard", "v5"): v for k, v in ci.items()}
        )
    predictions = group.predictions
    q5, q = predictions["v5"], predictions["switch"]
    same["adjustments_vs_v5"] = int(np.sum(abs(q - q5) > TOL))
    same["smaller_vs_v5"] = int(np.sum(abs(q - base) + TOL < abs(q5 - base)))
    same["larger_vs_v5"] = int(np.sum(abs(q - base) > abs(q5 - base) + TOL))
    same["mean_shift_vs_v5"] = float(abs(q - q5).mean())
    same["max_envelope_violation"] = float(
        np.maximum(0, new - np.maximum(old, protection.KEEP * old)).max()
    )
    before = windows(replace(group, predictions=dict(predictions, switch=q5)))
    for name, stats in before.items():
        values[name]["models"]["v5"] = stats["models"]["switch"]
    return values


def check_conditions(same):
    scores = same["models"]
    out = {}
    for key in ("v2", "v5"):
        out[key] = {
            "lower_macro": scores["switch"]["macro_brier"] < scores[key]["macro_brier"],
            "lower_micro": scores["switch"]["brier"] < scores[key]["brier"],
        }
    out["v5"].update(
        no_lost_people=same["learners_vs_v5"]["lost"] == 0,
        no_lost_courses=same["courses_vs_v5"]["lost"] == 0,
        no_more_large_losses=scores["switch"]["people_over_002"] <= scores["v5"]["people_over_002"],
        same_positions=scores["v5"]["changes"] == scores["switch"]["changes"] == same["n"],
        bounds=same["max_envelope_violation"] <= 1e-10,
    )
    return out


def evaluate(data, matrix, weights, old=None, new=None):
    rows = data["items"]
    linear = predict(data, weights, crossfit=False)
    if old is None and new is None:
        previous = portable(rows, matrix)
        current = fusion_eval.bundled(rows, matrix)
    else:
        previous = estimate(old, rows, matrix)
        current = fusion_estimate(new, rows, matrix)
    return compare(data, linear, previous, current)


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
        yield key, compare(data, linear, previous, current_tree)


def production(cache, practice, mode, reserve, external, year, final):
    weights = np.array(list(WEIGHTS.values()))
    for key in PARTS[mode]:
        if key in FIT_SOURCES:
            raise ValueError("Cannot test an installed model on a development learner")
        if mode in ("external", "year", "final"):
            loader, folder = {
                "external": (external_data.read_external, external),
                "year": (year_data.read, year),
                "final": (protection_data.read, final),
            }[mode]
            data = loader(folder, key)
            matrix = np.column_stack((data["x"][:, COLUMNS], data["practice"]))
        else:
            data = part(cache, reserve, key)
            matrix = design(data, practice, key)
        yield key, evaluate(data, matrix, weights)
        del data, matrix


def run(cache, practice, mode, *, reserve=None, external=None, year=None, final=None, repeats=2000):
    if repeats < 0:
        raise ValueError("Negative resampling count")
    required = ("reserve", "external", "year", "final")
    if mode in required:
        paths = [reserve, external, year, final]
        if any(p is None for p in paths[: required.index(mode) + 1]):
            raise ValueError("Pass all preceding cohort caches to verify disjoint learners")
    counts = {}
    if mode == "final":
        counts = check_split(cache, reserve, external, year, final)
    elif mode in ("external", "year"):
        external_eval.check_split(cache, reserve, external, year if mode == "year" else None)
    else:
        check_people(cache, reserve)
    groups = {}
    sets = {}

    def record(key, group, iterations=0):
        sets[key] = summary(group, iterations)
        same = sets[key]["same_items"]
        scores = same["models"]
        print(
            key,
            same["n"],
            same["people"],
            *(
                f"{scores[k]['macro_brier']:.7f}/{scores[k]['brier']:.7f}/{scores[k]['people_better']}/{scores[k]['people_over_002']}"
                for k in ("v2", "v4", "v5", "switch")
            ),
            "lost",
            same["learners_vs_v5"]["lost"],
            "added",
            same["learners_vs_v5"]["added"],
            flush=True,
        )

    def merge(key, names):
        record(key, Trajectories.combine([groups[k] for k in names]), repeats)

    stream = (
        validation(cache, practice, mode)
        if mode in ("crossfit", "transfer")
        else production(cache, practice, mode, reserve, external, year, final)
    )
    for key, group in stream:
        groups[key] = group
        record(key, group)
    if set(groups) != set(PARTS[mode]):
        raise ArithmeticError("Incomplete cohort")
    if mode in ("crossfit", "transfer"):
        merge("slp", SUBJECTS)
        merge("reference", REFERENCE)
        if mode == "crossfit":
            merge("extra", FRESH)
    elif mode == "final":
        merge("ednet", protection_data.EDNET)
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
    files = [
        Path(__file__),
        Path(protection_data.__file__),
        Path(protection.__file__),
        Path(fusion.__file__),
        *(fusion.model_path(k) for k in fusion.MODELS),
    ]
    result = {
        "switch": protection.POLICY,
        "mode": mode,
        "repetitions": repeats,
        "datasets": sets,
        "split_counts": counts,
        "sha256": {path.name: sha256(path.read_bytes()).hexdigest() for path in files},
    }
    if mode == "final":
        result["acceptance"] = check_conditions(sets[mode]["same_items"])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument("practice", type=Path)
    parser.add_argument("--mode", choices=PARTS, required=True)
    for key in ("reserve", "external", "year", "final", "output"):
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
        final=args.final,
        repeats=args.repeats,
    )
    if args.output:
        with args.output.open("x") as out:
            json.dump(result, out, allow_nan=False)
