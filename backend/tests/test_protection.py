"""Per-course v5 comparison, including favorable feedback and partial batches."""

import itertools
import random
from copy import copy

import pytest
from knowtrace import fusion, protection, refine
from knowtrace.guard import LIMIT, POST_LIMIT
from knowtrace.predictor import Learner
from knowtrace.switch import CHANGE_LIMIT, TOL, Offer


def check(account):
    assert account.excess <= protection.envelope(account.reference_excess) + 1e-12
    for loss in (account.excess, account.reference_excess):
        assert loss <= LIMIT * account.n + 1e-12
        assert loss <= POST_LIMIT * account.post_n + 1e-12
        assert loss <= CHANGE_LIMIT * account.changed_n + 1e-12


def issued(account, p, raw, rate, attempts, linear, tree, size=1, changes=1):
    candidate = Offer("pooled", p, raw, {}, rate, attempts)
    shadow = account.reference()
    room = refine.allowance(shadow, rate, size, changes)
    prior = fusion.serve(candidate, linear, tree, shadow.changed_n, room, shadow.excess < 0)
    result = protection.project(
        account,
        p,
        prior.probability,
        prior.corrected,
        prior.target_weight,
        prior.calibration is None,
        size,
        changes,
    )
    assert 0 < result.weight <= result.target_weight <= 1
    assert 0 < result.probability < 1
    assert abs(result.probability - p) > TOL
    assert result.probability == pytest.approx(p + result.weight * (prior.corrected - p), abs=1e-12)
    assert (result.probability - p) * (prior.probability - p) > 0
    for y in (0, 1):
        assert (result.probability - y) ** 2 - (p - y) ** 2 <= result.allowance + 1e-12
    return p, result.probability, prior.probability


@pytest.mark.parametrize("label", [0, 1])
def test_data_structures_after_sixteen_correct_answers(label):
    from demo_course import STRUCTURES

    model, baseline, learner = protection.ProtectedSwitch(), fusion.FusionSwitch(), Learner()
    account = protection.ProtectedAccount()
    for i, (topic, *_) in enumerate(STRUCTURES):
        skill = "ds0" if topic == "栈" else f"ds{i}"
        pred = learner.predict(skill)
        before = copy(account)
        current = model.decision(account, skill, pred)
        old = baseline.decision(account.reference(), skill, pred)
        assert before == account
        assert current["v5_probability"] == old["probability"]
        assert current["model"] == old["model"]
        assert current == model.decision(account, skill, pred)
        y = label if i == 16 else 1
        account.record(pred["v2"], current["probability"], y, reference=old["probability"])
        model.observe(skill, pred, y)
        baseline.observe(skill, pred, y)
        learner.observe(skill, y)
        check(account)
    assert account.n == 17 and account.changed_n == 6
    assert current["safety"]["at_risk"] and current["limited"]
    assert pred["v2"] < current["probability"] < current["v5_probability"]
    assert account.excess < 0
    if label == 0:
        assert account.reference_excess > 0
    else:
        assert account.reference_excess < account.excess


@pytest.mark.parametrize("adversarial", [False, True])
def test_random_batches_every_prefix_and_mixed_fallbacks(adversarial):
    rng = random.Random(16537)
    for _ in range(24):
        account = protection.ProtectedAccount()
        for _ in range(55):
            size = rng.randint(1, 8)
            changes = rng.randint(1, size)
            slots = set(rng.sample(range(size), changes))
            rate = rng.choice([0.05, 0.1, 0.5, 0.9, 0.95, rng.random()])
            decisions = []
            snapshot = copy(account)
            for j in range(size):
                p = rng.uniform(1e-5, 1 - 1e-5)
                if j not in slots:
                    decisions.append((p, p, p))
                    continue
                decisions.append(
                    issued(
                        account,
                        p,
                        rng.random(),
                        rate,
                        rng.randint(0, 15),
                        rng.random(),
                        rng.random(),
                        size,
                        changes,
                    )
                )
            assert account == snapshot
            for p, q, ref in decisions:
                y = int(q < p) if adversarial else rng.randint(0, 1)
                account.record(p, q, y, reference=ref)
                check(account)


def test_all_outcomes_and_orders_with_a_shared_batch_budget():
    for current, old in [(-0.008, -0.01), (-0.014, -0.01), (-0.0001, 0.001), (0.002, 0.002)]:
        base = protection.ProtectedAccount(
            n=50, post_n=15, changed_n=12, excess=current, reference_excess=old
        )
        rows = [
            issued(base, p, r, 0.55, 6, a, b, 4, 3)
            for p, r, a, b in [(0.6, 0.8, 0.75, 0.8), (0.7, 0.5, 0.4, 0.6), (0.05, 0.9, 0.2, 0.04)]
        ]
        rows.append((0.2, 0.2, 0.2))
        for order in itertools.permutations(rows):
            for outcomes in itertools.product((0, 1), repeat=4):
                ledger = copy(base)
                for (p, q, ref), y in zip(order, outcomes, strict=True):
                    ledger.record(p, q, y, reference=ref)
                    check(ledger)


def test_a_small_lead_cannot_be_spent_twice_or_discarded_after_a_correct_answer():
    # The lower Brier bound forces a nonzero minimum shift even if the
    # conservative desired shift is smaller. Mirror it for a lower forecast.
    for p, prev, raw in [(0.5, 0.502, 0.6), (0.5, 0.498, 0.4)]:
        account = protection.ProtectedAccount(
            n=20,
            post_n=5,
            changed_n=5,
            excess=-0.00152,
            reference_excess=-0.00152 / protection.KEEP,
        )
        result = protection.project(account, p, prev, raw, 0.5, True)
        assert result.at_risk
        assert 0 < abs(result.probability - p) < abs(prev - p)
        for y in (1, 0):
            ledger = copy(account)
            ledger.record(p, result.probability, y, reference=prev)
            check(ledger)


def test_near_ties_and_invalid_inputs():
    ref = 0.5 + 1.01 * TOL
    account = protection.ProtectedAccount(
        n=40, post_n=6, changed_n=6, excess=-0.00075, reference_excess=-0.001
    )
    q = protection.project(account, 0.5, ref, 0.5 + 2.02 * TOL, 0.5, True)
    assert abs(q.probability - 0.5) > TOL
    account.record(0.5, q.probability, 0, reference=ref)
    check(account)
    with pytest.raises(ValueError):
        account.record(0.7, 0.7, 0, reference=0.701)
    with pytest.raises(ValueError):
        protection.project(account, 0.5, 0.51, 0.3, 0.5, True)
    with pytest.raises(ValueError):
        protection.project(account, 0.5, 0.51, 0.7, 0.5, True, 2, 3)
