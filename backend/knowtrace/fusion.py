"""Causal probability calibration on the original, fixed switch gate."""

from functools import lru_cache
from math import exp, log
from pathlib import Path
from typing import NamedTuple

from . import refine
from .guard import bounded_prediction
from .switch import MIX, TOL
from .switch_tree import Forest

POLICY = "brier_switch_v5"
MODELS = ("oriented", "direct")
TREE_SHARE = refine.TREE_SHARE
FIRST_SHARE = 0.20
LATER_SHARE = 0.04
NEW_WEIGHT = 0.55
PRACTICED_WEIGHT = 0.70
SIGNAL_SCALE = 0.025
MIN_FACTOR = 0.25


def model_path(name):
    if name not in MODELS:
        raise ValueError("Unknown target")
    return Path(__file__).with_name(f"fusion_{name}.json")


@lru_cache(maxsize=1)
def models():
    bundle = {key: Forest.load(model_path(key).read_bytes()) for key in MODELS}
    if len({model.keys for model in bundle.values()}) != 1:
        raise ValueError("Inconsistent calibration schema")
    return bundle


def probability(base, up, values):
    """Both models use v2 as offset. Undo orientation before averaging probabilities."""
    p = min(1.0 - 1e-12, max(1e-12, base))
    logit = log(p / (1 - p))
    total = 0.0
    for name, model in models().items():
        margin = model.margin(values)
        if name == "oriented":
            margin = logit + (margin if up else -margin)
        else:
            margin += logit
        total += 1.0 / (1.0 + exp(-min(25.0, max(-25.0, margin))))
    return total / len(MODELS)


def tree_estimate(offer, practice):
    inputs = {**offer.inputs, **practice}
    keys = next(iter(models().values())).keys
    values = [inputs[key] for key in keys]
    return probability(offer.base, offer.up, values)


def raw_share(changes, history):
    if history <= 0.10 or history >= 0.90:
        return 1.0
    return LATER_SHARE if changes else FIRST_SHARE


class Forecast(NamedTuple):
    probability: float
    weight: float
    limited: bool
    corrected: float
    target_weight: float
    calibration: float | None
    agreement_factor: float
    signal_factor: float


def serve(offer, linear, tree, changes, room, ahead):
    """Both discounts use only information available before the feedback batch."""
    share = raw_share(changes, offer.history)
    base = offer.base
    agreement = signal = 1.0
    if share == 1.0:
        corrected = offer.raw
        target = MIX
        learned = None
    else:
        target = PRACTICED_WEIGHT if offer.attempts >= 3 else NEW_WEIGHT
        learned = refine.blend(linear, tree)
        corrected = share * offer.raw + (1.0 - share) * learned
        direction = 1.0 if corrected > base else -1.0
        # Give a weak or conflicting correction less room to move the forecast.
        support = direction * (learned - base)
        signal = MIN_FACTOR + (1.0 - MIN_FACTOR) * min(1.0, max(0.0, support / SIGNAL_SCALE))
        if ahead and (tree - base) * (linear - base) <= 0:
            magnitude = abs(learned - base)
            agreement = 0.10 + 0.90 * magnitude / (magnitude + 1.5 * abs(tree - linear) + 1e-10)
        room *= agreement
        room *= signal
    q, weight, limited = bounded_prediction(base, corrected, target, room)
    if abs(q - base) <= TOL:
        q, weight, limited, target = base, 0.0, False, 0.0
    return Forecast(q, weight, limited, corrected, target, learned, agreement, signal)


class FusionSwitch(refine.RefinedSwitch):
    def decision(self, account, skill=None, pred=None):
        history = self.context.history if pred is None else pred["history"]
        share = raw_share(account.changed_n, history)
        if share == 1.0:
            # The one-sided branch and its budget are exactly the prior policy.
            detail = super().decision(account, skill, pred)
            detail["policy"] = POLICY
            return detail
        # Ask for the course-level gate and allowance without evaluating the v4
        # item model. Item-specific direction checks still run in offer().
        detail = super().decision(account)
        detail.update(policy=POLICY, raw_share=share)
        if pred is None:
            if detail["model"] != "v2":
                detail["target_weight"] = PRACTICED_WEIGHT
            return detail
        offer = self.offer(skill, pred, account.changed_n)
        if offer is None:
            if detail["model"] != "v2":
                detail["reason"] = self.gate.blocked(pred) or "tie"
            detail.update(
                model="v2", probability=pred["v2"], weight=0.0, limited=False, target_weight=0.0
            )
            return detail
        linear = offer.calibrated()
        context = self.practice.features(skill, offer.base, offer.raw)
        tree = tree_estimate(offer, context)
        room = refine.allowance(account, history)
        outcome = serve(offer, linear, tree, account.changed_n, room, account.excess < 0)
        detail["safety"].update(
            allowance=room * outcome.agreement_factor * outcome.signal_factor,
            agreement_factor=outcome.agreement_factor,
            signal_factor=outcome.signal_factor,
        )
        detail.update(
            attempts=offer.attempts,
            tree=tree,
            linear=linear,
            tree_share=TREE_SHARE,
            target_weight=outcome.target_weight,
            calibration=outcome.calibration,
            corrected=outcome.corrected,
            reversed=(outcome.corrected - offer.base) * (offer.raw - offer.base) < 0.0,
            probability=outcome.probability,
            weight=outcome.weight,
            limited=outcome.limited,
        )
        if not outcome.weight:
            detail.update(model="v2", reason="tie")
        return detail
