"""Evaluate a fixed challenger on fresh students without fitting any model.

PYTHONPATH=backend python -m experiments.external_eval CACHE RESERVED NEW_CACHE
uses the outputs of equal_replay, reserve_data and external_data. The earlier
caches are used only to check learner overlap. The optional output contains
aggregate values and never contains student histories or identifiers.
"""

import argparse
import json
from dataclasses import replace
from pathlib import Path

import numpy as np
from knowtrace.guard import LIMIT, POST_LIMIT
from knowtrace.refine import allowance
from knowtrace.selector import MODELS
from knowtrace.switch import CHANGE_LIMIT, TOL, WEIGHTS, Offer, SwitchAccount

from . import disagreement, external_data, reserve_data
from .equal_fit import predict
from .equal_replay import SOURCES
from .equal_score import (
    Trajectories,
    by_person,
    intervals,
    matched,
    transition,
    windows,
)
from .refine_eval import check_people, portable, replay
from .refine_fit import COLUMNS


def simulate_policy(rows, linear, tree, serve):
    """Freeze all proposals, margins and allowances until the batch is complete."""
    if not len(rows) or len(rows) != len(linear) or len(rows) != len(tree):
        raise ValueError("Missing or misaligned predictions")
    result = np.empty(len(rows))
    limited = np.empty(len(rows), dtype=bool)
    starts = np.flatnonzero(np.r_[True, (np.diff(rows[:, 0]) != 0) | (np.diff(rows[:, 1]) != 0)])
    previous = None
    for start, stop in zip(starts, np.r_[starts[1:], len(rows)], strict=True):
        group, prefix, size, position, count = map(int, rows[start, :5])
        if group != previous:
            ledger = SwitchAccount()
            first = prefix + position
            previous = group
        if ledger.n > prefix or ledger.changed_n != count:
            raise ArithmeticError("Mismatch in the number of actual adjustments")
        ledger.n = prefix
        ledger.post_n = max(0, prefix - first)
        room = allowance(ledger, float(rows[start, 10]), size, int(stop - start))
        ahead = ledger.excess < 0
        for i in range(start, stop):
            _, _, _, pos, j, p, raw, _, _, key, history, attempts = rows[i].tolist()
            if j != count or history != rows[start, 10] or not 0 <= pos < size:
                raise ValueError("Inconsistent simultaneous feedback batch")
            offer = Offer(MODELS[int(key)], p, raw, {}, history, int(attempts))
            forecast = serve(offer, float(linear[i]), float(tree[i]), count, room, ahead)
            result[i], limited[i] = forecast[0], forecast[2]
            if not 0 < result[i] < 1 or abs(p - result[i]) <= TOL:
                raise ArithmeticError("Expected identical actual adjustment masks")
        for i in range(start, stop):
            ledger.n = prefix + int(rows[i, 3])
            ledger.post_n = ledger.n - first
            ledger.record(float(rows[i, 5]), float(result[i]), int(rows[i, 8]))
            if (
                ledger.excess
                > min(ledger.n * LIMIT, ledger.post_n * POST_LIMIT, ledger.changed_n * CHANGE_LIMIT)
                + 1e-10
            ):
                raise ArithmeticError("Prefix loss bound violated")
    return result, limited


def compare(data, linear, tree, *, alternative=None):
    trial = replay(data, linear, tree)
    trial.predictions["v4"] = trial.predictions.pop("switch")
    trial.predictions["switch"], trial.limited = simulate_policy(
        data["items"], linear, tree, disagreement.serve
    )
    if alternative is not None:
        from knowtrace import fusion

        trial.predictions["v41"] = trial.predictions.pop("switch")
        trial.predictions["switch"], trial.limited = simulate_policy(
            data["items"], linear, alternative, fusion.serve
        )
    direction = trial.predictions["switch"] - data["items"][:, 5]
    trial.reversed = direction * (data["items"][:, 6] - data["items"][:, 5]) < 0
    return trial


def summary(data, repeats=2000):
    rows = data.items
    paired = matched(data, full=True)
    starts = np.flatnonzero(np.r_[True, np.diff(rows[:, 0]) != 0])
    lengths = np.diff(np.r_[starts, len(rows)])
    people = data.user[rows[starts, 0].astype(int)]
    p, y = rows[:, 5], rows[:, 8]

    def delta(key):
        d = (data.predictions[key] - y) ** 2 - (p - y) ** 2
        return np.add.reduceat(d, starts) / lengths

    current = delta("switch")
    by_period = windows(data)
    for key in ("v4", "v41"):
        if key not in data.predictions:
            continue
        prior = delta(key)
        changes = transition(by_person(people, prior), by_person(people, current))
        paired["learners_vs_" + key] = {k.replace("guard", key): v for k, v in changes.items()}
        if repeats:
            ci = intervals(people, lengths, prior, current, repeats)
            paired.setdefault("intervals", {}).update(
                {k.replace("guard", key): v for k, v in ci.items()}
            )
        # Post-switch and total loss use the same clocks, even after a fallback.
        arms = dict(data.predictions, switch=data.predictions[key])
        baseline = windows(replace(data, predictions=arms))
        for window, values in by_period.items():
            values["models"][key] = baseline[window]["models"]["switch"]
    for k, row in paired["models"].items():
        if k != "v2" and row["changes"] != paired["n"]:
            raise ArithmeticError("Different sets of changed questions")
    out = {"same_items": paired, **by_period}
    for name, mask in (("first", rows[:, 4] == 0), ("later", rows[:, 4] > 0)):
        if mask.any():
            out[name] = matched(data, mask, full=True)
    return out


def check_split(cache, reserve, external, year=None):
    check_people(cache, reserve)
    people = set()
    for path, keys in ((cache, SOURCES), (reserve, reserve_data.NAMES)):
        for key in keys:
            with np.load(path / f"{key}.npz", allow_pickle=False) as f:
                people.update(f["user"].tolist())
    from . import year_data

    sources = [(external, external_data)]
    if year is not None:
        sources.append((year, year_data))
    for path, module in sources:
        for key in module.NAMES:
            with np.load(path / f"{key}.npz", allow_pickle=False) as f:
                if str(f["name"]) != key or str(f["version"]) != module.signature():
                    raise ValueError("Unexpected cache or stale data")
                users = set(f["user"].tolist())
                if len(f["user"]) != len(users) or not users.isdisjoint(people):
                    raise ValueError("Prior learner or repeated learner in external split")
                people.update(users)


def run(cache, reserve, external, repeats=2000):
    check_split(cache, reserve, external)
    tables, results = {}, {}

    def record(name, table, iterations):
        metrics = summary(table, iterations)
        results[name] = metrics
        m = metrics["same_items"]
        print(
            name,
            m["n"],
            m["people"],
            *(
                f"{m['models'][k]['macro_brier']:.7f}"
                for k in ("v2", "guard", "v3", "v4", "switch")
            ),
            *(m["models"][k]["people_better"] for k in ("v3", "v4", "switch")),
            flush=True,
        )

    for key in external_data.NAMES:
        data = external_data.read_external(external, key)
        linear = predict(data, np.array(list(WEIGHTS.values())), crossfit=False)
        matrix = np.column_stack((data["x"][:, COLUMNS], data["practice"]))
        tree = portable(data["items"], matrix)
        tables[key] = compare(data, linear, tree)
        record(key, tables[key], repeats if key in external_data.KDD else 0)
        del data, matrix
    for name, keys in (
        ("ednet", external_data.EDNET),
        ("tutors", external_data.KDD),
        ("external", external_data.NAMES),
    ):
        record(name, Trajectories.combine([tables[k] for k in keys]), repeats)
    return {"switch": "disagreement challenger", "datasets": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("cache", "reserve", "external"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    scores = run(args.cache, args.reserve, args.external)
    if args.output:
        with args.output.open("x") as out:
            json.dump(scores, out, allow_nan=False)
