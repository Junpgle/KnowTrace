"""Compare cached evaluation with fresh, causal application predictions.

PYTHONPATH=backend python -m experiments.verify_protection EXTRA DOWNLOADS FINAL
uses the same paths as independent_data. The sample includes complete histories
of learners with and without adjustments. No models are trained here.
"""

import argparse
from pathlib import Path

import numpy as np
from knowtrace import fusion, margin, protection, refine
from knowtrace.forecast_log import MarginSwitch
from knowtrace.predictor import Learner
from knowtrace.switch import TOL, WEIGHTS

from . import independent_data
from .equal_fit import predict
from .equal_replay import cluster
from .external_eval import simulate_policy
from .fusion_eval import bundled
from .independent_eval import simulate as simulate_margin
from .protection_eval import simulate
from .refine_fit import COLUMNS
from .verify_runtime import close


def course(batches, expected, old, earlier, current):
    model, learner = MarginSwitch(), Learner()
    account = margin.MarginAccount()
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
            base = q = q6 = ref = p["v2"]
            if size == 1:
                decision = model.decision(account, skill, p)
                q6 = decision["v6_probability"]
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
                q6 = protection.project(
                    account.prior(),
                    base,
                    ref,
                    prior.corrected,
                    prior.target_weight,
                    prior.calibration is None,
                    size,
                    proposals,
                ).probability
                q = margin.project(
                    account, base, q6, prior.corrected, prior.calibration, size, proposals
                ).probability
            if offer is None:
                close(q6, base, "v6 fallback")
                close(q, base, "fallback")
                close(ref, base, "v5 fallback")
            else:
                row = expected[seen]
                if not np.array_equal(row[1:5], [account.n, size, index, count]):
                    raise ArithmeticError("Mismatched exercise or batch")
                close(base, row[5], "v2")
                close(offer.raw, row[6], "raw")
                close(ref, old[seen], "v5")
                close(q6, earlier[seen], "v6")
                close(q, current[seen], "protected probability")
                seen += 1
                simultaneous += size > 1
                different += abs(q - q6) > TOL
            pending.append((q, ref, q6))

        feedback = []
        for (skill, y), p, (q, ref, q6) in zip(batch, inputs, pending, strict=True):
            account.record(p["v2"], q, y, reference=ref, v6=q6)
            if (
                account.excess
                > min(
                    protection.envelope(account.reference_excess),
                    protection.envelope(account.v6_excess, margin.KEEP),
                )
                + 1e-10
            ):
                raise ArithmeticError("Excess loss on the raw prefix")
            learner.observe(skill, y)
            feedback.append((skill, p, y))
        model.observe_batch(feedback)
    if seen != len(expected):
        raise ArithmeticError("Missing predictions")
    return account.n, seen, simultaneous, different


def verify(extra, downloads, final, key, sample):
    data = independent_data.read(final, key)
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
    earlier, limited = simulate(rows, linear, trees, old)
    current = simulate_margin(rows, linear, trees, old, earlier, limited)[0]
    totals = np.zeros(4, dtype=int)
    namespace = "xes3g5m" if key in independent_data.XES else "ednet"
    _, streams = independent_data.source(extra, downloads, key)
    for user, batches in streams:
        g = lookup.pop(cluster(namespace, user), None)
        if g is None:
            continue
        mask = rows[:, 0] == g
        counts = course(batches, rows[mask], old[mask], earlier[mask], current[mask])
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
        "courses, answers/changes/batched/different from v6",
        totals.tolist(),
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("extra", "downloads", "final"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--only", choices=independent_data.NAMES, nargs="+")
    parser.add_argument("--sample", type=int, default=128)
    args = parser.parse_args()
    if args.sample < 1:
        parser.error("Choose at least one learner per group")
    for name in args.only or independent_data.NAMES:
        verify(args.extra, args.downloads, args.final, name, args.sample)
