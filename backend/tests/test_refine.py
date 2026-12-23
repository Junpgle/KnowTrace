"""Independent checks for personal practice features, tree splits and worst-case loss."""

import json
import random
from copy import deepcopy

import pytest
from knowtrace.forecast_log import CourseForecast
from knowtrace.guard import LIMIT, POST_LIMIT
from knowtrace.margin import POLICY
from knowtrace.practice import PracticeHistory
from knowtrace.refine import RefinedSwitch, allowance, raw_share, serve
from knowtrace.switch import CHANGE_LIMIT, TOL, Offer, SwitchAccount
from knowtrace.switch_tree import BASE_KEYS, Forest, forest


def test_practice_history_uses_previous_occurrences_and_excludes_this_response():
    tracker = PracticeHistory()
    tracker.observe_batch([])
    with pytest.raises(ValueError):
        tracker.features("B", 0.6, 0.65)
    tracker.observe_batch([("A", 1), ("B", 0)])
    tracker.observe_batch([("A", 0), ("A", 0)])
    before = deepcopy(tracker.points)
    a = tracker.features("A", 0.6, 0.65)
    b = tracker.features("B", 0.6, 0.65)
    fresh = tracker.features("C", 0.6, 0.65)
    assert tracker.points == before
    assert a["trace_correct"] == 1 and a["trace_missed"] == 2
    assert a["trace_skill_run"] == 2 and a["trace_gap"] == 1
    assert b["trace_skill_run"] == 1 and b["trace_gap"] == 3
    assert a["trace_prior_fraction"] == pytest.approx(-0.6)
    assert b["trace_prior_batch"] == 2
    assert fresh["trace_skill"] == fresh["trace_skill_first"] == -1
    assert fresh["trace_correct"] == fresh["trace_missed"] == 0
    assert a["trace_repeat_freq"] == 1 / 4
    assert b["trace_repeat_freq"] == 2 / 4
    assert a == tracker.features("A", 0.6, 0.65)


def test_portable_tree_uses_less_than_or_equal_and_validates_input():
    doc = {"format": 1, "keys": BASE_KEYS, "trees": [[0, 1.5, 0.3, -0.4], 0.2]}
    t = Forest.load(json.dumps(doc))
    assert t.margin([1.5]) == 0.5
    assert t.margin([1.51]) == -0.2
    for bad in (
        {"format": 0},
        {"keys": BASE_KEYS[::-1]},
        {"trees": []},
        {"trees": [[-1, 2, 1, 3]]},
        {"trees": [[len(BASE_KEYS), 0, 1, 2]]},
        {"trees": [float("nan")]},
    ):
        with pytest.raises(ValueError):
            Forest.load(json.dumps({**doc, **bad}))


def _history(keys, pattern):
    state = CourseForecast()
    for i, label in enumerate(map(int, pattern)):
        skill = keys[i % len(keys)]
        pred = state.learner.observe(skill, label)
        answer = state.switch.decision(state.account, skill, pred)
        state.account.record(
            pred["v2"],
            answer["probability"],
            label,
            reference=answer["v5_probability"],
            v6=answer["v6_probability"],
        )
        state.switch.observe(skill, pred, label)
    return state


def test_installed_model_matches_known_margins_with_relabelled_skills():
    assert len(forest().keys) == 89
    assert len(forest().trees) == 320
    pattern = "1111111101111111111111111000101011"
    result = []
    for keys in (range(7), [f"math/{123 + i}" for i in range(7)]):
        state = _history(keys, pattern)
        item = keys[len(pattern) % 7]
        before = deepcopy(state.switch.practice.points)
        triplet = state.preview(item, 0.34)
        d = triplet[2]
        assert d["policy"] == POLICY
        old = RefinedSwitch.decision(state.switch, state.account, item, triplet[1])
        assert old["tree"] == pytest.approx(0.7739979005352512, abs=1e-12)
        assert d["tree"] == pytest.approx(0.7837697530015977, abs=1e-12)
        assert d["linear"] == pytest.approx(0.7896800453757646, abs=1e-12)
        assert state.preview(item, 0.34) == triplet
        assert state.switch.practice.points == before
        result.append(triplet)
    assert result[0] == result[1]


def test_current_batch_cannot_change_preceding_practice_context():
    def predict(answers):
        state = _history(range(7), "1111111101111111111111111000101011")
        model = state.switch
        assert isinstance(model, RefinedSwitch)
        rows = [(k, state.learner.predict(k), y) for k, y in zip((6, 6, 2), answers, strict=True)]
        out = []
        for skill, pred, _ in rows:
            offer = model.offer(skill, pred, state.account.changed_n, len(rows))
            if offer is not None:
                context = model.practice.features(skill, offer.base, offer.raw)
                out.append(forest().probability(offer, context))
        assert len(out) >= 2 and out[0] == out[1]
        model.observe_batch(iter(rows))
        assert model.practice.course.n == model.context.n == 37
        assert model.practice.last_accuracy == sum(answers) / 3
        assert model.practice.points[6].n == 6
        return out

    assert predict([1, 1, 0]) == predict([0, 0, 1])


def test_earned_gain_credit_and_extreme_rate_behave_differently():
    account = SwitchAccount(n=60, post_n=12, changed_n=4, excess=-0.01)
    assert allowance(account, 0.7, 6, 2) == pytest.approx(0.0005 + 0.3 * 0.01 / 2)
    for h in (0.10, 0.90):
        assert allowance(account, h, 6, 2) == account.allowance(6, 2)
        assert raw_share(account.changed_n, h) == 1
    assert raw_share(0, 0.5) == 0.30 and raw_share(1, 0.5) == 0.15
    with pytest.raises(ValueError):
        allowance(account, 0.5, 4, 5)
    account.changed_n = 10
    assert allowance(account, 0.7, 6, 2) == account.allowance(6, 2)


@pytest.mark.parametrize("adversarial", [False, True])
def test_v4_loss_caps_at_each_prefix_of_irregular_batches(adversarial):
    rng = random.Random(7712)
    for _ in range(18):
        account = SwitchAccount()
        for _ in range(28):
            size = rng.randint(1, 10)
            changes = rng.randint(0, size)
            h = rng.choice([0.06, 0.13, 0.62, 0.85, 0.98])
            active = set(rng.sample(range(size), changes))
            room = allowance(account, h, size, changes) if changes else 0
            j = account.changed_n
            batch = []
            for pos in range(size):
                base = rng.uniform(0.01, 0.99)
                offer = Offer("pooled", base, 1 - base, {}, h, pos)
                q = serve(offer, rng.random(), j, room)[0] if pos in active else base
                assert (abs(q - base) > TOL) == (pos in active)
                assert 0 < q < 1
                batch.append((base, q))
            for base, q in batch:
                account.record(base, q, int(q < base) if adversarial else rng.randrange(2))
                assert (
                    account.excess
                    <= min(
                        LIMIT * account.n,
                        POST_LIMIT * account.post_n,
                        CHANGE_LIMIT * account.changed_n,
                    )
                    + 1e-12
                )
            assert account.changed_n == j + changes
