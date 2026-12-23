"""Personal model selection, causality, upgrade boundaries and transaction integrity."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from itertools import pairwise

import pytest
from demo_course import build, simulate, simulate_selection
from fastapi.testclient import TestClient
from knowtrace.db import connect
from knowtrace.forecast_log import analyze, prepare_forecast
from knowtrace.guard import Account, Guard
from knowtrace.main import create_app
from knowtrace.margin import POLICY
from knowtrace.predictor import Learner
from knowtrace.quiz_api import _eligible_quiz_rows
from knowtrace.selector import COST, MODELS, WARMUP, Selector


@pytest.mark.parametrize("winner", MODELS)
def test_every_candidate_can_win_only_after_warmup(winner):
    s = Selector()
    assert s.decision()["leader"] is None
    assert all(x["adjusted"] is None for x in s.decision()["criteria"].values())
    for _ in range(WARMUP):
        assert s.pick() == "v2" and s.decision()["reason"] == "warmup"
        s.observe({m: float(m == winner) for m in MODELS}, 1)
    assert s.pick() == s.decision()["leader"] == winner
    for key, value in s.decision()["criteria"].items():
        assert value["adjusted"] == pytest.approx(value["brier"] + COST[key] / WARMUP)


def test_guard_shrinks_and_ties_are_deterministic():
    s = Selector()
    probabilities = {"v2": 0.4, "pooled": 0.41, "history": 0.4, "fixed": 0.4}
    for _ in range(10):
        s.observe(probabilities, 1)
    assert s.decision()["leader"] == "pooled"
    assert s.pick() == "v2" and s.decision()["reason"] == "guard"
    for _ in range(10):
        s.observe(probabilities, 1)
    assert s.pick() == "pooled"
    s.errors.update(v2=COST["pooled"], pooled=0)
    assert s.pick() == "v2"


def test_prefix_choices_ignore_current_outcome_and_can_switch_back():
    learner, selector = Learner(), Selector()
    events, probabilities, choices = [], [], []
    guard, ledger = Guard(), Account()
    guarded, mixed = [], []
    for i, y in enumerate([1] * 18 + [0] * 5 + [1] * 20):
        k = i % 4
        before = selector.decision()
        choices.append(selector.pick())
        pred = learner.predict(k)
        probabilities.append(pred[choices[-1]])
        guarded.append(guard.pick(pred))
        mixed.append(guard.predict(pred, ledger)[0])
        event = {
            "primary_knowledge_point_id": k,
            "p_before": learner.fixed.get(k, 0.2),
            "parameters_json": '{"p_guess":0.2,"p_slip":0.1}',
            "p_v2": None,
        }
        for outcome in (0, 1):
            report, _ = analyze([*events, {**event, "is_correct": outcome}])
            assert report["selection"]["replay"]["recent"] == guarded[-12:]
        assert selector.decision() == before
        events.append({**event, "is_correct": y})
        ledger.record(pred["v2"], mixed[-1], y)
        guard.observe(pred, y)
        selector.observe(learner.observe(k, y), y)
    result, _ = analyze(events)
    replay = result["selection"]["replay"]
    assert "pooled" in choices and choices[-1] == "v2"
    assert "pooled" in guarded and guarded[-1] == "v2" and guarded != choices
    assert replay["switches"] == sum(a != b for a, b in pairwise(guarded))
    assert result["selection"]["logged"]["n"] == 0
    expected = sum((p - r["is_correct"]) ** 2 for p, r in zip(probabilities, events, strict=True))
    assert replay["models"]["old"]["brier"] == round(expected / len(events), 6)
    expected = sum((p - r["is_correct"]) ** 2 for p, r in zip(mixed, events, strict=True))
    assert replay["models"]["guard"]["brier"] == round(expected / len(events), 6)


@pytest.fixture
def sample(tmp_path):
    path = build(tmp_path / "demo")
    simulate_selection(path)
    return path


def client_for(path):
    return TestClient(create_app(db_path=path, storage_dir=path.parent / "uploads"))


def insights(client, course="structures"):
    response = client.get(f"/api/courses/{course}/learning-report")
    response.raise_for_status()
    return response.json()["insights"]


def next_stack(client):
    response = client.post(
        "/api/courses/structures/quiz-sessions",
        json={"count": 1, "mode": "adaptive", "focus_id": "ds0", "unanswered_only": True},
    )
    response.raise_for_status()
    quiz = response.json()
    item = quiz["items"][0]
    assert "result" not in item and "forecast" not in item
    return "/api/quiz-items/" + item["quiz_item_id"] + "/answer", "/api/quiz-sessions/" + quiz["id"]


@pytest.mark.parametrize("response", [False, True])
def test_each_course_is_independent_and_frozen_on_submit(sample, response):
    simulate(sample)
    payload = {"client_request_id": "test-v4-archived", "response": response}
    with client_for(sample) as c:
        a, b = insights(c, "demo"), insights(c)
        assert a["scores"]["selection"]["current"]["model"] == "v2"
        selection = b["scores"]["selection"]
        assert selection["current"]["model"] == "pooled"
        assert selection["logged"] == selection["replay"]
        assert selection["logged"]["counts"] == {"v2": 11, "pooled": 5}
        step = b["path"][0]
        assert step["prediction_model"] == "pooled"
        assert all(r["prediction_model"] is None for r in b["path"] if r["prediction"] is None)
        url, session = next_stack(c)
        result = c.post(url, json=payload).json()
        saved = result["forecast"]
        assert saved["history_size"] == 16 and saved["p_pooled"] != saved["p_v2"]
        # v5 risks the entire early gain on a single miss. Charge its own
        # counterfactual amount while protecting the real course ledger.
        decision = saved["selection"]
        weight = decision["weight"]
        assert 0 < weight < 0.5
        probability = saved["p_v2"] + weight * (saved["p_pooled"] - saved["p_v2"])
        safety = selection["current"]["safety"]
        assert safety["changed_n"] == 5 and safety["protecting"]
        prior = decision["v5_probability"]
        assert prior**2 - saved["p_v2"] ** 2 == pytest.approx(
            0.001 - 0.5 * safety["reference_excess"]
        )
        assert prior > probability > saved["p_v2"]
        assert probability**2 - saved["p_v2"] ** 2 == pytest.approx(
            -0.95 * safety["changed_n"] * safety["changed_excess"]
        )
        assert decision["safety"]["at_risk"]
        assert decision["safety"]["allowance"] == pytest.approx(probability**2 - saved["p_v2"] ** 2)
        assert decision == {
            **selection["current"],
            "probability": probability,
            "v5_probability": prior,
            "v6_probability": probability,
            "target_weight": 0.50,
            "weight": weight,
            "limited": True,
            "safety": {**safety, "at_risk": True, "allowance": decision["safety"]["allowance"]},
            "attempts": 5,
            "calibration": None,
            "corrected": saved["p_pooled"],
            "reversed": False,
        }
        assert decision["raw_share"] == 1
        assert saved["selection"]["policy"] == POLICY
        assert selection["logged"]["limited"] == 5
        assert selection["logged"]["post_n"] == 5
        assert selection["logged"]["post_delta"] == selection["current"]["safety"]["post_excess"]
        assert selection["logged"]["changed"] == 5
        assert selection["logged"]["changed_worse"] == 0
        assert selection["logged"]["changed_delta"] < 0
        assert step["prediction_weight"] == weight
        assert step["prediction"] == round(probability, 4)
        assert result["mastery"]["model"] == "bkt_v1"
        assert insights(c, "demo") == a
    with client_for(sample) as c:
        assert c.post(url, json=payload).json() == result
        restored = c.get(session).json()["items"][0]["result"]
        assert restored["forecast"] == saved
        choices = insights(c)["scores"]["selection"]
        assert choices["logged"] == choices["replay"] and choices["logged"]["n"] == 17
        assert choices["logged"]["changed_delta"] < 0
        if not result["is_correct"]:
            same = choices["logged"]["changed_brier"]
            assert same["auto"] < same["v2"] < same["v5"]
            assert choices["current"]["model"] == "v2"
            assert choices["current"]["reason"] == "recent"


def test_mixed_old_versions_are_usable_but_not_backfilled(sample):
    with connect(sample) as db:
        ids = db.execute("""SELECT a.id,i.session_id FROM answer_records a
            JOIN quiz_items i ON a.quiz_item_id=i.id ORDER BY a.answered_at,a.rowid""").fetchall()
        db.execute("DELETE FROM response_forecasts WHERE answer_record_id=?", (ids[0][0],))
        db.execute("DELETE FROM forecast_choices WHERE answer_record_id=?", (ids[1][0],))
        db.execute(
            "UPDATE forecast_choices SET policy='old' WHERE answer_record_id=?", (ids[2][0],)
        )
    with client_for(sample) as c:
        scores = insights(c)["scores"]
        assert (scores["n"], scores["logged"]["n"], scores["selection"]["logged"]["n"]) == (
            16,
            15,
            13,
        )
        assert scores["selection"]["logged"]["counts"] == {"v2": 8, "pooled": 5}
        assert scores["selection"]["current"]["model"] == "pooled"
        old = [c.get("/api/quiz-sessions/" + s).json()["items"][0]["result"] for _, s in ids[:3]]
        assert "forecast" not in old[0] and "selection" not in old[1]["forecast"]
        assert old[2]["forecast"]["selection"]["policy"] == "old"
        url, _ = next_stack(c)
        result = c.post(url, json={"client_request_id": "mixed-version", "response": False}).json()
        assert result["forecast"]["selection"]["model"] == "pooled"
        assert result["forecast"]["history_size"] == 16
        assert insights(c)["scores"]["selection"]["logged"]["n"] == 14
    with connect(sample) as db:
        assert db.execute("SELECT COUNT(*) FROM forecast_choices").fetchone()[0] == 15
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_saved_probabilities_and_choices_take_precedence_over_reconstruction(sample):
    # Simulate a versioned archived decision different from today's replay.
    with connect(sample) as db:
        db.execute(
            "UPDATE response_forecasts SET p_v2=0.01,p_history=0.99,p_pooled=0.01,p_fixed=0.01"
        )
        db.execute("""UPDATE forecast_choices SET selected_model='v2',
            basis_json=json_set(basis_json,'$.probability',0.01,'$.v5_probability',0.01,'$.v6_probability',0.01,'$.weight',0,'$.limited',json('false'))""")
        size, _, next_decision = prepare_forecast(db, "local", "structures", "bkt_v1", "ds0", 0.34)
        assert size == 16 and next_decision["model"] == "history"
    with client_for(sample) as c:
        selection = insights(c)["scores"]["selection"]
        # The generic course allowance is an upper bound. Only a concrete
        # candidate also has an outcome-specific v5 comparison.
        course = selection["current"]
        assert course["safety"]["allowance"] == pytest.approx(0.005)
        item = next_decision["safety"]
        assert 0 < item["allowance"] <= course["safety"]["allowance"]
        assert item["retention"] >= course["safety"]["retention"] == 0.75
        assert item == {**course["safety"], "allowance": item["allowance"], "retention": 0.95}
        assert {**course, "safety": item} == {
            k: v
            for k, v in next_decision.items()
            if k
            not in (
                "probability",
                "v5_probability",
                "v6_probability",
                "weight",
                "limited",
                "attempts",
                "calibration",
                "corrected",
                "reversed",
            )
        }
        assert selection["logged"]["models"]["auto"] == selection["logged"]["models"]["v2"]
        assert selection["logged"]["models"]["auto"] != selection["replay"]["models"]["auto"]


def test_user_and_mastery_version_boundaries(sample):
    with connect(sample) as db:
        db.execute("INSERT INTO users(id,username) VALUES('peer','peer')")
        db.execute("UPDATE quiz_sessions SET user_id='peer' WHERE course_id='structures'")
        db.execute("UPDATE mastery_events SET user_id='peer'")
        db.execute("UPDATE mastery_states SET user_id='peer'")
        candidates = _eligible_quiz_rows(db, "structures", "adaptive", "approved", None, False)
        assert candidates and all(item["attempts"] == 0 for item in candidates)
        for user, course, version, n in (
            ("peer", "structures", "bkt_v1", 16),
            ("peer", "structures", "another", 0),
            ("peer", "demo", "bkt_v1", 0),
            ("local", "structures", "bkt_v1", 0),
        ):
            size, pred, decision = prepare_forecast(db, user, course, version, "ds0", 0.34)
            assert size == n
            assert decision["model"] == ("pooled" if n else "v2")
            if not n:
                assert pred["history"] == 0.5
    with client_for(sample) as c:
        assert insights(c)["scores"]["n"] == 0


def test_choice_insert_failure_rolls_back_entire_attempt(sample):
    with client_for(sample) as c:
        url, session = next_stack(c)
        before = insights(c)
        with connect(sample) as db:
            db.execute("""CREATE TRIGGER block BEFORE INSERT ON forecast_choices
                BEGIN SELECT RAISE(ABORT, 'archive unavailable'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="archive unavailable"):
            c.post(url, json={"response": False, "client_request_id": "block-selection"})
        assert c.get(session).json()["answered"] == 0
        assert insights(c) == before
        with connect(sample) as db:
            assert db.execute("SELECT COUNT(*) FROM response_forecasts").fetchone()[0] == 16


def test_fixed_winner_uses_actual_mastery_snapshot_for_review_and_submission(sample):
    with connect(sample) as db:
        db.execute("UPDATE response_forecasts SET p_v2=0.1,p_history=0.1,p_pooled=0.1,p_fixed=0.99")
        # A migrated snapshot may disagree with a fresh replay. Use the actual
        # saved mastery for the fixed forecast and the archived answers for v2.
        db.execute("""UPDATE answer_records SET is_correct=0 WHERE id IN
            (SELECT id FROM answer_records ORDER BY answered_at DESC LIMIT 2)""")
        db.execute("UPDATE mastery_states SET p_mastery=0.78 WHERE knowledge_point_id='ds0'")
        db.execute("UPDATE forecast_choices SET policy='pre-upgrade'")
    with client_for(sample) as c:
        next_step = insights(c)["path"][0]
        assert next_step["prediction_model"] == "fixed"
        assert 0 < next_step["prediction_weight"] < 0.5
        url, _ = next_stack(c)
        saved = c.post(url, json={"response": False, "client_request_id": "fixed-test"}).json()
        f = saved["forecast"]
        assert f["p_fixed"] == pytest.approx(0.78 * 0.9 + 0.22 * 0.2)
        assert f["selection"]["limited"] and f["selection"]["safety"]["n"] == 0
        assert f["selection"]["weight"] == next_step["prediction_weight"]
        assert round(f["selection"]["probability"], 4) == next_step["prediction"]
        # The fixed model proposes a move up. The correction is allowed to
        # change its direction. Charge the worse of the two possible answers.
        base, decision = f["p_v2"], f["selection"]
        assert f["p_fixed"] > base
        assert decision["corrected"] == pytest.approx(
            decision["raw_share"] * f["p_fixed"]
            + (1 - decision["raw_share"]) * decision["calibration"]
        )
        q = decision["probability"]
        assert decision["reversed"] == (q < base)
        assert q == pytest.approx(base + decision["weight"] * (decision["corrected"] - base))
        assert max((q - y) ** 2 - (base - y) ** 2 for y in (0, 1)) == pytest.approx(0.002)


def test_simultaneous_sessions_do_not_share_the_same_history_size(tmp_path):
    path = build(tmp_path / "demo")
    with client_for(path) as c:
        ids = []
        for k in ("kp0", "kp1"):
            quiz = c.post(
                "/api/courses/demo/quiz-sessions",
                json={"mode": "adaptive", "focus_id": k, "count": 1},
            ).json()
            ids.append(quiz["items"][0]["quiz_item_id"])

        def submit(item):
            answer = c.post(
                f"/api/quiz-items/{item}/answer",
                json={"response": True, "client_request_id": "parallel-" + item},
            )
            answer.raise_for_status()
            return answer.json()["forecast"]

        with ThreadPoolExecutor(max_workers=2) as executor:
            saved = list(executor.map(submit, ids))
        assert sorted(f["history_size"] for f in saved) == [0, 1]
        selection = insights(c, "demo")["scores"]["selection"]
        assert selection["logged"] == selection["replay"]
        assert selection["logged"]["n"] == 2


def test_first_live_blend_after_legacy_upgrade_has_an_empty_budget(sample):
    # Recreate a genuine v1-only archive, without any stored mixture fields.
    import json

    from knowtrace.selector import POLICY as LEGACY

    selector = Selector()
    with connect(sample) as db:
        history = db.execute("""SELECT a.id, a.is_correct, f.*, i.session_id
            FROM answer_records a JOIN response_forecasts f ON a.id=f.answer_record_id
            JOIN quiz_items i ON i.id=a.quiz_item_id ORDER BY a.answered_at,a.rowid""").fetchall()
        for r in history:
            decision = selector.decision()
            model = decision.pop("model")
            policy = decision.pop("policy")
            db.execute(
                """UPDATE forecast_choices SET selected_model=?,policy=?,basis_json=?
                WHERE answer_record_id=?""",
                (model, policy, json.dumps(decision), r["id"]),
            )
            selector.observe({m: r["p_" + m] for m in MODELS}, r["is_correct"])
    with client_for(sample) as client:
        before = insights(client)
        data = before["scores"]["selection"]
        assert data["current"]["safety"]["n"] == data["logged"]["n"] == 0
        assert data["replay"]["changed"] == 5
        old = client.get("/api/quiz-sessions/" + history[-1]["session_id"]).json()["items"][0][
            "result"
        ]["forecast"]
        assert old["selection"]["policy"] == LEGACY
        assert (
            old["selection"]["probability"] == old["p_pooled"] and "weight" not in old["selection"]
        )
        url, session = next_stack(client)
        payload = {"client_request_id": "first-upgrade", "response": True}
        row = client.post(url, json=payload).json()
        f = row["forecast"]
        s = f["selection"]
        assert not row["is_correct"] and s["policy"] == POLICY and s["limited"]
        assert 0 < s["weight"] < 0.5
        assert s["probability"] ** 2 - f["p_v2"] ** 2 == pytest.approx(0.002)
        assert round(s["probability"], 4) == before["path"][0]["prediction"]
        after = insights(client)["scores"]["selection"]
        assert after["logged"]["n"] == 1
        assert after["logged"]["changed_worse"] == 1
        assert after["logged"]["changed_delta"] == pytest.approx(0.002)
        assert after["current"]["safety"]["excess"] == pytest.approx(0.002)
        assert after["current"]["safety"]["post_n"] == 1
        assert after["logged"]["models"]["auto"]["brier"] == round(s["probability"] ** 2, 6)
    with client_for(sample) as client:
        assert client.post(url, json=payload).json() == row
        assert client.get(session).json()["items"][0]["result"]["forecast"] == f
        assert insights(client)["scores"]["selection"] == after


def test_same_model_name_does_not_imply_same_saved_weight(sample):
    with connect(sample) as db:
        db.execute("""UPDATE forecast_choices SET basis_json=json_set(
          basis_json,'$.weight',0,'$.v6_probability',(SELECT p_v2 FROM response_forecasts f WHERE f.answer_record_id=forecast_choices.answer_record_id),'$.v5_probability',(
            SELECT p_v2 FROM response_forecasts f
            WHERE f.answer_record_id=forecast_choices.answer_record_id),'$.probability',(
            SELECT p_v2 FROM response_forecasts f
            WHERE f.answer_record_id=forecast_choices.answer_record_id))
          WHERE selected_model='pooled'""")
    with client_for(sample) as client:
        s = insights(client)["scores"]["selection"]
        assert s["logged"]["counts"] == s["replay"]["counts"]
        assert s["logged"]["changed"] == 0 < s["replay"]["changed"]
        assert s["logged"]["models"]["auto"] == s["logged"]["models"]["v2"]
        assert s["current"]["safety"]["excess"] == pytest.approx(0, abs=1e-14)


def test_post_change_windows_share_the_guard_anchor_and_include_fallbacks():
    # The old policy begins one question before the guard. Its earlier
    # improvement must not enter the comparison of their later decisions.
    events = [
        {
            "primary_knowledge_point_id": 0,
            "is_correct": y,
            "p_v2": 0.25,
            "p_pooled": 0.9,
            "p_history": 0.25,
            "p_fixed": 0.25,
            "policy": None,
        }
        for y in [1] * 16 + [0] * 5
    ]
    for count in (0, 11, 12, 15, 16, 17, 21):
        report, _ = analyze(events[:count])
        stats = report["selection"]["replay"]
        assert report["selection"]["logged"]["post_old_delta"] is None
        assert report["selection"]["logged"]["recent_five_delta"] is None
        if count <= 11:
            assert stats["post_old_delta"] is stats["recent_five_delta"] is None
            continue
        assert stats["post_n"] == count - 11
        old_delta = (
            sum(
                (0.9 - e["is_correct"]) ** 2 - (0.25 - e["is_correct"]) ** 2
                for e in events[11:count]
            )
            / stats["post_n"]
        )
        assert stats["post_old_delta"] == pytest.approx(stats["post_delta"] - old_delta)
        if count < 16:
            assert stats["recent_five_delta"] is None
        else:
            before, _ = analyze(events[: count - 5])
            prior = before["selection"]["replay"]
            gain = stats["post_delta"] * stats["post_n"]
            previous = (prior["post_delta"] or 0) * prior["post_n"]
            assert stats["recent_five_delta"] == pytest.approx((gain - previous) / 5)
    assert stats["recent"][-1] == "v2"
    assert stats["changed"] < stats["post_n"]
    assert stats["recent_five_delta"] > 0


@pytest.mark.parametrize("previous_policy", ["guard", "v3", "v4", "v5", "v6"])
def test_protected_archive_is_readable_but_cannot_finance_new_policy(sample, previous_policy):
    import json

    from knowtrace import protection
    from knowtrace.fusion import POLICY as V5
    from knowtrace.fusion import FusionSwitch
    from knowtrace.guard import POLICY as PROTECTED
    from knowtrace.refine import POLICY as V4
    from knowtrace.refine import RefinedSwitch
    from knowtrace.switch import POLICY as V3
    from knowtrace.switch import Switch, SwitchAccount

    policy, gate, ledger = {
        "guard": (PROTECTED, Guard(), Account()),
        "v3": (V3, Switch(), SwitchAccount()),
        "v4": (V4, RefinedSwitch(), SwitchAccount()),
        "v5": (V5, FusionSwitch(), SwitchAccount()),
        "v6": (protection.POLICY, protection.ProtectedSwitch(), protection.ProtectedAccount()),
    }[previous_policy]
    learner = Learner()
    with connect(sample) as db:
        previous = db.execute("""SELECT a.id,a.is_correct,i.session_id,i.primary_knowledge_point_id AS kp,f.*
           FROM answer_records a JOIN quiz_items i ON i.id=a.quiz_item_id
           JOIN response_forecasts f ON a.id=f.answer_record_id
           ORDER BY a.answered_at,a.rowid""").fetchall()
        for row in previous:
            pred = learner.observe(row["kp"], row["is_correct"])
            pred.update({m: row["p_" + m] for m in MODELS})
            info = (
                gate.decision(ledger, row["kp"], pred)
                if previous_policy != "guard"
                else gate.decision(ledger, pred)
            )
            data = {k: v for k, v in info.items() if k not in ("model", "policy")}
            db.execute(
                """UPDATE forecast_choices SET policy=?,selected_model=?,basis_json=?
                    WHERE answer_record_id=?""",
                (policy, info["model"], json.dumps(data), row["id"]),
            )
            pair = {"reference": info["v5_probability"]} if previous_policy == "v6" else {}
            ledger.record(pred["v2"], info["probability"], row["is_correct"], **pair)
            if previous_policy != "guard":
                gate.observe(row["kp"], pred, row["is_correct"])
            else:
                gate.observe(pred, row["is_correct"])
        assert ledger.n == 16 and ledger.excess < 0
    with client_for(sample) as client:
        current = insights(client)["scores"]["selection"]
        assert current["replay"]["n"] == 16
        assert current["logged"]["n"] == 0
        assert current["current"]["safety"]["changed_n"] == 0
        assert current["current"]["safety"]["allowance"] == 0.002
        past = "/api/quiz-sessions/" + previous[-1]["session_id"]

        def saved():
            return client.get(past).json()["items"][0]["result"]["forecast"]["selection"]

        assert saved() == info and info["policy"] == policy
        url, _ = next_stack(client)
        posted = client.post(url, json={"client_request_id": "post-guard", "response": True}).json()
        d = posted["forecast"]["selection"]
        assert d["policy"] == POLICY and d["safety"]["n"] == 0
        stats = insights(client)["scores"]["selection"]
        assert stats["logged"]["changed"] == stats["logged"]["n"] == 1
        assert stats["logged"]["changed_delta"] == pytest.approx(0.002)
        assert stats["logged"]["changed_brier"]["v6"] == pytest.approx(d["v6_probability"] ** 2)
        assert stats["logged"]["changed_brier"]["v5"] == pytest.approx(d["v5_probability"] ** 2)
        assert stats["current"]["safety"]["reference_excess"] == pytest.approx(0.002)
        assert stats["current"]["safety"]["changed_n"] == 1
        assert stats["current"]["safety"]["changed_excess"] == pytest.approx(0.002)
        assert saved() == info
