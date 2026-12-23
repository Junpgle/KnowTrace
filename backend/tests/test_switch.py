"""The switch predictor must be causal and stay within all three ledgers."""

import json
import random

import pytest
from knowtrace.forecast_log import CourseForecast, analyze
from knowtrace.fusion import FusionSwitch
from knowtrace.guard import LIMIT, POST_LIMIT, Account, Guard, bounded_prediction
from knowtrace.margin import POLICY
from knowtrace.predictor import Learner
from knowtrace.refine import RefinedSwitch
from knowtrace.switch import (
    CHANGE_LIMIT,
    TOL,
    WEIGHTS,
    Offer,
    Switch,
    SwitchAccount,
    raw_share,
    serve,
    target_weight,
)


def step(live, skill, y):
    p = live.learner.predict(skill)
    info = live.switch.decision(live.account, skill, p)
    live.account.record(
        p["v2"], info["probability"], y, reference=info["v5_probability"], v6=info["v6_probability"]
    )
    live.switch.observe(skill, p, y)
    assert live.learner.observe(skill, y) == p
    return p, info


def sequence(pattern):
    live = CourseForecast()
    for i, y in enumerate(map(int, pattern)):
        step(live, i % 7, y)
    return live


@pytest.mark.parametrize(
    "pattern, share, reverse, target",
    [
        ("1111111111101101011100001111000", 0.20, False, 0.70),
        ("1111111101111111111111111000101011", 0.04, True, 0.70),
        ("11111111111100101000", 0.04, False, 0.55),
    ],
)
def test_history_only_correction_and_preview(pattern, share, reverse, target):
    live = sequence(pattern)
    skill = len(pattern) % 7
    n, p, d = live.preview(skill, 0.34)
    assert n == len(pattern)
    assert live.preview(skill, 0.34) == (n, p, d)
    assert d["model"] == "pooled" and d["policy"] == POLICY
    assert d["raw_share"] == share and d["target_weight"] == target
    assert d["attempts"] == n // 7
    assert d["calibration"] == pytest.approx(
        (1 - d["tree_share"]) * d["linear"] + d["tree_share"] * d["tree"]
    )
    assert d["tree_share"] == 0.75
    assert d["reversed"] is reverse
    assert d["corrected"] == pytest.approx(share * p["pooled"] + (1 - share) * d["calibration"])
    assert (
        (d["corrected"] - p["v2"]) * (p["pooled"] - p["v2"]) < 0
        if reverse
        else d["corrected"] < p["v2"]
    )
    assert d["probability"] == pytest.approx(p["v2"] + d["weight"] * (d["corrected"] - p["v2"]))
    assert 0 < d["weight"] <= target
    # Neither the answer nor the subsequent skill can influence this prediction.
    results = []
    for y in (0, 1):
        model = sequence(pattern)
        item = model.preview(skill, 0.34)
        step(model, skill, y)
        step(model, 100 + y, 1 - y)
        results.append(item)
    assert results[0] == results[1] == (n, p, d)


def test_features_have_no_identifiers_lengths_or_current_outcome():
    live, other = CourseForecast(), CourseForecast()
    pattern = "1111111111101101011100001111000"
    for i, y in enumerate(map(int, pattern)):
        step(live, i % 7, y)
        step(other, f"course-{i % 7}", y)

    def proposed(model, key):
        p = model.learner.predict(key)
        return model.switch.offer(key, p, model.account.changed_n)

    a = proposed(live, 3)
    b = proposed(other, "course-3")
    assert a == b and a is not None
    assert len(a.inputs) == len(WEIGHTS) == 373 and tuple(a.inputs) == tuple(WEIGHTS)
    assert not {"user", "course", "skill_id", "length", "source", "answer", "target"} & set(
        a.inputs
    )
    assert a.calibrated(dict.fromkeys(WEIGHTS, 0)) == pytest.approx(a.base)


def test_extreme_histories_and_missing_evidence():
    for rate in (0.1, 0.9):
        assert raw_share(0, rate) == raw_share(22, rate) == 1
        assert target_weight(1, 100) == 0.5
    assert raw_share(0, 0.1001) == 0.3 and raw_share(1, 0.8999) == 0.2
    assert target_weight(0.2, 2) == 0.5 and target_weight(0.2, 3) == 0.65
    live = sequence("1" * 16)
    new = live.learner.predict(9)
    new["pooled"] = new["v2"] + TOL
    assert live.switch.offer(9, new, 0) is None
    assert live.switch.decision(live.account, 9, new)["probability"] == new["v2"]


@pytest.mark.parametrize("adverse", [True, False])
def test_prefix_limits_hold_with_batches_gaps_and_reversals(adverse):
    rng = random.Random(20261221)
    for _ in range(30):
        account = SwitchAccount()
        for step_number in range(45):
            size = rng.randint(1, 16)
            active = rng.sample(range(size), rng.randrange(size + 1)) if step_number >= 4 else []
            allowance = account.allowance(size, len(active)) if active else 0.0
            pending = []
            before = account.changed_n
            for pos in range(size):
                p = rng.uniform(0.03, 0.97)
                raw = 1 - p
                offer = Offer("pooled", p, raw, {}, 0.55, pos)
                q = serve(offer, rng.random(), before, allowance)[0] if pos in active else p
                assert (abs(q - p) > TOL) == (pos in active)
                pending.append((p, q))
            for p, q in pending:
                y = int(q < p) if adverse else rng.getrandbits(1)
                account.record(p, q, y)
                assert account.excess <= LIMIT * account.n + 1e-12
                assert account.excess <= POST_LIMIT * account.post_n + 1e-12
                assert account.excess <= CHANGE_LIMIT * account.changed_n + 1e-12
            assert account.changed_n == before + len(active)


def test_gaps_do_not_inflate_changed_budget():
    account = SwitchAccount()
    for _ in range(500):
        account.record(0.5, 0.5, 1)
    assert account.allowance() == CHANGE_LIMIT
    q = bounded_prediction(0.5, 0.98, 0.5, account.allowance())[0]
    account.record(0.5, q, 0)
    for _ in range(500):
        account.record(0.5, 0.5, 0)
    assert account.allowance() == pytest.approx(CHANGE_LIMIT)
    assert account.changed_n == 1 and account.post_n == 501
    assert account.safety()["changed_excess"] == pytest.approx(0.005)
    for invalid in (0, 4):
        with pytest.raises(ValueError):
            account.allowance(3, invalid)


def test_early_credit_only_spent_once_for_simultaneous_feedback():
    a = SwitchAccount(n=40, post_n=7, changed_n=2, excess=-0.006)
    assert a.protecting
    assert a.allowance(9, 3) == pytest.approx(0.001 + 0.5 * 0.006 / 3)
    a.changed_n = 10
    a.post_n = 25
    assert not a.protecting
    assert a.allowance(9, 3) > 0.002


@pytest.mark.parametrize("seed,skills", [(0, 5), (8, 120)])
def test_uninterrupted_history_carries_the_same_decisions_in_both_views(seed, skills):
    # A drop in performance tests both reversals and same-direction corrections,
    # on repeated practice and on the first attempt at a new skill.
    rng = random.Random(seed)
    pattern = [int(rng.random() < (0.95 if i < 35 else 0.35)) for i in range(120)]
    live = CourseForecast()
    events = []
    old = Guard()
    ledger = Account()
    prior, prior_ledger = Switch(), SwitchAccount()
    practice, practice_ledger = RefinedSwitch(), SwitchAccount()
    baseline, old_ledger = FusionSwitch(), SwitchAccount()
    changed = []
    for i, y in enumerate(pattern):
        k = i % skills
        p, d = step(live, k, y)
        guard = old.predict(p, ledger)[0]
        v3 = prior.decision(prior_ledger, k, p)["probability"]
        prior_ledger.record(p["v2"], v3, y)
        prior.observe(k, p, y)
        v4 = practice.decision(practice_ledger, k, p)["probability"]
        practice_ledger.record(p["v2"], v4, y)
        practice.observe(k, p, y)
        v5 = baseline.decision(old_ledger, k, p)["probability"]
        assert v5 == d["v5_probability"]
        old_ledger.record(p["v2"], v5, y)
        baseline.observe(k, p, y)
        if abs(p["v2"] - d["probability"]) > TOL:
            changed.append(
                (
                    p["v2"],
                    guard,
                    v3,
                    v4,
                    v5,
                    d["v6_probability"],
                    d["probability"],
                    y,
                    d["reversed"],
                )
            )
        events.append(
            {
                "primary_knowledge_point_id": k,
                "is_correct": y,
                "selected_model": d["model"],
                "p_v2": p["v2"],
                "p_pooled": p["pooled"],
                "p_history": p["history"],
                "p_fixed": p["fixed"],
                "policy": d["policy"],
                "basis_json": json.dumps(d),
            }
        )
        ledger.record(p["v2"], guard, y)
        old.observe(p, y)
    stats, state = analyze(events)
    s = stats["selection"]
    assert s["logged"] == s["replay"]
    assert s["current"] == live.switch.decision(live.account)
    assert state.preview(0, 0.34) == live.preview(0, 0.34)
    assert s["logged"]["changed"] == len(changed) > 0
    assert s["logged"]["changed_reversed"] == sum(q[8] for q in changed) > 0
    assert s["logged"]["changed_reversed"] < len(changed)
    for col, key in enumerate(("v2", "guard", "v3", "v4", "v5", "v6", "auto")):
        mean = sum((row[col] - row[7]) ** 2 for row in changed) / len(changed)
        assert s["logged"]["changed_brier"][key] == pytest.approx(mean)


def test_simultaneous_knowledge_point_feedback_is_applied_after_all_forecasts():
    def run(ys):
        switch = Switch()
        learner = Learner()
        for k in range(13):
            pred = learner.observe(k, 1)
            switch.observe(k, pred, 1)
        questions = [(0, ys[0]), (0, ys[1]), (1, ys[2])]
        rows = [(k, learner.predict(k), y) for k, y in questions]
        offers = [switch.offer(k, p, 0, len(rows)) for k, p, _ in rows]
        assert offers[0] == offers[1] and offers[0] is not None
        assert offers[0].attempts == offers[1].attempts == 1
        switch.observe_batch(rows)
        assert switch.context.n == 16 and switch.context.singleton == 13
        assert switch.skills[0] == (3, 14) and switch.skills[1] == (2, 15)
        return offers

    assert run([0, 0, 1]) == run([1, 1, 0])
