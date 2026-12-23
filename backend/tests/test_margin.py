"""Exercise both directions, the early boundary and every partial feedback prefix."""

import random
from copy import copy
from itertools import permutations, product

import pytest
from knowtrace import fusion, margin, protection, refine
from knowtrace.forecast_log import CourseForecast
from knowtrace.guard import LIMIT, POST_LIMIT
from knowtrace.switch import CHANGE_LIMIT, TOL, Offer


def check(ac):
    assert (
        ac.excess
        <= min(
            LIMIT * ac.n,
            POST_LIMIT * ac.post_n,
            CHANGE_LIMIT * ac.changed_n,
            protection.envelope(ac.reference_excess),
            protection.envelope(ac.v6_excess, margin.KEEP),
        )
        + 1e-12
    )
    assert ac.v6_excess <= protection.envelope(ac.reference_excess) + 1e-12


def issue(ac, p, raw, tree, linear, rate, attempts, size, changes):
    offer = Offer("pooled", p, raw, {}, rate, attempts)
    room = refine.allowance(ac.reference(), rate, size, changes)
    f = fusion.serve(offer, linear, tree, ac.changed_n, room, ac.reference_excess < 0)
    q5 = f.probability
    q6 = protection.project(
        ac.prior(), p, q5, f.corrected, f.target_weight, f.calibration is None, size, changes
    ).probability
    step = margin.project(ac, p, q6, f.corrected, f.calibration, size, changes)
    assert step.rate >= ac.floor() and step.rate <= 1
    if ac.changed_n < 10:
        assert step.probability == q6
    assert (step.probability - p) * (q6 - p) > 0 and abs(step.probability - p) > TOL
    assert 0 < step.probability < 1
    assert abs(step.probability - p) <= abs(f.corrected - p) + TOL
    return p, step.probability, q5, q6


def test_all_permutations_with_limited_credit_and_fallback():
    for old, ref, real in [
        (-0.010, -0.0075, -0.0075),
        (-0.010, -0.008, -0.0075),
        (-0.01, -0.012, -0.011),
        (0.003, -0.001, -0.00095),
        (0.003, 0.002, 0.001),
    ]:
        start = margin.MarginAccount(
            n=80, post_n=19, changed_n=12, excess=real, reference_excess=old, v6_excess=ref
        )
        items = [
            issue(start, p, r, t, l, 0.5, 5, 4, 3)
            for p, r, t, l in [
                (0.7, 0.91, 0.90, 0.85),
                (0.95, 0.7, 0.35, 0.6),
                (0.02, 0.3, 0.04, 0.5),
            ]
        ]
        items.append((0.1, 0.1, 0.1, 0.1))
        for order in permutations(items):
            for labels in product((0, 1), repeat=4):
                ac = copy(start)
                for (p, q, q5, q6), y in zip(order, labels, strict=True):
                    ac.record(p, q, y, reference=q5, v6=q6)
                    check(ac)
                assert ac.floor() <= start.floor() + 1e-10


@pytest.mark.parametrize("adversary", [False, True])
def test_random_stream_respects_both_references_with_tied_batches(adversary):
    rng = random.Random(101)
    moved = 0
    for _ in range(12):
        ac = margin.MarginAccount()
        for _ in range(80):
            b = rng.choice([1, 1, 1, 2, 6, 13])
            h = rng.randint(1, b)
            rate = rng.choice([0.07, 0.1, rng.random(), 0.9, 0.92])
            initial = copy(ac)
            items = [
                issue(
                    ac,
                    rng.uniform(0.0001, 0.9999),
                    rng.random(),
                    rng.random(),
                    rng.random(),
                    rate,
                    rng.randrange(12),
                    b,
                    h,
                )
                for _ in range(h)
            ]
            items.extend([(0.7, 0.7, 0.7, 0.7)] * (b - h))
            assert ac == initial
            rng.shuffle(items)
            for p, q, q5, q6 in items:
                moved += abs(q - q6) > TOL
                y = int(q < p) if adversary and ac.changed_n > 12 else rng.randrange(2)
                ac.record(p, q, y, reference=q5, v6=q6)
                check(ac)
            assert ac.floor() <= initial.floor() + 1e-10
    assert moved


def test_live_references_and_probability_weight_are_independently_reproducible():
    rng = random.Random(409)
    moved = 0
    for n in (2, 12, 80):
        live = CourseForecast()
        gate = protection.ProtectedSwitch()
        ledger = protection.ProtectedAccount()
        for i in range(200):
            k = i % n
            _, pred, d = live.preview(k, 0.34)
            shadow = gate.decision(ledger, k, pred)
            assert d["v6_probability"] == shadow["probability"]
            assert d["v5_probability"] == shadow["v5_probability"]
            assert d["model"] == shadow["model"]
            p, q = pred["v2"], d["probability"]
            if d["weight"]:
                assert q == pytest.approx(p + d["weight"] * (d["corrected"] - p), abs=TOL)
                assert 0 < d["weight"] <= d["target_weight"] <= 1
            moved += abs(q - shadow["probability"]) > TOL
            y = int(rng.random() < (0.96 if i < 60 else 0.40))
            ledger.record(p, d["v6_probability"], y, reference=d["v5_probability"])
            live.account.record(p, q, y, reference=d["v5_probability"], v6=d["v6_probability"])
            gate.observe(k, pred, y)
            live.switch.observe(k, pred, y)
            live.learner.observe(k, y)
            check(live.account)
    assert moved


def test_invalid_aligned_probabilities_do_not_advance_clocks():
    a = margin.MarginAccount()
    for x, ref in ((0.5, 0.6), (0.6, 0.5)):
        with pytest.raises(ValueError):
            a.record(0.5, 0.6, 1, reference=ref, v6=x)
        assert a == margin.MarginAccount()
    for p in (0.5, 0.1):
        with pytest.raises(ValueError):
            margin.project(a, 0.5, p, 0.6, 0.62)
    with pytest.raises(ValueError):
        margin.project(a, 0.5, 0.55, 0.6, 0.62, 1, 2)
