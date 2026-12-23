"""Causal guards and the worst-case Brier constraint, including simultaneous feedback."""

import random

import pytest
from knowtrace.guard import (
    LIMIT,
    POST_LIMIT,
    Account,
    Guard,
    bounded_prediction,
    preview,
)
from knowtrace.selector import MODELS


def predictions(base, alternative):
    return {"v2": base, "pooled": alternative, "history": base, "fixed": base}


@pytest.mark.parametrize("winner", MODELS)
def test_each_alternative_can_be_used_without_discarding_v2(winner):
    guard, ledger = Guard(), Account()
    pred = {k: float(k == winner) for k in MODELS}
    for i in range(11):
        assert guard.pick(pred) == "v2"
        if i == 10 and winner != "v2":
            assert guard.blocked() == "confirm" and guard.streak == 1
        ledger.record(pred["v2"], pred["v2"], 1)
        guard.observe(pred, 1)
    assert guard.pick(pred) == winner
    state = guard.decision(ledger, pred)
    p = state["probability"]
    assert preview(guard.decision(ledger), pred) == (winner, p, state["weight"])
    if winner != "v2":
        assert state["limited"] and 0 < state["weight"] < 0.5
        assert p**2 == pytest.approx(POST_LIMIT)


def test_check_both_bias_magnitude_and_specific_item_direction():
    g, a = Guard(), Account()
    for _ in range(12):
        g.observe(predictions(0.2, 0.8), 1)
    assert g.pick() == "pooled"
    assert g.decision(a)["bias"] == pytest.approx(0.8)
    pred = predictions(0.7, 0.58)
    assert g.decision(a, pred)["reason"] == "direction"
    assert g.predict(pred, a) == (0.7, 0, False)
    assert preview(g.decision(a), pred) == ("v2", 0.7, 0)
    for _ in range(10):
        g.observe(predictions(0.96, 0.999), 1)
    assert g.proposal == "pooled" and g.blocked() == "calibrated"
    assert g.pick() == "v2"


def test_recent_reversal_overrides_a_large_historical_advantage():
    g = Guard()
    for _ in range(20):
        g.observe(predictions(0.25, 0.9), 1)
    assert g.pick() == "pooled"
    for _ in range(5):
        g.observe(predictions(0.2, 0.3), 0)
    assert g.proposal == "pooled" and g.blocked() == "recent"
    assert g.pick() == "v2"
    for _ in range(10):
        g.observe(predictions(0.25, 0.9), 1)
    assert g.pick() == "pooled"


def test_uncertain_lead_does_not_trigger_a_switch():
    g = Guard()
    for y in [0, 0] + [1] * 8:
        g.observe(predictions(0.5, 0.95), y)
    g.observe(predictions(0.5, 0.5), 1)
    d = g.decision(Account())
    assert d["proposal"] == "pooled" and 0 < d["advantage"] < d["noise_floor"]
    assert d["reason"] == "uncertain" and d["model"] == "v2"


def test_confirmation_and_recent_windows_use_whole_batches():
    g = Guard()
    row = (predictions(0.25, 0.9), 1)
    g.observe_batch([row] * 14)
    assert g.blocked() == "confirm"
    assert g.recent_n == 14 and g.residual_n == 14
    g.observe_batch([])
    assert g.streak == 1
    g.observe_batch([row] * 3)
    assert g.pick() == "pooled" and g.recent_n == g.residual_n == 17
    g.observe_batch([row] * 4)
    assert g.recent_n == 7 and g.residual_n == 21
    g.observe_batch([row] * 3)
    assert g.recent_n == 7 and g.residual_n == 10


@pytest.mark.parametrize(
    "base,target", [(0.0, 1.0), (1.0, 0.0), (0.93, 0.98), (0.11, 0.05), (0.5, 0.5)]
)
def test_clipping_respects_both_outcomes_even_at_probability_endpoints(base, target):
    for budget in [0.0, 1e-14, 0.002, 0.025, 2.0]:
        q, w, limited = bounded_prediction(base, target, 0.5, budget)
        assert q == pytest.approx(base + w * (target - base), abs=1e-14)
        assert 0 <= w <= 0.5 and min(base, target) <= q <= max(base, target)
        worst = max((q - y) ** 2 - (base - y) ** 2 for y in (0, 1))
        assert worst <= budget + 1e-14
        if limited:
            assert worst == pytest.approx(budget, abs=1e-14)


@pytest.mark.parametrize("adversarial", [True, False])
def test_every_prefix_including_the_middle_of_a_batch_is_bounded(adversarial):
    rng = random.Random(20261220)
    a = Account()
    for _ in range(200):
        size = rng.choice([1, 1, 2, 5, 30, 91])
        cap = a.allowance(size)
        values = []
        for _ in range(size):
            base, target = rng.random(), rng.random()
            p, _, _ = bounded_prediction(base, target, 0.5, cap)
            values.append((base, p))
        rng.shuffle(values)
        for base, p in values:
            outcome = int(p < base) if adversarial else rng.randrange(2)
            a.record(base, p, outcome)
            assert a.excess <= a.n * LIMIT + 1e-11
            assert a.excess <= a.post_n * POST_LIMIT + 1e-11


def test_long_warmup_cannot_finance_a_large_first_error():
    a = Account()
    for _ in range(10000):
        a.record(0.8, 0.8, 1)
    assert a.post_n == 0 and a.allowance() == pytest.approx(POST_LIMIT)
    q, w, limited = bounded_prediction(0.95, 0.05, 0.5, a.allowance())
    assert limited and 0 < w < 0.5
    a.record(0.95, q, 1)
    assert a.excess == pytest.approx(POST_LIMIT)
    assert a.post_n == 1
    a.record(0.5, 0.5, 1)
    assert a.post_n == 2 and a.allowance() == pytest.approx(2 * POST_LIMIT)


def test_first_adjustment_inside_a_batch_cannot_spend_earlier_unused_credit():
    a = Account()
    for _ in range(50):
        a.record(0.5, 0.5, 0)
    for batch in range(24):
        n = 20
        allowed = a.allowance(n)
        for i in range(n):
            candidate = 0.5 if i < 12 else 0.01 if batch % 2 else 0.99
            q, _, _ = bounded_prediction(0.5, candidate, 0.5, allowed)
            a.record(0.5, q, int(candidate < 0.5))
            if batch == 0 and i < 12:
                assert a.post_n == 0
            assert a.excess <= min(0.002 * a.n, 0.005 * a.post_n) + 1e-10
