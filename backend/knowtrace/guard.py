"""A conservative second stage for course-local, sequential model selection."""

from collections import deque
from dataclasses import dataclass
from math import sqrt

from .selector import MODELS, Selector

POLICY = "brier_guard_v2"
# Absolute excess *mean* squared error vs v2. This is a design tolerance, not
# a statistical confidence interval. The budget is local to this policy version.
LIMIT = 0.002
POST_LIMIT = 0.005


@dataclass(frozen=True)
class Rule:
    confirmations: int
    window: int
    noise_factor: float
    weight: float
    bias_window: int = 0
    min_bias: float = 0.0


STABLE_RULE = Rule(2, 5, 0.75, 0.5)
DEFAULT_RULE = Rule(2, 5, 0.75, 0.5, 10, 0.1)
BALANCED_RULE = Rule(1, 5, 0.75, 0.75)


@dataclass
class Account:
    """One ledger per policy and learner-course pair. Only charge served answers."""

    n: int = 0
    excess: float = 0.0
    post_n: int = 0
    post_limit: float | None = POST_LIMIT

    def record(self, base, served, y):
        self.excess += (served - y) ** 2 - (base - y) ** 2
        self.n += 1
        # All terms before the first changed forecast are zero. The same
        # numerator therefore measures both the overall and post-change loss.
        if self.post_n or served != base:
            self.post_n += 1

    def allowance(self, batch_size=1):
        # When an exam's answers arrive together, each item gets an equal share
        # of the unused budget. No item in that exam may borrow future outcomes.
        allowed = LIMIT + (LIMIT * self.n - self.excess) / batch_size
        if self.post_limit is not None:
            # A long warm-up may not buy a large first change. Until the first
            # adjustment, no post-change credit has accumulated.
            post = self.post_limit + (self.post_limit * self.post_n - self.excess) / batch_size
            allowed = min(allowed, post)
        return max(0.0, allowed)


def bounded_prediction(base, candidate, weight, allowance):
    """Return served probability, actual candidate weight and clipping flag."""
    delta = candidate - base
    if not weight or not delta:
        return base, 0.0, False
    # For a higher forecast the worst outcome is 0. For a lower one it is 1.
    # The maximum shift z solves z*(2*r+z)=allowance. Rationalize to avoid
    # cancellation for small budgets.
    r = base if delta > 0 else 1 - base
    if weight * abs(delta) * (2 * r + weight * abs(delta)) <= allowance:
        return base + weight * delta, weight, False
    shift = allowance / (sqrt(r * r + allowance) + r) if allowance > 0 else 0.0
    return base + (shift if delta > 0 else -shift), shift / abs(delta), True


def supports_correction(model, pred, bias):
    """Positive residual means v2 underpredicted. Only allow a higher estimate then."""
    return bias is None or model == "v2" or (pred[model] - pred["v2"]) * bias > 0


def preview(current, pred):
    """Apply the same item-level direction and limit as at submission."""
    key = current["model"]
    if not supports_correction(key, pred, current["bias"]):
        key = "v2"
    probability, weight, _ = bounded_prediction(
        pred["v2"], pred[key], current["target_weight"], current["safety"]["allowance"]
    )
    return key, probability, weight


class Guard:
    """Track all candidates, even while serving v2. No knowledge of future labels."""

    def __init__(self, rule=DEFAULT_RULE):
        self.rule = rule
        self.prefix = Selector()
        self.proposal = "v2"
        self.streak = 0
        self.squares = dict.fromkeys(MODELS, 0.0)
        self.residuals = deque()
        self.residual_n = 0
        self.residual_sum = 0.0
        self.recent = deque()
        self.recent_n = 0
        self.recent_gain = dict.fromkeys(MODELS, 0.0)

    def observe_batch(self, rows):
        """One consecutive decision point, possibly multiple simultaneous questions."""
        if not rows:
            return
        total = dict.fromkeys(MODELS, 0.0)
        for pred, y in rows:
            self.prefix.observe(pred, y)
            ref = (pred["v2"] - y) ** 2
            for key in MODELS:
                difference = ref - (pred[key] - y) ** 2
                self.squares[key] += difference * difference
                total[key] += difference
        if self.rule.bias_window:
            residual = sum(y - pred["v2"] for pred, y in rows)
            self.residuals.append((len(rows), residual))
            self.residual_n += len(rows)
            self.residual_sum += residual
            while self.residual_n - self.residuals[0][0] >= self.rule.bias_window:
                size, expired = self.residuals.popleft()
                self.residual_n -= size
                self.residual_sum -= expired
        if self.rule.window:
            self.recent.append((len(rows), total))
            self.recent_n += len(rows)
            for key in MODELS:
                self.recent_gain[key] += total[key]
            # Keep complete batches at a window boundary.
            while self.recent_n - self.recent[0][0] >= self.rule.window:
                size, expired = self.recent.popleft()
                self.recent_n -= size
                for key in MODELS:
                    self.recent_gain[key] -= expired[key]
        next_model = self.prefix.pick()
        self.streak = self.streak + 1 if next_model == self.proposal else 1
        self.proposal = next_model

    def observe(self, pred, y):
        self.observe_batch([(pred, y)])

    @property
    def bias(self):
        return self.residual_sum / self.residual_n if self.residual_n else None

    def blocked(self, pred=None):
        key = self.proposal
        if key == "v2":
            return None
        if self.streak < self.rule.confirmations:
            return "confirm"
        if self.rule.window and self.recent_gain[key] <= 0:
            return "recent"
        gap = self.prefix.errors["v2"] - self.prefix.errors[key]
        if gap < self.rule.noise_factor * sqrt(self.squares[key]):
            return "uncertain"
        if self.bias is not None and abs(self.bias) < self.rule.min_bias:
            return "calibrated"
        if pred is not None and not supports_correction(key, pred, self.bias):
            return "direction"
        return None

    def pick(self, pred=None):
        return "v2" if self.blocked(pred) else self.proposal

    def predict(self, pred, account, batch_size=1):
        model = self.pick(pred)
        if model == "v2":
            return pred["v2"], 0.0, False
        return bounded_prediction(
            pred["v2"], pred[model], self.rule.weight, account.allowance(batch_size)
        )

    def decision(self, account, pred=None):
        detail = self.prefix.decision()
        key = self.proposal
        detail.update(
            policy=POLICY,
            model=self.pick(pred),
            proposal=key,
            reason=self.blocked(pred) or detail["reason"],
            streak=self.streak,
            confirmations=self.rule.confirmations,
            recent_n=self.recent_n,
            recent_gain=self.recent_gain[key],
            advantage=self.prefix.errors["v2"] - self.prefix.errors[key],
            noise_floor=self.rule.noise_factor * sqrt(self.squares[key]),
            bias_n=self.residual_n,
            bias=self.bias,
            min_bias=self.rule.min_bias,
            target_weight=self.rule.weight if self.pick(pred) != "v2" else 0.0,
            safety={
                "n": account.n,
                "limit": LIMIT,
                "excess": account.excess / account.n if account.n else None,
                "allowance": account.allowance(),
                "post_n": account.post_n,
                "post_limit": account.post_limit,
                "post_excess": account.excess / account.post_n if account.post_n else None,
            },
        )
        if pred is not None:
            probability, weight, limited = self.predict(pred, account)
            detail.update(probability=probability, weight=weight, limited=limited)
        return detail
