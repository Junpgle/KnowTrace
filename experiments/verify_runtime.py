"""Replay raw histories through the application and compare every issued probability.

PYTHONPATH=backend python -m experiments.verify_runtime OLD EXTRA CACHE PRACTICE
uses a deterministic sample of whole learner histories, including nonswitchers.
"""

import argparse
from pathlib import Path

import numpy as np
from knowtrace import fusion, refine
from knowtrace.guard import Account
from knowtrace.predictor import Learner
from knowtrace.switch import TOL, WEIGHTS, SwitchAccount
from knowtrace.switch_tree import forest

from .equal_data import VALID, source
from .equal_fit import predict
from .equal_replay import SOURCES, cluster, read
from .external_eval import simulate_policy
from .fusion_eval import bundled
from .practice_replay import read_features
from .refine_eval import portable
from .refine_fit import COLUMNS


def close(x, y, what):
    if not abs(x - y) <= 1e-12:
        raise ArithmeticError(f"Runtime mismatch in {what}")


def verify_user(batches, expected, inputs, linear, tree, issued, use_fusion):
    learner, model = Learner(), (fusion.FusionSwitch() if use_fusion else refine.RefinedSwitch())
    account, guard = SwitchAccount(), Account()
    seen = simultaneous = 0
    for batch in batches:
        n, size, j = account.n, len(batch), account.changed_n
        probabilities = [learner.predict(skill) for skill, _ in batch]
        offers = [
            model.offer(k, p, j, size) for (k, _), p in zip(batch, probabilities, strict=True)
        ]
        h = sum(offer is not None for offer in offers)
        room = refine.allowance(account, model.context.history, size, h) if h else 0
        pending = []
        for pos, ((skill, _), pred, offer) in enumerate(
            zip(batch, probabilities, offers, strict=True)
        ):
            p = pred["v2"]
            previous = model.gate.predict(pred, guard, size)[0]
            if (abs(p - previous) > TOL) != (offer is not None):
                raise ArithmeticError("Baseline eligibility mismatch")
            q = p
            if offer is not None:
                row = expected[seen]
                if not np.array_equal(row[1:5], [n, size, pos, j]):
                    raise ArithmeticError("Incorrect exercise order")
                close(p, row[5], "v2")
                close(previous, row[7], "guard")
                close(offer.raw, row[6], "raw candidate")
                features = model.practice.features(skill, p, offer.raw)
                if not np.allclose(list(features.values()), inputs[seen], rtol=0, atol=1e-12):
                    raise ArithmeticError("Different practice state")
                a = offer.calibrated()
                b = (
                    fusion.tree_estimate(offer, features)
                    if use_fusion
                    else forest().probability(offer, features)
                )
                close(a, linear[seen], "linear calibration")
                close(b, tree[seen], "tree calibration")
                if use_fusion:
                    q = fusion.serve(offer, a, b, j, room, account.excess < 0).probability
                else:
                    q = refine.serve(offer, refine.blend(a, b), j, room)[0]
                close(q, issued[seen], "served probability")
                seen += 1
                simultaneous += size > 1
            if size == 1:
                close(model.decision(account, skill, pred)["probability"], q, "live decision")
            pending.append((p, previous, q))

        feedback = []
        for (skill, y), pred, (p, previous, q) in zip(batch, probabilities, pending, strict=True):
            guard.record(p, previous, y)
            account.record(p, q, y)
            learner.observe(skill, y)
            feedback.append((skill, pred, y))
        model.observe_batch(feedback)
    if seen != len(expected):
        raise ArithmeticError("Missing adjustments")
    return account.n, seen, simultaneous


def verify(old, extra, cache, practice, name, sample, use_fusion):
    from .equal_score import simulate

    data = read(cache, name)
    rows = data["items"]
    features = read_features(practice, name, rows)
    active = data["pairs"][:, 5] > 0
    hashes = data["user"]
    order = np.argsort(hashes)
    selected = np.r_[order[active[order]][:sample], order[~active[order]][:sample]]
    lookup = {int(hashes[g]): g for g in selected}
    keep = np.isin(rows[:, 0].astype(int), selected)
    x = data["x"][keep]
    use = rows[keep]
    inputs = features[keep]
    linear = predict({"items": use, "x": x}, np.array(list(WEIGHTS.values())), crossfit=False)
    matrix = np.column_stack((x[:, COLUMNS], inputs))
    if use_fusion:
        tree = bundled(use, matrix)
        issued = simulate_policy(use, linear, tree, fusion.serve)[0]
    else:
        tree = portable(use, matrix)
        issued = simulate(use, refine.blend(linear, tree), "refine")[0]
    _, streams = source(name, old, extra)
    totals = np.zeros(3, dtype=int)
    for user, batches in streams:
        group = lookup.pop(cluster(name, user), None)
        if group is None:
            continue
        group_rows = use[:, 0] == group
        counts = verify_user(
            batches,
            use[group_rows],
            inputs[group_rows],
            linear[group_rows],
            tree[group_rows],
            issued[group_rows],
            use_fusion,
        )
        if counts[0] != data["pairs"][group, 0]:
            raise ArithmeticError("Different course length")
        totals += counts
        if not lookup:
            break
    if lookup:
        raise ValueError("Missing histories")
    print(name, len(selected), "courses, answers/changes/in batches", totals.tolist(), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("old", "extra", "cache", "practice"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--only", choices=SOURCES, nargs="+")
    parser.add_argument("--policy", choices=("v4", "v5"), default="v5")
    parser.add_argument("--sample", type=int, default=64)
    args = parser.parse_args()
    if args.sample <= 0:
        parser.error("Expected a positive sample size")
    for name in args.only or (*VALID, "junyi_before", "eedi"):
        verify(
            args.old, args.extra, args.cache, args.practice, name, args.sample, args.policy == "v5"
        )
