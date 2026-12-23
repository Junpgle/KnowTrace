"""Common chronological prediction pass. No learner IDs leave the process."""

from array import array

import numpy as np
from knowtrace.guard import (
    BALANCED_RULE,
    LIMIT,
    POST_LIMIT,
    STABLE_RULE,
    Account,
    Guard,
)
from knowtrace.predictor import Learner
from knowtrace.selector import MODELS, WARMUP

CANDIDATES = (*MODELS, "raw", "old", "half", "no_limit", "balanced", "stable", "direction", "guard")
COLUMNS = ("sequence", "prefix", "cold", "y", "clipped", "weight", "alternative", *CANDIDATES)


def predictions(batches):
    """Emit distinct batches. Predict the full batch before updating a single label."""
    learner = Learner()
    guard, balanced = Guard(), Guard(BALANCED_RULE)
    stable = Guard(STABLE_RULE)
    ledger = Account()
    other, original, single = (Account(post_limit=None) for _ in range(3))
    for batch in batches:
        size = len(batch)
        if not size:
            continue
        prefix = guard.prefix
        old = guard.proposal
        raw = min(MODELS, key=prefix.errors.get) if prefix.n >= WARMUP else "v2"
        pending = []
        for skill, y in batch:
            pred = learner.predict(skill)
            base = pred["v2"]
            active = guard.pick(pred)
            prior = stable.predict(pred, original, size)[0]
            prob, weight, clipped = guard.predict(pred, ledger, size)
            direction = guard.predict(pred, single, size)[0]
            alternative = balanced.predict(pred, other, size)[0]
            outputs = (
                prefix.n,
                skill not in learner.history,
                y,
                clipped,
                weight,
                MODELS.index(active),
                *(pred[key] for key in MODELS),
                pred[raw],
                pred[old],
                (base + pred[old]) / 2,
                base + guard.rule.weight * (pred[active] - base),
                alternative,
                prior,
                direction,
                prob,
            )
            pending.append((pred, y, prob, alternative, prior, direction, outputs))

        observed = []
        for (skill, _), (pred, y, prob, alternative, prior, direction, _) in zip(
            batch, pending, strict=True
        ):
            learner.observe(skill, y)
            observed.append((pred, y))
            ledger.record(pred["v2"], prob, y)
            other.record(pred["v2"], alternative, y)
            original.record(pred["v2"], prior, y)
            single.record(pred["v2"], direction, y)
            if ledger.excess > POST_LIMIT * ledger.post_n + 1e-10:
                raise ArithmeticError("Post-change risk limit exceeded")
            if (
                max(ledger.excess, other.excess, original.excess, single.excess)
                > LIMIT * ledger.n + 1e-10
            ):
                raise ArithmeticError("Per-prefix loss limit exceeded")
        guard.observe_batch(observed)
        balanced.observe_batch(observed)
        stable.observe_batch(observed)
        for *_, outputs in pending:
            yield outputs


def replay(streams):
    """Compact numeric buffer for scoring. Cluster IDs are ephemeral and only used for CIs."""
    data = array("d")
    learners = []
    for seq, (uid, batches) in enumerate(streams):
        learners.append(uid)
        for values in predictions(batches):
            data.append(seq)
            data.extend(values)
    matrix = np.frombuffer(data, dtype=np.float64).reshape(-1, len(COLUMNS))
    if not len(matrix):
        raise ValueError("No observations")
    return {name: matrix[:, i] for i, name in enumerate(COLUMNS)}, learners
