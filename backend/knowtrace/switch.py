"""Calibration and a separate loss limit for the forecasts actually changed."""

from collections import deque
from dataclasses import dataclass
from math import exp, log, log1p, sqrt
from typing import NamedTuple

from .guard import Account, Guard, bounded_prediction
from .selector import COST
from .switch_weights import WEIGHTS

POLICY = "brier_switch_v3"
TOL = 1e-12
CHANGE_LIMIT = 0.005
EARLY_CHANGES = 10
FIRST_SHARE = 0.30
CREDIT_SHARE = 0.50
EARLY_ALLOWANCE = 0.001
LATER_SHARE = 0.20
PRACTICED_MIX = 0.65
MIX = 0.50


@dataclass
class SwitchAccount(Account):
    """Losses are identical in the three ledgers, only the denominators differ."""

    changed_n: int = 0

    def record(self, base, served, y):
        if abs(served - base) > TOL:
            self.changed_n += 1
        super().record(base, served, y)

    def allowance(self, batch_size=1, proposals=None, *, protect=True):
        # Count only proposed adjustments for the third budget. All proposals in
        # a simultaneous batch see this same allowance, computed before feedback.
        h = batch_size if proposals is None else proposals
        if not 1 <= h <= batch_size:
            raise ValueError("Invalid number of changes in the feedback batch")
        remaining = CHANGE_LIMIT * self.changed_n - self.excess
        allowance = min(super().allowance(batch_size), CHANGE_LIMIT + remaining / h)
        if protect and self.protecting:
            # In short histories spend at most 50% of the accumulated gain plus
            # 0.001 per adjustment. A later loss may still outweigh that gain.
            allowance = min(allowance, EARLY_ALLOWANCE + CREDIT_SHARE * (-self.excess) / h)
        return max(0.0, allowance)

    @property
    def protecting(self):
        return 0 < self.changed_n < EARLY_CHANGES and self.excess < 0

    def safety(self):
        return {
            "changed_n": self.changed_n,
            "changed_limit": CHANGE_LIMIT,
            "changed_excess": self.excess / self.changed_n if self.changed_n else None,
            "early_changes": EARLY_CHANGES,
            "protecting": self.protecting,
        }


def _clip(value, low, high):
    return min(high, max(low, value))


def _stress(gate, key, direction, p, gap, move):
    """Margins after ONE hypothetical adverse outcome, never the actual answer.

    A sensitivity feature, not a forecast of next eligibility. Use whole past
    feedback batches when expiring recent observations, as the gate does.
    """
    loss = move * (2 * p + move)
    lead = gap - loss - COST[key]
    margin = gap - loss - gate.rule.noise_factor * sqrt(gate.squares[key] + loss**2)
    recent = gate.recent_gain[key] - loss
    size = gate.recent_n + 1
    for n, expired in gate.recent:
        if size - n < gate.rule.window:
            break
        recent -= expired[key]
        size -= n
    bias = direction * gate.residual_sum - p
    size = gate.residual_n + 1
    for n, expired in gate.residuals:
        if size - n < gate.rule.bias_window:
            break
        bias -= direction * expired
        size -= n
    bias -= gate.rule.min_bias * size
    return {
        "mbias": _clip(bias, -1, 1),
        "mrecent": 4 * _clip(recent, -0.25, 0.25),
        "madv": 2 * _clip(margin, -0.4, 0.6),
        "mgap": 2 * _clip(lead, -0.4, 0.6),
        "stable": float(lead >= 0 and margin >= 0 and recent > 0 and bias >= 0),
    }


def _interactions(features):
    """Frozen second-order terms, with no repeated or squared terms."""
    axes = ("early", "up", "p", "move")
    names = tuple(k for k in features if k not in ("one", "skill_n"))
    for i, axis in enumerate(axes):
        for name in names:
            if name not in axes[: i + 1]:
                features[axis + "_" + name] = features[axis] * features[name]
    return features


@dataclass
class PracticeContext:
    """Bounded summaries of the learner's preceding course history."""

    n: int = 0
    hits: int = 0
    same: int = 0
    same_result: int = 0
    same_both: int = 0
    long_run: int = 0
    repeated: int = 0
    recency: float = 0
    singleton: int = 0
    skill_run: int = 0
    longest: int = 0
    result_run: int = 0
    hit_hit: int = 0
    miss_hit: int = 0
    last_y: int | None = None
    last_skill: object = None

    def observe(self, skill, last_position, y, singleton):
        consecutive = self.n > 0 and self.last_skill == skill
        self.same += consecutive
        self.same_result += self.last_y == y
        self.same_both += consecutive and self.last_y == y
        self.hit_hit += int(self.last_y == 1 and y)
        self.miss_hit += int(self.last_y == 0 and y)
        self.skill_run = self.skill_run + 1 if consecutive else 1
        self.longest = max(self.longest, self.skill_run)
        self.long_run += self.skill_run >= 3
        self.result_run = self.result_run + 1 if self.last_y == y else 1
        self.singleton += singleton
        if last_position is not None:
            gap = self.n - last_position
            self.repeated += gap <= 5
            self.recency += 1 / gap
        self.hits += y
        self.n += 1
        self.last_skill, self.last_y = skill, y

    @property
    def history(self):
        return (self.hits + 1) / (self.n + 2)

    def extend(self, skill, inputs):
        # The gate has required at least eleven prior observations.
        n = self.n
        previous_hits = self.hits - self.last_y
        after_hit = (self.hit_hit + 1) / (previous_hits + 2)
        after_miss = (self.miss_hit + 1) / (n - 1 - previous_hits + 2)
        momentum = after_hit - after_miss
        same = self.same / (n - 1)
        stable = self.same_result / (n - 1)
        current = float(self.last_skill == skill)
        run = min(log1p(self.skill_run), 4) / 2
        context = {
            "ctxauto": 2 * momentum,
            "ctxaccuracy": 2 * (self.hits / n - 0.5),
            "ctxsame": same,
            "ctxmass": self.repeated / n,
            "ctxlast": current,
            "ctxstreak": run,
            "ctxsingle": self.singleton / n,
            "ctxconsist": 2 * (stable - 0.5),
            "ctxsuccess": min(log1p(self.result_run), 4) / 2,
            "ctxordered": self.same_both / n,
            "ctxlocal": self.recency / n,
            "ctxrepeat": self.long_run / n,
            "ctxchain": run * current,
            "ctxrun": self.longest / n,
            "ctxreturns": (1 - same) * self.repeated / n,
            "ctxerrors": 1 - stable,
            "ctxex": self.singleton / n * momentum * 3,
            "ctxsame_errors": 3 * (same - self.same_both / n),
        }
        inputs.update(context)
        for key, value in context.items():
            for name in (
                "up",
                "early",
                "move",
                "p",
                "history",
                "fixed",
                "strength",
                "cold",
                "independent",
                "skill",
                "err1",
            ):
                inputs[key + "_" + name] = value * inputs[name]


class Offer(NamedTuple):
    model: str
    base: float
    raw: float
    inputs: dict
    history: float
    attempts: int

    @property
    def up(self):
        return self.raw > self.base

    @property
    def oriented(self):
        # Probability of the outcome favoured by the initial proposal.
        return self.base if self.up else 1.0 - self.base

    def calibrated(self, weights=WEIGHTS):
        p = _clip(self.oriented, 1e-12, 1.0 - 1e-12)
        offset = sum(weights[name] * value for name, value in self.inputs.items())
        odds = _clip(log(p / (1 - p)) + offset, -25.0, 25.0)
        q = 1.0 / (1.0 + exp(-odds))
        return q if self.up else 1 - q


def raw_share(changes, history):
    # Avoid extrapolating a learned reversal from a nearly one-sided history.
    if history <= 0.1 or history >= 0.9:
        return 1.0
    return FIRST_SHARE if changes == 0 else LATER_SHARE


def target_weight(share, attempts):
    return PRACTICED_MIX if attempts >= 3 and share < 1 else MIX


def serve(offer, calibrated, changes, allowance):
    """The raw candidate anchors the corrected estimate, which can cross v2."""
    share = raw_share(changes, offer.history)
    target = target_weight(share, offer.attempts)
    corrected = share * offer.raw + (1 - share) * calibrated
    p, weight, limited = bounded_prediction(offer.base, corrected, target, allowance)
    if abs(p - offer.base) <= TOL:
        return offer.base, 0.0, False, corrected
    return p, weight, limited, corrected


class Switch:
    """One instance per learner and course. The original gate remains a comparator."""

    def __init__(self):
        self.gate = Guard()
        self.skills = {}
        self.context = PracticeContext()
        self.residuals = deque(maxlen=20)

    def observe_batch(self, rows):
        """Rows are (skill, pre-response predictions, outcome) in stable order."""
        pending = []
        if not hasattr(rows, "__len__"):
            rows = list(rows)
        for i, (skill, pred, y) in enumerate(rows):
            count, last = self.skills.get(skill, (0, None))
            self.context.observe(skill, last, y, len(rows) == 1)
            self.skills[skill] = (count + 1, self.gate.prefix.n + i)
            self.residuals.append(y - pred["v2"])
            pending.append((pred, y))
        self.gate.observe_batch(pending)

    def observe(self, skill, pred, y):
        self.observe_batch([(skill, pred, y)])

    def offer(self, skill, pred, changes, batch_size=1):
        gate = self.gate
        key = gate.pick(pred)
        base, raw = pred["v2"], pred[key]
        # Match the earlier half-mixture's definition of an actual switch.
        # Its minimum budget is 0.002, so clipping cannot turn a real one into a tie.
        if key == "v2" or abs(base + MIX * (raw - base) - base) <= TOL:
            return None
        direction = 1 if raw > base else -1
        p = base if direction > 0 else 1 - base
        move = abs(raw - base)
        n = gate.prefix.n
        count, last = self.skills.get(skill, (0, n))
        gap = gate.prefix.errors["v2"] - gate.prefix.errors[key]

        def difference(name):
            return direction * (pred[name] - base)

        features = {
            "one": 1.0,
            "up": direction,
            "early": 1 / (1 + changes),
            "total": _clip(log(n / 60), -2, 3),
            "changes": min(log1p(changes / 5), 3) - 0.5,
            "batch": min(log(batch_size), 2) / 2,
            "p": (p - 0.5) * 3,
            "move": (move - 0.08) * 6,
            "history": 4 * _clip(difference("history"), -0.4, 0.4),
            "fixed": 2.5 * difference("fixed"),
            "pool": 6 * difference("pooled"),
            "strength": 5 * (abs(gate.bias) - 0.2),
            "streak": min(log1p(gate.streak / 10), 3) - 1,
            "gain": min(gap / sqrt(gate.squares[key]), 4) - 1,
            "recent": min(gate.recent_gain[key] / gate.recent_n, 0.15) * 10,
            "ispool": float(key == "pooled"),
            **_stress(gate, key, direction, p, gap, move),
            "cold": float(count == 0),
            "shrink": 3 * difference("shrink"),
            "independent": 3 * difference("independent"),
            "skill": 3 * difference("skill"),
            "offset": 3 * difference("offset"),
            "cal": 3 * difference("calibrated"),
            "space": min(log1p(n - last), 5) / 2,
            "skill_n": min(log1p(count), 5) / 2,
            "skills": min(log(len(self.skills)), 5) / 2,
            "unique": 2 * len(self.skills) / n,
        }
        past = list(self.residuals)
        for window, scale in ((1, 1), (3, 2), (5, 3), (20, 4)):
            recent = past[-window:]
            features[f"err{window}"] = direction * scale * sum(recent) / len(recent)
        self.context.extend(skill, _interactions(features))
        return Offer(key, base, raw, features, pred["history"], count)

    def decision(self, account, skill=None, pred=None):
        detail = self.gate.decision(account)
        detail["policy"] = POLICY
        detail["safety"].update(account.safety())
        detail["raw_share"] = raw_share(account.changed_n, self.context.history)
        if detail["model"] != "v2":
            # No item has been specified yet. Show the maximum permitted for
            # this course, then narrow it to the actual skill below.
            detail["target_weight"] = PRACTICED_MIX if detail["raw_share"] < 1 else MIX
        if pred is None:
            return detail
        offer = self.offer(skill, pred, account.changed_n)
        if offer is None:
            if detail["model"] != "v2":
                detail.update(reason=self.gate.blocked(pred) or "tie")
            detail.update(
                model="v2", probability=pred["v2"], weight=0.0, limited=False, target_weight=0.0
            )
            return detail
        share = raw_share(account.changed_n, offer.history)
        probability = offer.calibrated() if share < 1 else offer.raw
        q, weight, limited, corrected = serve(
            offer, probability, account.changed_n, account.allowance()
        )
        detail.update(
            raw_share=share,
            attempts=offer.attempts,
            target_weight=target_weight(share, offer.attempts),
            calibration=probability if share < 1 else None,
            corrected=corrected,
            reversed=(corrected - offer.base) * (offer.raw - offer.base) < 0,
            probability=q,
            weight=weight,
            limited=limited,
        )
        if not weight:
            detail.update(model="v2", reason="tie", target_weight=0.0)
        return detail
