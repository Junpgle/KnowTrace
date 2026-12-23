"""Sequential next-response forecasts, isolated from the v1 mastery ledger."""

import math
from collections import defaultdict
from typing import NamedTuple

from .bkt import update_mastery


class Profile(NamedTuple):
    initial: float
    learn: float
    guess: float
    slip: float
    forget: float


# Prior ability, learning, guessing, slip and per-opportunity forgetting.
# The last term is not a wall-clock decay rate.
PROFILES = tuple(
    Profile(initial, learn, guess, slip, forget)
    for initial, guess, slip in (
        (0.08, 0.08, 0.32),
        (0.2, 0.2, 0.2),
        (0.45, 0.25, 0.15),
        (0.75, 0.25, 0.1),
        (0.94, 0.25, 0.04),
        (0.99, 0.25, 0.01),
        (0.25, 0.48, 0.2),
        (0.5, 0.1, 0.3),
    )
    for learn, forget in ((0.025, 0.025), (0.14, 0.04), (0.35, 0.0))
)
VERSION = "bkt_pool_v2"
SHARE = 0.02
PRECISION = 16
HISTORY_PRIOR = 0.01


def forecast(p, guess, slip):
    return p * (1 - slip) + (1 - p) * guess


def posterior_weights(weights, chances, correct, share):
    likelihood = [w * (p if correct else 1 - p) for w, p in zip(weights, chances)]
    norm = sum(likelihood)
    return [(1 - share) * x / norm + share / len(weights) for x in likelihood]


class Learner:
    """One instance per (learner, course). Read-only predict, then observe once."""

    def __init__(self, share=SHARE, coefficients=None):
        self.share = share
        self.coefficients = COEFFICIENTS if coefficients is None else coefficients
        self.offset = Offset(PRECISION)
        self.log_ratio = 0.0
        self.count = self.hits = 0
        self.history = defaultdict(lambda: [0, 0])
        self.states = {}
        self.weights = [1 / len(PROFILES)] * len(PROFILES)
        self.local_weights = {}
        self.fixed = {}
        self.experts = [1 / 3] * 3

    def _components(self, skill):
        states = self.states.get(skill)
        if states is None:
            states = [m.initial for m in PROFILES]
        chances = [forecast(p, m.guess, m.slip) for p, m in zip(states, PROFILES)]
        return states, chances

    def predict(self, skill):
        return self._predict(skill, self._components(skill)[1])

    def _predict(self, skill, chances):
        local = self.local_weights.get(skill)
        independent = (
            sum(chances) / len(chances)
            if local is None
            else sum(w * p for w, p in zip(local, chances))
        )
        pooled = sum(w * p for w, p in zip(self.weights, chances))
        global_rate = (self.hits + 1) / (self.count + 2)
        n, hits = self.history.get(skill, (0, 0))
        shrunk = (hits + 4 * global_rate) / (n + 4)
        blend = sum(w * p for w, p in zip(self.experts, (pooled, shrunk, independent)))
        result = {
            "chance": 0.5,
            "history": global_rate,
            "skill": (hits + 1) / (n + 2),
            "shrink": shrunk,
            "fixed": forecast(self.fixed.get(skill, 0.2), 0.2, 0.1),
            "independent": independent,
            "pooled": pooled,
            "blend": blend,
        }

        result["calibrated"] = calibrated(result, not n, self.coefficients)
        result["offset"] = self.offset.predict(result["calibrated"])
        result["v2"] = combine(result["offset"], global_rate, self.log_ratio, HISTORY_PRIOR)
        return result

    def observe(self, skill, correct):
        if correct not in (0, 1):
            raise ValueError("A diagnostic response must be binary")
        states, chances = self._components(skill)
        result = self._predict(skill, chances)
        self.offset.update(result["offset"], correct)
        self.log_ratio += log_ratio_step(result["history"], result["offset"], correct)
        self.experts = posterior_weights(
            self.experts,
            [result["pooled"], result["shrink"], result["independent"]],
            correct,
            self.share,
        )
        self.weights = posterior_weights(self.weights, chances, correct, self.share)
        prior = self.local_weights.get(skill, [1 / len(PROFILES)] * len(PROFILES))
        self.local_weights[skill] = posterior_weights(prior, chances, correct, self.share)
        updated = []
        for p, pred, model in zip(states, chances, PROFILES):
            post = (
                p * (1 - model.slip) / pred
                if correct
                else p * model.slip / (p * model.slip + (1 - p) * (1 - model.guess))
            )
            updated.append(post * (1 - model.forget) + (1 - post) * model.learn)
        self.states[skill] = updated
        self.fixed[skill] = update_mastery(self.fixed.get(skill, 0.2), bool(correct))[1]
        self.count += 1
        self.hits += correct
        self.history[skill][0] += 1
        self.history[skill][1] += correct
        return result


def auc(pairs):
    """Mann–Whitney AUC with half credit for ties. None for single-class sets."""
    groups = defaultdict(lambda: [0, 0])
    for p, y in pairs:
        groups[p][y] += 1
    negatives = positives = wins = 0
    for p in sorted(groups):
        zero, one = groups[p]
        wins += one * (negatives + 0.5 * zero)
        positives += one
        negatives += zero
    return wins / (positives * negatives) if positives and negatives else None


def metrics(pairs):
    n = len(pairs)
    if not n:
        return {"brier": None, "logloss": None, "auc": None, "ece": None}
    bins = [0.0] * 10
    brier = loss = 0.0
    for p, y in pairs:
        brier += (p - y) ** 2
        loss -= math.log(max(1e-15, p if y else 1 - p))
        bins[min(9, int(10 * p))] += p - y
    return {
        "brier": brier / n,
        "logloss": loss / n,
        "auc": auc(pairs),
        "ece": sum(map(abs, bins)) / n,
    }


def features(pred, cold):
    """Log odds of strictly pre-response estimates; no user or item IDs."""

    def odds(m):
        p = min(0.999999, max(0.000001, pred[m]))
        return math.log(p / (1 - p))

    return [
        1.0,
        float(cold),
        odds("history"),
        odds("shrink"),
        odds("skill"),
        odds("pooled"),
        odds("independent"),
        odds("fixed"),
        float(cold) * odds("history"),
        float(cold) * odds("pooled"),
    ]


def calibrated(pred, cold, coefficients):
    z = sum(x * w for x, w in zip(features(pred, cold), coefficients, strict=True))
    return 1 / (1 + math.exp(-max(-12, min(12, z))))


# Fitted once on public training learners. No personal data in these coefficients.
COEFFICIENTS = (
    0.206449289,
    0.1545037684,
    0.1616091584,
    0.0778563988,
    0.1448131261,
    0.3788604316,
    -0.0264532509,
    0.1401365312,
    -0.1202146106,
    -0.007050461,
)


class Offset:
    """Online Newton update for a learner's residual ability on the logit scale."""

    def __init__(self, precision):
        self.precision = precision
        self.bias = 0.0

    def predict(self, base):
        return base / (base + (1 - base) * math.exp(-self.bias))

    def update(self, p, y):
        self.precision += p * (1 - p)
        self.bias = max(-4.0, min(4.0, self.bias + (y - p) / self.precision))


def combine(base, history, log_ratio, prior):
    odds = ((1 - prior) / prior) * math.exp(-max(-50.0, min(50.0, log_ratio)))
    return base + (history - base) / (1 + odds)


def log_ratio_step(history, base, y):
    return math.log((history if y else 1 - history) / (base if y else 1 - base))
