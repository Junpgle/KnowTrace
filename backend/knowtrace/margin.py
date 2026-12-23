"""Protect earlier benefits when sizing a mature switch.

The quantities below are cumulative excess Brier losses over v2 on one
student-course prefix. They are computed from forecasts issued before feedback.
"""

from dataclasses import dataclass, replace
from typing import NamedTuple

from . import protection
from .switch import EARLY_CHANGES, TOL

POLICY = "brier_switch_v7"
KEEP = 0.90
CONFIDENT = 0.85
MIN_SUPPORT = 0.05
SCALE = 1.35
MARGINS = (0.0, 0.001, 0.0005)


@dataclass
class MarginAccount(protection.ProtectedAccount):
    """Track both earlier forecasts with the same three denominator clocks."""

    v6_excess: float = 0.0

    def prior(self):
        return protection.ProtectedAccount(
            n=self.n,
            excess=self.v6_excess,
            post_n=self.post_n,
            post_limit=self.post_limit,
            changed_n=self.changed_n,
            reference_excess=self.reference_excess,
        )

    def record(self, base, served, y, *, reference, v6):
        if (abs(served - base) > TOL) != (abs(v6 - base) > TOL):
            raise ValueError("Inconsistent v6 adjustment clock")
        super().record(base, served, y, reference=reference)
        self.v6_excess += (v6 - y) ** 2 - (base - y) ** 2

    def floor(self):
        # After the early period v6 can always keep k of v5's lead, where
        # k = min(USUAL_KEEP, D6/D5) if D5 < 0, USUAL_KEEP otherwise.
        # Its update ensures D6' <= max(D5', k D5') for any batch prefix.
        # Hence k cannot decrease at the next boundary. Keeping KEEP5/k of
        # v6 is sufficient to retain KEEP5 of v5, even when signs change.
        if self.changed_n < EARLY_CHANGES:
            return 1.0
        k = protection.USUAL_KEEP
        if self.reference_excess < 0:
            k = min(k, self.v6_excess / self.reference_excess)
        return max(KEEP, protection.KEEP / max(protection.KEEP, k))


class Adjustment(NamedTuple):
    probability: float
    rate: float
    at_risk: bool
    allowance: float
    wanted: float


def project(account, base, previous, corrected, learned, batch_size=1, proposals=1):
    """Change only size. One pre-feedback state and slope per simultaneous batch."""
    z, distance = abs(previous - base), abs(corrected - base)
    if z <= TOL or (previous - base) * (corrected - base) <= 0:
        raise ValueError("Expected a non-tied, aligned v6 forecast")
    hard = account.allowance(batch_size, proposals, protect=False)
    if account.changed_n < EARLY_CHANGES:
        return Adjustment(previous, 1.0, False, hard, z)

    up = previous > base
    r = base if up else 1.0 - base
    worst, gain = z * (2 * r + z), z * (2 * (1 - r) - z)
    floor = account.floor()
    wanted, rate, at_risk = z, 1.0, False
    if proposals == 1:
        # Protect the sign first, then the two meaningful gain margins.
        # The lower bound below also prices the favorable outcome.
        for margin in MARGINS:
            left = -account.excess - margin * (account.changed_n + 1)
            if floor * worst <= left < worst:
                wanted = min(z, protection._shift(r, 0.99 * left))
                rate, at_risk = left / worst, True
                break
        else:
            support = 0.0 if learned is None else (learned - previous if up else previous - learned)
            if r + z >= CONFIDENT or support >= MIN_SUPPORT:
                wanted, rate = min(distance, SCALE * z), KEEP

    if account.v6_excess < 0:
        rate = min(rate, account.excess / account.v6_excess)
    rate = max(floor, rate)
    pair = replace(account, reference_excess=account.v6_excess)
    low, room = protection._bounds(pair, r, worst, gain, proposals, rate)
    room = min(room, hard)
    step = min(protection._shift(r, room), max(low, wanted))
    q = previous if abs(step - z) < 1e-15 else base + (step if up else -step)
    if abs(q - base) <= TOL:
        q = previous
    effective = min(room, abs(q - base) * (2 * r + abs(q - base)))
    return Adjustment(q, rate, at_risk, effective, wanted)
