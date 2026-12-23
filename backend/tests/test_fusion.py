"""Check the live probability, allocation, feedback boundary and comparison controls."""

import random
from math import exp, log

import pytest
from knowtrace import fusion, margin, refine
from knowtrace.forecast_log import CourseForecast
from knowtrace.guard import LIMIT, POST_LIMIT
from knowtrace.switch import CHANGE_LIMIT, TOL, Offer, SwitchAccount


def offer(base=0.6, raw=0.8, history=0.5, attempts=5):
    return Offer("pooled", base, raw, {}, history, attempts)


@pytest.mark.parametrize("up", [False, True])
def test_models_average_probabilities_on_the_same_answer(up, monkeypatch):
    class Constant:
        def __init__(self, value):
            self.value = value

        def margin(self, values):
            assert values == [0.2, 0.7]
            return self.value

    values = {"oriented": 0.2, "direct": -0.55}
    monkeypatch.setattr(fusion, "models", lambda: {k: Constant(v) for k, v in values.items()})
    anchor = log(0.8 / 0.2)
    expected = [anchor + (0.2 if up else -0.2), anchor - 0.55]
    assert fusion.probability(0.8, up, [0.2, 0.7]) == pytest.approx(
        sum(1 / (1 + exp(-x)) for x in expected) / 2
    )


def test_same_decision_is_mirrored_when_the_correctness_label_is_inverted():
    for j in (0, 1, 30):
        for lead in (False, True):
            q = fusion.serve(offer(), 0.56, 0.61, j, 0.003, lead)
            other = fusion.serve(offer(0.4, 0.2), 0.44, 0.39, j, 0.003, lead)
            assert (q.weight, q.signal_factor, q.agreement_factor) == pytest.approx(
                (other.weight, other.signal_factor, other.agreement_factor)
            )
            assert other.probability == pytest.approx(1 - q.probability)
            assert q.limited == other.limited


def test_conflict_only_spends_earned_gain_after_complete_feedback():
    # Linear and practice calibrations are on opposite sides of v2.
    yes = fusion.serve(offer(), 0.49, 0.67, 3, 0.003, True)
    no = fusion.serve(offer(), 0.49, 0.67, 3, 0.003, False)
    assert yes.calibration == no.calibration and yes.signal_factor == no.signal_factor == 1
    assert no.agreement_factor == 1 and 0.1 <= yes.agreement_factor < 1
    assert yes.limited and no.limited
    assert 0.6 < yes.probability < no.probability
    assert yes.probability**2 - 0.6**2 == pytest.approx(0.003 * yes.agreement_factor)
    same = fusion.serve(offer(), 0.61, 0.655, 3, 0.003, True)
    assert same.signal_factor == same.agreement_factor == 1
    small = fusion.serve(offer(), 0.608, 0.608, 0, 0.003, False)
    assert 0.25 < small.signal_factor < 1 and small.agreement_factor == 1
    mixed = fusion.serve(offer(), 0.58, 0.58, 0, 0.003, False)
    assert mixed.corrected > 0.6 and mixed.signal_factor == fusion.MIN_FACTOR
    tie = fusion.serve(offer(0.5, 0.5), 0.5, 0.5, 0, 0.003, True)
    assert tie.probability == 0.5 and tie.weight == 0 and not tie.limited


@pytest.mark.parametrize("h", [0.0, 0.10, 0.9, 1.0])
def test_one_sided_rate_keeps_prior_candidate_and_limit(h):
    for count in (0, 1, 9, 10):
        state = SwitchAccount(n=40, post_n=count, changed_n=count, excess=-0.001 * count)
        q = offer(history=h)
        room = refine.allowance(state, h)
        prior = refine.serve(q, q.raw, count, room)
        now = fusion.serve(q, 0.995, 0.001, count, room, True)
        assert now[:4] == prior
        assert now.calibration is None and now.target_weight == 0.5
        assert now.signal_factor == now.agreement_factor == 1
        assert fusion.raw_share(count, h) == 1


@pytest.mark.parametrize("history", [0.923, 0.515])
def test_no_model_access_until_the_gate_and_rate_allow_it(history, monkeypatch):
    def forbid(*args):
        pytest.fail("Calibration should be skipped")

    monkeypatch.setattr(fusion, "models", forbid)
    state = CourseForecast()
    for i in range(14):
        label = 1 if history > 0.90 else i % 2
        pred = state.learner.observe(i, label)
        d = state.switch.decision(state.account, i, pred)
        state.switch.observe(i, pred, label)
        state.account.record(
            pred["v2"],
            d["probability"],
            label,
            reference=d["v5_probability"],
            v6=d["v6_probability"],
        )
    assert (state.preview(15, 0.34)[2]["model"] != "v2") == (history > 0.9)


@pytest.mark.parametrize("adversarial", [False, True])
def test_all_three_brier_limits_hold_after_every_prefix(adversarial):
    rng = random.Random(50176)
    for _ in range(25):
        ledger = SwitchAccount()
        for _ in range(35):
            size = rng.randint(1, 8)
            changes = rng.randint(0, size)
            active = set(rng.sample(range(size), changes))
            history = rng.choice([0.02, 0.15, 0.39, 0.56, 0.86, 0.99])
            room = refine.allowance(ledger, history, size, changes) if changes else 0
            before = ledger.changed_n
            predictions = []
            for i in range(size):
                base = rng.uniform(0.02, 0.98)
                if i in active:
                    proposal = offer(base, rng.random(), history, rng.randrange(10))
                    value = fusion.serve(
                        proposal, rng.random(), rng.random(), before, room, ledger.excess < 0
                    )
                    q = value.probability
                    assert 0 < value.weight <= value.target_weight
                    assert abs(q - base) > TOL
                else:
                    q = base
                predictions.append((base, q))
            for base, q in predictions:
                y = int(q < base) if adversarial else int(rng.random() < 0.64)
                ledger.record(base, q, y)
                assert (
                    ledger.excess
                    <= min(
                        LIMIT * ledger.n,
                        POST_LIMIT * ledger.post_n,
                        CHANGE_LIMIT * ledger.changed_n,
                    )
                    + 1e-12
                )
            assert ledger.changed_n == before + changes


def test_mixed_answers_archive_the_issued_correction_and_replay_after_restart(tmp_path):
    from demo_course import TOPICS, build
    from fastapi.testclient import TestClient
    from knowtrace.main import create_app

    path = build(tmp_path / "quiz")

    def open_app():
        return TestClient(create_app(db_path=path, storage_dir=path.parent / "uploads"))

    url = "/api/courses/demo"
    # The last step has a weak signal, conflicting estimates, and a direction
    # reversal. Known prior answers are used only to construct this test case.
    pattern = "111111111111100110010101"
    live = CourseForecast()
    with open_app() as client:
        for i, label in enumerate(map(int, pattern)):
            skill = i % 4
            result = client.post(
                url + "/quiz-sessions",
                json={
                    "count": 1,
                    "mode": "adaptive",
                    "unanswered_only": True,
                    "focus_id": f"kp{skill}",
                },
            )
            result.raise_for_status()
            session = result.json()
            item = session["items"][0]
            assert "forecast" not in item and "result" not in item
            code, number = item["question_version_id"].split("-")
            assert code == f"q{skill}"
            right = TOPICS[skill][1][int(number)][1]
            route = "/api/quiz-items/" + item["quiz_item_id"] + "/answer"
            request = {
                "client_request_id": f"archived-{i}",
                "response": right if label else not right,
            }
            pred = live.learner.predict(skill)
            expected = live.switch.decision(live.account, skill, pred)
            answer = client.post(route, json=request)
            answer.raise_for_status()
            saved = answer.json()
            assert saved["is_correct"] == bool(label)
            record = saved["forecast"]
            detail = record["selection"]
            assert record["history_size"] == i and detail["policy"] == margin.POLICY
            assert detail["probability"] == pytest.approx(expected["probability"], abs=1e-12)
            live.account.record(
                pred["v2"],
                expected["probability"],
                label,
                reference=expected["v5_probability"],
                v6=expected["v6_probability"],
            )
            live.switch.observe(skill, pred, label)
            live.learner.observe(skill, label)
        assert detail["reversed"] and detail["limited"]
        safety = detail["safety"]
        assert 0 < safety["agreement_factor"] < 1 and 0 < safety["signal_factor"] < 1
        worst = max((detail["probability"] - y) ** 2 - (record["p_v2"] - y) ** 2 for y in (0, 1))
        assert worst == pytest.approx(safety["allowance"], abs=1e-12)
    with open_app() as client:
        assert client.post(route, json=request).json() == saved
        reopened = client.get("/api/quiz-sessions/" + session["id"]).json()["items"][0]
        assert reopened["result"]["forecast"] == record
        stats = client.get(url + "/learning-report").json()["insights"]["scores"]["selection"]
        assert stats["replay"] == stats["logged"] and stats["logged"]["n"] == len(pattern)
        assert stats["logged"]["changed"] == live.account.changed_n
        assert stats["logged"]["changed_delta"] == pytest.approx(
            live.account.excess / live.account.changed_n
        )
        assert stats["logged"]["changed_reversed"] > 0
        assert stats["logged"]["changed_brier"]["v4"] != stats["logged"]["changed_brier"]["auto"]
