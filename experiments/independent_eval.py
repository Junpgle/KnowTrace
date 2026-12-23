"""Paired evaluation of v7 on disjoint students. No training in this module.

PYTHONPATH=backend python -m experiments.independent_eval CACHE PRACTICE \
    --reserve R --external X --year Y --final Z --independent W

Use caches from equal_replay, practice_replay, reserve_data, external_data,
year_data, protection_data and independent_data in this order. Only W is the
new test population. --mode can repeat a past evaluation using the same fixed
trees. "switch" is the challenger and "v6" always denotes the frozen reference.
"""

import argparse
import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import numpy as np
from knowtrace import fusion, margin, protection, refine
from knowtrace.guard import LIMIT, POST_LIMIT
from knowtrace.switch import CHANGE_LIMIT, TOL, WEIGHTS

from . import (
    external_data,
    fusion_eval,
    independent_data,
    protection_data,
    protection_eval,
    reserve_data,
    year_data,
)
from .equal_fit import predict
from .equal_replay import SOURCES
from .equal_score import Trajectories, by_person, intervals, transition, windows
from .fusion_fit import FIT_SOURCES
from .practice_replay import part
from .refine_eval import portable
from .refine_fit import COLUMNS, design

PAST = ("development", "earlier", "reserve", "external", "year", "final")
PARTS = {name: protection_eval.PARTS[name] for name in PAST}
PARTS["independent"] = independent_data.NAMES


def disjoint(cache, reserve, external, year, final, independent):
    counts = protection_eval.check_split(cache, reserve, external, year, final)
    people = set()
    for path, keys in (
        (cache, SOURCES),
        (reserve, reserve_data.NAMES),
        (external, external_data.NAMES),
        (year, year_data.NAMES),
        (final, protection_data.NAMES),
    ):
        for key in keys:
            with np.load(path / f"{key}.npz", allow_pickle=False) as f:
                people.update(f["user"].tolist())
    before = len(people)
    if before != counts["prior"] + counts["new"]:
        raise ValueError("Incomplete prior data")
    for name in independent_data.NAMES:
        with np.load(independent / f"{name}.npz", allow_pickle=False) as f:
            if str(f["name"]) != name or str(f["version"]) != independent_data.signature():
                raise ValueError("Unexpected independent cohort")
            users = set(f["user"].tolist())
            if len(users) != len(f["user"]) or not users.isdisjoint(people):
                raise ValueError(f"Overlapping learner in {name}")
            people.update(users)
    return {"prior": before, "new": len(people) - before}


def simulate(rows, linear, tree, v5, v6, limited):
    """Issue the batch on one frozen prefix before reading its labels."""
    if not len(rows) or any(len(a) != len(rows) for a in (linear, tree, v5, v6, limited)):
        raise ValueError("Missing predictions")
    new = np.empty(len(rows))
    limited = limited.copy()
    starts = np.flatnonzero(np.r_[True, (np.diff(rows[:, 0]) != 0) | (np.diff(rows[:, 1]) != 0)])
    last = None
    for left, right in zip(starts, np.r_[starts[1:], len(rows)], strict=True):
        group, prefix, size, position, count = map(int, rows[left, :5])
        if group != last:
            account = margin.MarginAccount()
            first = prefix + position
            last = group
        if account.n > prefix or account.changed_n != count:
            raise ArithmeticError("Inconsistent feedback clock")
        account.n, account.post_n = prefix, max(0, prefix - first)
        h = int(right - left)
        for i in range(left, right):
            p, raw, history = map(float, rows[i, [5, 6, 10]])
            share = fusion.raw_share(count, history)
            learned = None if share == 1 else refine.blend(float(linear[i]), float(tree[i]))
            corrected = raw if learned is None else share * raw + (1 - share) * learned
            result = margin.project(account, p, float(v6[i]), corrected, learned, size, h)
            new[i] = result.probability
            if not 0 < new[i] < 1 or abs(new[i] - p) <= TOL or (new[i] - p) * (v6[i] - p) <= 0:
                raise ArithmeticError("Adjustment clock or direction changed")
            if abs(new[i] - v6[i]) > TOL:
                limited[i] = abs(new[i] - p) + TOL < result.wanted
        for i in range(left, right):
            account.n = prefix + int(rows[i, 3])
            account.post_n = account.n - first
            account.record(
                float(rows[i, 5]),
                float(new[i]),
                int(rows[i, 8]),
                reference=float(v5[i]),
                v6=float(v6[i]),
            )
            bound = min(
                protection.envelope(account.reference_excess),
                protection.envelope(account.v6_excess, margin.KEEP),
                LIMIT * account.n,
                POST_LIMIT * account.post_n,
                CHANGE_LIMIT * account.changed_n,
            )
            if account.excess > bound + 1e-10:
                raise ArithmeticError("Invalid cumulative loss at a student-course prefix")
    return new, limited


def compare(data, linear, old, tree):
    trial = protection_eval.compare(data, linear, old, tree)
    predictions = trial.predictions
    predictions["v6"] = predictions.pop("switch")
    predictions["switch"], trial.limited = simulate(
        trial.items, linear, tree, predictions["v5"], predictions["v6"], trial.limited
    )
    return trial


def summary(group, repeats=0):
    values = protection_eval.summary(group, repeats)
    paired = values["same_items"]
    p = group.predictions
    rows = group.items
    starts = np.flatnonzero(np.r_[True, np.diff(rows[:, 0]) != 0])
    counts = np.diff(np.r_[starts, len(rows)])
    user = group.user[rows[starts, 0].astype(int)]
    base, y = rows[:, 5], rows[:, 8]

    def delta(key):
        excess = (p[key] - y) ** 2 - (base - y) ** 2
        return np.add.reduceat(excess, starts) / counts

    old, new = delta("v6"), delta("switch")
    for name, before, after in (
        ("learners_vs_v6", by_person(user, old), by_person(user, new)),
        ("courses_vs_v6", old, new),
    ):
        changes = transition(before, after)
        paired[name] = {k.replace("guard", "v6"): v for k, v in changes.items()}
    if repeats:
        ci = intervals(user, counts, old, new, repeats)
        paired.setdefault("intervals", {}).update(
            {k.replace("guard", "v6"): v for k, v in ci.items()}
        )
    paired["adjustments_vs_v6"] = int(np.sum(abs(p["switch"] - p["v6"]) > TOL))
    paired["max_v6_violation"] = float(
        np.maximum(0, new - np.maximum(old, margin.KEEP * old)).max()
    )
    for name, stats in windows(replace(group, predictions=dict(p, switch=p["v6"]))).items():
        values[name]["models"]["v6"] = stats["models"]["switch"]
    return values


def conditions(paired):
    tests = protection_eval.check_conditions(paired)
    scores = paired["models"]
    current, old = scores["switch"], scores["v6"]
    tests["v6"] = {
        "lower_macro": current["macro_brier"] < old["macro_brier"],
        "lower_micro": current["brier"] < old["brier"],
        "no_lost_people": paired["learners_vs_v6"]["lost"] == 0,
        "no_lost_courses": paired["courses_vs_v6"]["lost"] == 0,
        "no_more_large_losses": current["people_over_002"] <= old["people_over_002"],
        "no_fewer_clear_gains": current["people_above_0005"] >= old["people_above_0005"],
        "same_positions": current["changes"] == old["changes"] == paired["n"],
        "bounds": paired["max_v6_violation"] <= 1e-10,
    }
    return tests


def evaluate(cache, practice, folders, mode, key):
    if key in FIT_SOURCES:
        raise ValueError("Evaluation learner may have been used to fit the trees")
    loaders = {
        "external": external_data.read_external,
        "year": year_data.read,
        "final": protection_data.read,
        "independent": independent_data.read,
    }
    if mode in loaders:
        data = loaders[mode](folders[mode], key)
        x = np.column_stack((data["x"][:, COLUMNS], data["practice"]))
    else:
        data = part(cache, folders["reserve"], key)
        x = design(data, practice, key)
    linear = predict(data, np.array(list(WEIGHTS.values())), crossfit=False)
    rows = data["items"]
    return compare(data, linear, portable(rows, x), fusion_eval.bundled(rows, x))


def run(cache, practice, *, mode="independent", repeats=2000, **folders):
    if repeats < 0 or mode not in PARTS:
        raise ValueError("Invalid resampling count or cohort")
    counts = disjoint(cache, **folders)
    groups, results = {}, {}

    def record(name, part, iterations=0):
        results[name] = summary(part, iterations)
        same = results[name]["same_items"]
        scores = same["models"]
        print(
            name,
            same["n"],
            same["people"],
            *(
                f"{scores[k]['macro_brier']:.8f}/{scores[k]['brier']:.8f}/{scores[k]['people_better']}/{scores[k]['people_over_002']}"
                for k in ("v2", "v5", "v6", "switch")
            ),
            "lost",
            same["learners_vs_v6"]["lost"],
            "added",
            same["learners_vs_v6"]["added"],
            flush=True,
        )

    for key in PARTS[mode]:
        groups[key] = evaluate(cache, practice, folders, mode, key)
        record(key, groups[key])

    def merge(name, keys):
        record(name, Trajectories.combine([groups[k] for k in keys]), repeats)

    if mode == "independent":
        merge("xes", independent_data.XES)
        merge("ednet", independent_data.EDNET)
    elif mode == "year":
        for name in year_data.MATH:
            merge(name, [k for k, (label, _) in year_data.KDD.items() if label == name])
    merge(mode, PARTS[mode])
    files = [
        Path(p.__file__) for p in (independent_data, protection_eval, margin, protection, fusion)
    ]
    files.extend([Path(__file__), *(fusion.model_path(k) for k in fusion.MODELS)])
    result = {
        "switch": margin.POLICY,
        "mode": mode,
        "repetitions": repeats,
        "datasets": results,
        "split_counts": counts,
        "sha256": {path.name: sha256(path.read_bytes()).hexdigest() for path in files},
    }
    if mode == "independent":
        result["acceptance"] = conditions(results[mode]["same_items"])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument("practice", type=Path)
    parser.add_argument("--mode", choices=PARTS, default="independent")
    parser.add_argument("--repeats", type=int, default=2000)
    parser.add_argument("--output", type=Path)
    for key in ("reserve", "external", "year", "final", "independent"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = vars(parser.parse_args())
    output = args.pop("output")
    results = run(**args)
    if output:
        with output.open("x") as out:
            json.dump(results, out, allow_nan=False)
