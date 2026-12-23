"""Sequential calibration v4. The original eligibility gate and v2 stay frozen."""

from .guard import bounded_prediction
from .practice import PracticeHistory
from .switch import (
    CREDIT_SHARE,
    EARLY_ALLOWANCE,
    FIRST_SHARE,
    MIX,
    PRACTICED_MIX,
    TOL,
    Switch,
    target_weight,
)
from .switch_tree import forest

POLICY = "brier_switch_v4"
TREE_SHARE = 0.75
LATER_SHARE = 0.15
EARLY_GAIN_SHARE = 0.30
EARLY_ROOM = 0.0005


def raw_share(changes, history):
    if history <= 0.1 or history >= 0.9:
        return 1.0
    return FIRST_SHARE if not changes else LATER_SHARE


def allowance(account, history, batch_size=1, proposals=None):
    """Keep the same three hard limits. Protect more of an early gain when recalibrating."""
    if raw_share(account.changed_n, history) == 1:
        return account.allowance(batch_size, proposals)
    room = account.allowance(batch_size, proposals, protect=False)
    if account.protecting:
        h = batch_size if proposals is None else proposals
        room = min(room, EARLY_ROOM + EARLY_GAIN_SHARE * (-account.excess) / h)
    return room


def blend(linear, tree):
    return (1.0 - TREE_SHARE) * linear + TREE_SHARE * tree


def serve(offer, calibrated, changes, room):
    """Apply this same final step in the live service and paired experiments."""
    share = raw_share(changes, offer.history)
    weight = target_weight(share, offer.attempts)
    corrected = share * offer.raw + (1 - share) * calibrated
    q, actual, limited = bounded_prediction(offer.base, corrected, weight, room)
    if abs(q - offer.base) <= TOL:
        return offer.base, 0.0, False, corrected
    return q, actual, limited, corrected


class RefinedSwitch(Switch):
    def __init__(self):
        super().__init__()
        self.practice = PracticeHistory()

    def observe_batch(self, rows):
        if not hasattr(rows, "__len__"):
            rows = list(rows)
        self.practice.observe_batch([(k, y) for k, _, y in rows])
        super().observe_batch(rows)

    def decision(self, account, skill=None, pred=None):
        detail = self.gate.decision(account)
        history = self.context.history if pred is None else pred["history"]
        share = raw_share(account.changed_n, history)
        room = allowance(account, history)
        safety = detail["safety"]
        safety.update(account.safety())
        safety.update(
            allowance=room,
            early_room=EARLY_ALLOWANCE if share == 1 else EARLY_ROOM,
            gain_share=CREDIT_SHARE if share == 1 else EARLY_GAIN_SHARE,
        )
        detail.update(policy=POLICY, raw_share=share)
        if pred is None:
            if detail["model"] != "v2":
                detail["target_weight"] = MIX if share == 1 else PRACTICED_MIX
            return detail

        offer = self.offer(skill, pred, account.changed_n)
        if offer is None:
            if detail["model"] != "v2":
                detail["reason"] = self.gate.blocked(pred) or "tie"
            detail.update(
                model="v2", probability=pred["v2"], weight=0.0, limited=False, target_weight=0.0
            )
            return detail

        calibrated = offer.raw
        if share < 1:
            linear = offer.calibrated()
            practice = self.practice.features(skill, offer.base, offer.raw)
            tree = forest().probability(offer, practice)
            calibrated = blend(linear, tree)
            detail.update(linear=linear, tree=tree, tree_share=TREE_SHARE)

        q, weight, limited, corrected = serve(offer, calibrated, account.changed_n, room)
        detail.update(
            attempts=offer.attempts,
            target_weight=target_weight(share, offer.attempts),
            calibration=calibrated if share < 1 else None,
            corrected=corrected,
            reversed=(corrected - offer.base) * (offer.raw - offer.base) < 0,
            probability=q,
            weight=weight,
            limited=limited,
        )
        if not weight:
            detail.update(model="v2", reason="tie", target_weight=0.0)
        return detail
