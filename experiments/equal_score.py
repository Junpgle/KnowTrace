"""Score the same questions and learner-course histories under all switch rules."""

from dataclasses import dataclass

import numpy as np
from knowtrace import refine
from knowtrace.guard import LIMIT, POST_LIMIT, bounded_prediction
from knowtrace.selector import MODELS
from knowtrace.switch import CHANGE_LIMIT, TOL, Offer, SwitchAccount, serve

from .equal_fit import predict
from .risk_stats import regressions, scores

SEED = 20261221
PRIMARY = ("v2", "guard", "switch")


@dataclass
class Trajectories:
    user: np.ndarray
    pairs: np.ndarray
    items: np.ndarray
    predictions: dict
    limited: np.ndarray
    reversed: np.ndarray
    raw: int

    @classmethod
    def combine(cls, parts):
        # Pair numbers are local to a table. Preserve student keys across SLP subjects.
        rows = []
        offset = 0
        for part in parts:
            items = part.items.copy()
            items[:, 0] += offset
            offset += len(part.user)
            rows.append(items)
        return cls(
            np.concatenate([p.user for p in parts]),
            np.concatenate([p.pairs for p in parts]),
            np.concatenate(rows),
            {k: np.concatenate([p.predictions[k] for p in parts]) for k in parts[0].predictions},
            np.concatenate([p.limited for p in parts]),
            np.concatenate([p.reversed for p in parts]),
            sum(p.raw for p in parts),
        )


def simulate(rows, calibrated, variant="switch"):
    """Use a separate ledger in each arm, skipping answers with zero excess loss.

    Unchanged rows advance the clocks but do not affect D. The first proposal
    position starts the safety clock, which can be later than the beginning
    of the first affected feedback batch used for the descriptive post window.
    """
    n = len(rows)
    served = np.empty(n)
    limited = np.zeros(n, bool)
    reversed_direction = np.zeros(n, bool)
    if not n:
        raise ValueError("Expected at least one proposal")
    if variant not in (
        "switch",
        "refine",
        "cap",
        "save",
        "pilot",
        "initial",
        "same_direction",
        "no_save",
    ):
        raise ValueError("Unknown intervention")
    starts = np.flatnonzero(np.r_[True, (np.diff(rows[:, 0]) != 0) | (np.diff(rows[:, 1]) != 0)])
    last = None
    for left, right in zip(starts, np.r_[starts[1:], n], strict=True):
        group, prefix, size, position, j = map(int, rows[left, :5])
        if group != last:
            ledger = SwitchAccount()
            first = prefix + position
            last = group
        if ledger.changed_n != j or ledger.n > prefix:
            raise ArithmeticError("Inconsistent proposal or feedback order")
        ledger.n = prefix
        ledger.post_n = max(0, prefix - first)
        if variant == "refine":
            allowance = refine.allowance(ledger, float(rows[left, 10]), size, int(right - left))
        else:
            allowance = ledger.allowance(
                size,
                int(right - left),
                protect=variant not in ("cap", "no_save", "pilot", "initial"),
            )
        if variant in ("pilot", "initial") and ledger.protecting:
            # Restore the 60% early credit used before the final transfer check.
            allowance = min(allowance, 0.001 - 0.6 * ledger.excess / (right - left))
        for i in range(left, right):
            _, _, _, pos, prev, base, raw, _, y, model, history, attempts = rows[i].tolist()
            if (
                prev != j
                or not 0 <= pos < size
                or ledger.n > prefix + pos
                or history != rows[left, 10]
            ):
                raise ArithmeticError("Inconsistent simultaneous batch")
            offer = Offer(MODELS[int(model)], base, raw, {}, history, int(attempts))
            if variant in ("cap", "save", "pilot", "initial"):
                candidate, target = raw, 0.5
                if variant == "pilot":
                    share = 0.40 if not j else 0.30
                    candidate = share * raw + (1 - share) * calibrated[i]
                elif variant == "initial" and 0.10 < history < 0.90:
                    share = 0.50 if not j else 0.20
                    candidate = share * raw + (1 - share) * calibrated[i]
                    target = 0.65 if attempts >= 3 else 0.5
                q, _, limited[i] = bounded_prediction(base, candidate, target, allowance)
            else:
                issue = refine.serve if variant == "refine" else serve
                q, _, limited[i], corrected = issue(offer, float(calibrated[i]), j, allowance)
                if (corrected - base) * (raw - base) < 0:
                    if variant == "same_direction":
                        q, _, limited[i], _ = serve(offer, raw, j, allowance)
                    else:
                        reversed_direction[i] = True
            if not 0 < q < 1 or abs(q - base) <= TOL:
                raise ArithmeticError(
                    "Different actual adjustment mask: re-evaluate without matching"
                )
            served[i] = q
            ledger.n = prefix + int(pos)
            ledger.post_n = ledger.n - first
            ledger.record(base, q, y)
            ceiling = min(
                LIMIT * ledger.n, POST_LIMIT * ledger.post_n, CHANGE_LIMIT * ledger.changed_n
            )
            if ledger.excess > ceiling + 1e-10:
                raise ArithmeticError("Prefix bound violated")
    return served, limited, reversed_direction


def run(part, models, *, crossfit):
    rows, pairs = part["items"], part["pairs"]
    if not len(rows):
        raise ValueError("No interventions in this data source")
    if not np.array_equal(np.bincount(rows[:, 0].astype(int), minlength=len(pairs)), pairs[:, 5]):
        raise ArithmeticError("Inconsistent course counts")
    if np.any(abs(rows[:, 7] - rows[:, 5]) <= TOL):
        raise ArithmeticError("Inactive row in the matched comparison")
    estimates = {
        k: predict(part, weights[0 if crossfit else 1], crossfit=crossfit)
        for k, weights in models.items()
    }
    results = {"v2": rows[:, 5], "raw": rows[:, 6], "guard": rows[:, 7]}
    for variant in (
        "cap",
        "save",
        "pilot",
        "initial",
        "micro_fit",
        "same_direction",
        "no_save",
        "switch",
    ):
        calibration = estimates.get(variant, estimates["switch"])
        q, limited, reversed_direction = simulate(
            rows, calibration, "switch" if variant == "micro_fit" else variant
        )
        results[variant] = q
    return Trajectories(
        part["user"], pairs, rows, results, limited, reversed_direction, int(part["raw"])
    )


def by_person(user, values):
    _, codes, counts = np.unique(user, return_inverse=True, return_counts=True)
    return np.bincount(codes, weights=values) / counts


def benefit(delta, user):
    avg = by_person(user, delta)
    return {
        **regressions(delta),
        "above_0005": int((delta < -0.0005 - TOL).sum()),
        "people_better": int((avg < -TOL).sum()),
        "people_worse": int((avg > TOL).sum()),
        "people_over_002": int((avg > 0.002 + TOL).sum()),
        "people_any_better": len(np.unique(user[delta < -TOL])),
        "people_above_0001": int((avg < -0.0001 - TOL).sum()),
        "people_above_0005": int((avg < -0.0005 - TOL).sum()),
        "people_above_001": int((avg < -0.001 - TOL).sum()),
    }


def transition(before, after):
    old, new = before < -TOL, after < -TOL
    return {
        "retained": int((old & new).sum()),
        "lost": int((old & ~new).sum()),
        "added": int((~old & new).sum()),
        "lost_to_worse": int((old & (after > TOL)).sum()),
        "worse_to_better": int(((before > TOL) & new).sum()),
        "worse_again": int(((before > TOL) & (after > TOL)).sum()),
        "improved_vs_guard": int((after < before - TOL).sum()),
        "declined_vs_guard": int((after > before + TOL).sum()),
    }


def intervals(users, lengths, old, new, repeats):
    """Two-sided percentile intervals. Draw learners with all courses intact."""
    _, codes, counts = np.unique(users, return_inverse=True, return_counts=True)
    if len(counts) < 2:
        return {}

    def aggregate(values):
        return np.bincount(codes, weights=values)

    s1, s2 = aggregate(old) / counts, aggregate(new) / counts
    mat = np.column_stack(
        [
            aggregate(lengths),
            counts,
            np.ones_like(counts),
            aggregate(lengths * new),
            aggregate(lengths * (new - old)),
            aggregate(new),
            aggregate(new - old),
            s2,
            s2 - s1,
            (s2 < -TOL).astype(int) - (s1 < -TOL).astype(int),
        ]
    )
    names = (
        "brier_vs_v2",
        "brier_vs_guard",
        "macro_vs_v2",
        "macro_vs_guard",
        "person_vs_v2",
        "person_vs_guard",
        "benefit_share_vs_guard",
    )

    def ratio(sums):
        return sums[..., 3:] / sums[..., [0, 0, 1, 1, 2, 2, 2]]

    rng = np.random.default_rng(SEED)
    draws = []
    for start in range(0, repeats, 16):
        ids = rng.integers(len(counts), size=(min(16, repeats - start), len(counts)))
        draws.append(ratio(mat[ids].sum(axis=1)))
    ci = np.quantile(np.concatenate(draws), [0.025, 0.975], axis=0)
    return dict(zip(names, np.vstack([ratio(mat.sum(axis=0)), ci]).T.tolist(), strict=True))


def summarize(users, lengths, losses, details, repeats=0):
    result = {
        "courses": len(users),
        "people": len(np.unique(users)),
        "n": int(lengths.sum()),
        "models": {},
    }
    for key, means in losses.items():
        record = details.get(key, {})
        record.update(
            brier=float(np.average(means, weights=lengths)),
            macro_brier=float(means.mean()),
            person_brier=float(by_person(users, means).mean()),
        )
        record.update(benefit(means - losses["v2"], users))
        result["models"][key] = record
    old, new = (losses[k] - losses["v2"] for k in ("guard", "switch"))
    result["groups"] = transition(old, new)
    result["learners"] = transition(by_person(users, old), by_person(users, new))
    if repeats:
        result["ci"] = intervals(users, lengths, old, new, repeats)
    if "v3" in losses:
        prior = losses["v3"] - losses["v2"]
        changes = transition(by_person(users, prior), by_person(users, new))
        result["learners_vs_v3"] = {
            key.replace("guard", "v3"): value for key, value in changes.items()
        }
        if repeats:
            result["ci"].update(
                {
                    key.replace("guard", "v3"): interval
                    for key, interval in intervals(users, lengths, prior, new, repeats).items()
                    if key.endswith("_vs_guard")
                }
            )
    return result


def matched(data, mask=None, *, full=False, repeats=0):
    if mask is None:
        mask = slice(None)
    rows = data.items[mask]
    idx = np.flatnonzero(np.r_[True, np.diff(rows[:, 0]) != 0])
    lengths = np.diff(np.r_[idx, len(rows)])
    users = data.user[rows[idx, 0].astype(int)]
    y = rows[:, 8]
    details, losses = {}, {}
    primary = (*PRIMARY, "v3") if "v3" in data.predictions else PRIMARY
    for method in data.predictions if full else primary:
        p = data.predictions[method][mask]
        if full:
            record, means = scores(p, y, idx, lengths)
            record["mean_shift"] = float(np.abs(p - rows[:, 5]).mean())
            record["changes"] = int((np.abs(p - rows[:, 5]) > TOL).sum())
            details[method] = record
        else:
            means = np.add.reduceat((p - y) ** 2, idx) / lengths
        losses[method] = means
    result = summarize(users, lengths, losses, details, repeats)
    result.update(limited=int(data.limited[mask].sum()), reversed=int(data.reversed[mask].sum()))
    if full:
        shifts = abs(data.predictions["switch"][mask] - rows[:, 5])
        result["at_least_001"] = int((shifts >= 0.001).sum())
        result["at_least_005"] = int((shifts >= 0.005).sum())
        result["min_shift"] = float(shifts.min())
        result["median_shift"] = float(np.median(shifts))
    return result


def windows(data, repeats=0):
    index = data.items[:, 0].astype(int)
    y = data.items[:, 8]
    n, onset, base, post, guard, changed = data.pairs.T
    deltas = {"v2": np.zeros_like(n), "guard": guard - base}
    for key in ("switch", "v3"):
        if key in data.predictions:
            deltas[key] = np.bincount(
                index,
                weights=(data.predictions[key] - y) ** 2 - (data.predictions["v2"] - y) ** 2,
                minlength=len(n),
            )
    active = changed > 0
    result = {}
    for name, mask, total, length in (
        ("all", np.ones(len(n), bool), base, n),
        ("active", active, base, n),
        ("post", active, post, n - onset),
    ):
        losses = {k: (total[mask] + d[mask]) / length[mask] for k, d in deltas.items()}
        result[name] = summarize(
            data.user[mask], length[mask], losses, {}, repeats if name == "post" else 0
        )
    return result


def evaluate(data, repeats=0, *, strata=False):
    out = {
        "raw": data.raw,
        **windows(data, repeats if strata else 0),
        "same_items": matched(data, full=True, repeats=repeats),
    }
    k = data.pairs[data.items[:, 0].astype(int), 5]
    prior = data.items[:, 4]
    masks = {"first": prior == 0, "later": prior > 0}
    if strata:
        h = data.items[:, 10]
        groups = data.items[:, 0].astype(int)
        # Retrospective diagnostics only. The production code cannot know the
        # number of changes yet to come or whether a later reversal will occur.
        ever = np.bincount(groups, weights=data.reversed)[groups] > 0
        shift = np.abs(data.predictions["switch"] - data.predictions["v2"])
        masks.update(
            once=k == 1,
            two_to_five=(k >= 2) & (k <= 5),
            six_to_twenty=(k >= 6) & (k <= 20),
            longer=k > 20,
            reversed=data.reversed,
            aligned=~data.reversed,
            ever_reversed=ever,
            never_reversed=~ever,
            shift_001=shift >= 0.001,
            shift_005=shift >= 0.005,
            practiced=data.items[:, 11] >= 3,
            early_skill=data.items[:, 11] < 3,
            extreme=(h <= 0.1) | (h >= 0.9),
            regular=(h > 0.1) & (h < 0.9),
            singleton=data.items[:, 2] == 1,
            simultaneous=data.items[:, 2] > 1,
        )
    for key, mask in masks.items():
        if np.any(mask):
            out[key] = matched(
                data, mask, repeats=repeats if strata and key in ("first", "later") else 0
            )
    return out
