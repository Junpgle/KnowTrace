"""Compare cached evaluation with fresh, causal application predictions.

PYTHONPATH=backend python -m experiments.verify_protection EXTRA DOWNLOADS FINAL
uses the same paths as protection_data. The sample includes complete histories
of learners with and without adjustments. No models are trained here.
"""

import argparse
from pathlib import Path

import numpy as np
from knowtrace import fusion, protection, refine
from knowtrace.predictor import Learner
from knowtrace.switch import TOL, WEIGHTS

from . import protection_data
from .equal_fit import predict
from .equal_replay import cluster
from .external_eval import simulate_policy
from .fusion_eval import bundled
from .protection_eval import simulate
from .refine_fit import COLUMNS
from .risk_data import checked, ednet_streams
from .verify_runtime import close


def histories(extra, downloads, key):
    if key == protection_data.ALGEBRA:
        path = protection_data.snapshot(downloads, key + ".zip", False)
        return "ct", protection_data.algebra(path)[1]
    path = protection_data.snapshot(downloads, "ednet_sixth.parquet", False)
    return "ednet", ednet_streams(
        path, checked(extra, "edquestions.parquet"), protection_data.EDNET[key]
    )[1]


def course(batches, expected, old, current):
    model, learner = protection.ProtectedSwitch(), Learner()
    account = protection.ProtectedAccount()
    seen = simultaneous = different = 0
    for batch in batches:
        size = len(batch)
        if not size:
            continue
        count = account.changed_n
        inputs = [learner.predict(skill) for skill, _ in batch]
        offers = [
            model.offer(skill, p, count, size) for (skill, _), p in zip(batch, inputs, strict=True)
        ]
        proposals = sum(o is not None for o in offers)
        pending = []
        for index, ((skill, _), p, offer) in enumerate(zip(batch, inputs, offers, strict=True)):
            base = q = ref = p["v2"]
            if size == 1:
                decision = model.decision(account, skill, p)
                q, ref = decision["probability"], decision["v5_probability"]
            elif offer is not None:
                state = model.practice.features(skill, base, offer.raw)
                room = refine.allowance(account.reference(), offer.history, size, proposals)
                prior = fusion.serve(
                    offer,
                    offer.calibrated(),
                    fusion.tree_estimate(offer, state),
                    count,
                    room,
                    account.reference_excess < 0,
                )
                ref = prior.probability
                q = protection.project(
                    account,
                    base,
                    ref,
                    prior.corrected,
                    prior.target_weight,
                    prior.calibration is None,
                    size,
                    proposals,
                ).probability
            if offer is None:
                close(q, base, "fallback")
                close(ref, base, "v5 fallback")
            else:
                row = expected[seen]
                if not np.array_equal(row[1:5], [account.n, size, index, count]):
                    raise ArithmeticError("Mismatched exercise or batch")
                close(base, row[5], "v2")
                close(offer.raw, row[6], "raw")
                close(ref, old[seen], "v5")
                close(q, current[seen], "protected probability")
                seen += 1
                simultaneous += size > 1
                different += abs(q - ref) > TOL
            pending.append((q, ref))

        feedback = []
        for (skill, y), p, (q, ref) in zip(batch, inputs, pending, strict=True):
            account.record(p["v2"], q, y, reference=ref)
            if account.excess > protection.envelope(account.reference_excess) + 1e-10:
                raise ArithmeticError("Excess loss on the raw prefix")
            learner.observe(skill, y)
            feedback.append((skill, p, y))
        model.observe_batch(feedback)
    if seen != len(expected):
        raise ArithmeticError("Missing predictions")
    return account.n, seen, simultaneous, different


def verify(extra, downloads, final, key, sample):
    data = protection_data.read(final, key)
    active = data["pairs"][:, 5] > 0
    order = np.argsort(data["user"])
    chosen = np.r_[order[active[order]][:sample], order[~active[order]][:sample]]
    lookup = {int(data["user"][i]): i for i in chosen}
    keep = np.isin(data["items"][:, 0].astype(int), chosen)
    rows, x = data["items"][keep], data["x"][keep]
    matrix = np.column_stack((x[:, COLUMNS], data["practice"][keep]))
    linear = predict({"items": rows, "x": x}, np.array(list(WEIGHTS.values())), crossfit=False)
    trees = bundled(rows, matrix)
    old = simulate_policy(rows, linear, trees, fusion.serve)[0]
    current = simulate(rows, linear, trees, old)[0]
    totals = np.zeros(4, dtype=int)
    namespace, streams = histories(extra, downloads, key)
    for user, batches in streams:
        g = lookup.pop(cluster(namespace, user), None)
        if g is None:
            continue
        mask = rows[:, 0] == g
        counts = course(batches, rows[mask], old[mask], current[mask])
        if counts[0] != data["pairs"][g, 0]:
            raise ArithmeticError("Incomplete history")
        totals += counts
        if not lookup:
            break
    if lookup:
        raise ValueError("Missing learner histories")
    print(
        key,
        len(chosen),
        "courses, answers/changes/batched/different from v5",
        totals.tolist(),
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("extra", "downloads", "final"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--only", choices=protection_data.NAMES, nargs="+")
    parser.add_argument("--sample", type=int, default=128)
    args = parser.parse_args()
    if args.sample < 1:
        parser.error("Choose at least one learner per group")
    for name in args.only or protection_data.NAMES:
        verify(args.extra, args.downloads, args.final, name, args.sample)
