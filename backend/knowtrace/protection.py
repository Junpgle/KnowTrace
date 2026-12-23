"""Keep a causal v5 reference on the identical learner-course prefix.

R and D denote cumulative excess squared errors of this policy and v5 over
fixed v2.  For either next answer we require R' <= max(D', KEEP * D').
Thus a prefix on which v5 was ahead retains at least KEEP of its gain. A
prefix on which v5 was behind cannot lose more. This is a course-level bound,
not a promise about one question, an unseen population or cross-course means.
"""

from dataclasses import dataclass
from math import sqrt
from typing import NamedTuple

from . import fusion
from .switch import EARLY_CHANGES, TOL, SwitchAccount

POLICY = "brier_switch_v6"
KEEP = 0.75
USUAL_KEEP = 0.95
GAIN_BUDGET = 0.95
MIN_CHANGES = 3
MIN_SHIFT = 0.05
SCALE = 1.35


@dataclass
class ProtectedAccount(SwitchAccount):
    """The paired forecasts use identical question, post-change and change clocks."""

    reference_excess: float = 0.0

    def reference(self):
        return SwitchAccount(
            n=self.n,
            excess=self.reference_excess,
            post_n=self.post_n,
            post_limit=self.post_limit,
            changed_n=self.changed_n,
        )

    def record(self, base, served, y, *, reference):
        if (abs(served - base) > TOL) != (abs(reference - base) > TOL):
            raise ValueError("Inconsistent adjustment clocks")
        self.reference_excess += (reference - y) ** 2 - (base - y) ** 2
        super().record(base, served, y)


class Projection(NamedTuple):
    probability: float
    weight: float
    limited: bool
    target_weight: float
    allowance: float
    retention: float
    at_risk: bool


def envelope(excess, rate=KEEP):
    return max(excess, rate * excess)


def _shift(r, budget):
    """Invert z(2r+z) for z >= 0 without subtracting nearly equal roots."""
    return budget / (sqrt(r * r + budget) + r) if budget > 0 else 0.0


def _bounds(account, r, worst, gain, proposals, rate):
    actual, prior = account.excess, account.reference_excess
    if proposals == 1:
        # Check the two endpoints exactly, including a possible change of sign.
        upper = envelope(prior + worst, rate) - actual
        lower = actual - envelope(prior - gain, rate)
    else:
        # A common supporting line of the convex envelope for an entire batch.
        # At most this fraction of the initial slack may be consumed per item.
        # Summing over any prefix then proves the same inequality, in any order.
        slope = rate if prior < 0 else 1.0
        slack = max(0.0, slope * prior - actual) / proposals
        upper = slope * worst + slack
        lower = slope * gain - slack
    # A shrink can throw away too much gain on the *favorable* outcome.
    # Invert z(2(1-r)-z) on [0, 1-r] to enforce the lower bound too.
    left = 1.0 - r
    minimum = lower / (left + sqrt(max(0.0, left * left - lower))) if lower > 0 else 0.0
    return minimum, max(0.0, upper)


def project(account, base, previous, corrected, target, one_sided, batch_size=1, proposals=1):
    """Project a non-tied v5 forecast before seeing any feedback from its batch."""
    hard = account.allowance(batch_size, proposals, protect=False)
    z, distance = abs(previous - base), abs(corrected - base)
    if z <= TOL or (previous - base) * (corrected - base) <= 0:
        raise ValueError("Expected a non-tied, aligned reference forecast")
    up = previous > base
    r = base if up else 1 - base
    worst, gain = z * (2 * r + z), z * (2 * (1 - r) - z)
    lead = -account.excess
    at_risk = proposals == 1 and account.changed_n < EARLY_CHANGES and KEEP * worst <= lead < worst
    rate = KEEP if at_risk else USUAL_KEEP
    if account.reference_excess < 0:
        # After a guarded step, raise the retention target only as far as
        # the current pair of ledgers already supports.
        rate = max(KEEP, min(rate, account.excess / account.reference_excess))
    low, room = _bounds(account, r, worst, gain, proposals, rate)
    room = min(hard, room)
    wanted = z
    if at_risk:
        wanted = min(z, _shift(r, GAIN_BUDGET * lead))
    elif account.changed_n >= MIN_CHANGES and (one_sided or target * distance >= MIN_SHIFT):
        target = min(1.0, SCALE * target)
        wanted = target * distance
    step = min(_shift(r, room), max(low, wanted))
    # Keep unchanged forecasts bit-identical, including unclipped mixtures.
    q = previous if abs(step - z) < 1e-15 else base + (step if up else -step)
    if abs(q - base) <= TOL:
        # Projecting a shift just over the tie tolerance can land on the
        # other side of that tolerance. Preserve both adjustment clocks.
        q = previous
    weight = min(target, abs(q - base) / distance)
    limited = abs(q - base) + 1e-15 < target * distance
    if limited:
        # Expose the effective allowance after all restrictions, not the
        # larger reference budget that may have been withheld.
        room = min(room, abs(q - base) * (2 * r + abs(q - base)))
    return Projection(q, weight, limited, target, room, rate, at_risk)


class ProtectedSwitch(fusion.FusionSwitch):
    def decision(self, account, skill=None, pred=None):
        detail = super().decision(account.reference(), skill, pred)
        detail["policy"] = POLICY
        safety = detail["safety"]
        safety.update(account.safety())
        safety.update(
            excess=account.excess / account.n if account.n else None,
            post_excess=account.excess / account.post_n if account.post_n else None,
            reference_excess=account.reference_excess,
            retention=KEEP,
            at_risk=False,
            allowance=account.allowance(protect=False),
        )
        if pred is None:
            if detail["model"] != "v2" and account.changed_n >= MIN_CHANGES:
                detail["target_weight"] = min(1.0, SCALE * detail["target_weight"])
            return detail

        detail["v5_probability"] = detail["probability"]
        if not detail["weight"]:
            return detail
        outcome = project(
            account,
            pred["v2"],
            detail["probability"],
            detail["corrected"],
            detail["target_weight"],
            detail["raw_share"] == 1,
        )
        detail.update(
            probability=outcome.probability,
            weight=outcome.weight,
            limited=outcome.limited,
            target_weight=outcome.target_weight,
        )
        safety.update(
            allowance=outcome.allowance,
            retention=outcome.retention,
            at_risk=outcome.at_risk,
        )
        return detail
