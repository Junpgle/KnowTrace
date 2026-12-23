"""Predict from the previous diagnoses, archive atomically and audit choices."""

import json
from collections import Counter
from itertools import pairwise

from . import margin, protection
from .guard import Account
from .margin import POLICY, MarginAccount
from .predictor import VERSION, Learner, forecast, metrics
from .protection import ProtectedSwitch
from .refine import RefinedSwitch
from .selector import MODELS
from .switch import EARLY_CHANGES, TOL, Switch, SwitchAccount


def _prior_predictions(row, learner):
    """Reconstruct missing forecasts only. Preserve the v1 parameters of each event."""
    pred = learner.observe(row["primary_knowledge_point_id"], row["is_correct"])
    if row["p_v2"] is not None:
        pred.update({key: row["p_" + key] for key in MODELS})
        return pred
    params = json.loads(row["parameters_json"])
    pred["fixed"] = forecast(row["p_before"], params["p_guess"], params["p_slip"])
    return pred


def _charge_saved(row, account):
    # Previous policies inform the predictor, never this policy's risk budget.
    if row["p_v2"] is None or row["policy"] != POLICY or row["selected_model"] is None:
        return None
    saved = json.loads(row["basis_json"])
    account.record(
        row["p_v2"],
        saved["probability"],
        row["is_correct"],
        reference=saved["v5_probability"],
        v6=saved["v6_probability"],
    )
    return saved


class MarginSwitch(ProtectedSwitch):
    """Issue v5 and v6 from their own cumulative losses before applying v7."""

    def decision(self, account, skill=None, pred=None):
        detail = super().decision(account.prior(), skill, pred)
        detail["policy"] = POLICY
        safety = detail["safety"]
        safety.update(
            v6_excess=account.v6_excess,
            v6_retention=account.floor(),
            margin_at_risk=False,
        )
        if pred is not None:
            detail["v6_probability"] = detail["probability"]
        if account.changed_n < EARLY_CHANGES:
            return detail
        safety.update(account.safety())
        safety.update(
            excess=account.excess / account.n,
            post_excess=account.excess / account.post_n,
            retention=protection.KEEP,
            allowance=account.allowance(protect=False),
        )
        if pred is None:
            if detail["model"] != "v2":
                detail["target_weight"] = min(1.0, margin.SCALE * detail["target_weight"])
            return detail
        if not detail["weight"]:
            return detail
        base = pred["v2"]
        result = margin.project(
            account, base, detail["v6_probability"], detail["corrected"], detail["calibration"]
        )
        distance = abs(detail["corrected"] - base)
        target = min(1.0, max(detail["target_weight"], result.wanted / distance))
        detail.update(
            probability=result.probability,
            weight=min(target, abs(result.probability - base) / distance),
            target_weight=target,
            limited=abs(result.probability - base) + 1e-15 < target * distance,
        )
        safety.update(
            margin_at_risk=result.at_risk,
            allowance=result.allowance,
            v6_retention=result.rate,
        )
        return detail


class CourseForecast:
    """Live state built from the course history, with credit for this policy only."""

    def __init__(self):
        self.learner = Learner()
        self.switch = MarginSwitch()
        self.account = MarginAccount()

    def preview(self, skill, fixed):
        pred = self.learner.predict(skill)
        pred["fixed"] = fixed
        return self.learner.count, pred, self.switch.decision(self.account, skill, pred)


def prepare_forecast(db, user, course, model, skill, fixed):
    # Called inside the write transaction, before grading or inserting the new answer.
    prior = db.execute(
        """SELECT e.knowledge_point_id AS primary_knowledge_point_id,
        a.is_correct,e.p_before,e.parameters_json,f.p_fixed,f.p_history,f.p_pooled,f.p_v2,
        c.selected_model,c.policy,c.basis_json
        FROM mastery_events e JOIN answer_records a ON e.answer_record_id=a.id
        JOIN quiz_items i ON i.id=a.quiz_item_id AND i.primary_knowledge_point_id=e.knowledge_point_id
        JOIN quiz_sessions s ON s.id=i.session_id
        LEFT JOIN response_forecasts f ON f.answer_record_id=a.id AND f.version=?
        LEFT JOIN forecast_choices c ON c.answer_record_id=f.answer_record_id AND c.version=f.version
        WHERE s.course_id=? AND s.user_id=? AND e.user_id=? AND e.model_key=?
        ORDER BY a.answered_at,a.rowid""",
        (VERSION, course, user, user, model),
    )
    live = CourseForecast()
    for row in prior:
        pred = _prior_predictions(row, live.learner)
        live.switch.observe(row["primary_knowledge_point_id"], pred, row["is_correct"])
        _charge_saved(row, live.account)
    return live.preview(skill, fixed)


def log_forecast(db, record_id, prepared):
    size, pred, decision = prepared
    db.execute(
        """INSERT INTO response_forecasts
        (answer_record_id,version,history_size,p_fixed,p_history,p_pooled,p_v2)
        VALUES(?,?,?,?,?,?,?)""",
        (record_id, VERSION, size, pred["fixed"], pred["history"], pred["pooled"], pred["v2"]),
    )
    basis = {k: v for k, v in decision.items() if k not in ("model", "policy")}
    db.execute(
        """INSERT INTO forecast_choices
        (answer_record_id,version,policy,selected_model,basis_json) VALUES(?,?,?,?,?)""",
        (record_id, VERSION, decision["policy"], decision["model"], json.dumps(basis)),
    )


def archived_forecast(row):
    """Same payload on initial submission, retry and reopening a session."""
    result = {key: row[key] for key in ("history_size", "p_fixed", "p_history", "p_pooled", "p_v2")}
    selected = row["selected_model"]
    if selected is not None:
        result["selection"] = {
            # Before blending, the selected model alone determined the forecast.
            "probability": result["p_" + selected],
            **json.loads(row["basis_json"]),
            "model": selected,
            "policy": row["policy"],
        }
    return result


def summarize_forecasts(rows, models=MODELS):
    values = {}
    for key in models:
        result = metrics([(pred[key], y) for pred, y in rows])
        values[key] = {m: round(x, 6) if x is not None else None for m, x in result.items()}
    return {"n": len(rows), "correct": sum(y for _, y in rows), "models": values}


def _comparison(rows, choices, limited, account):
    # All eleven predictions use identical observations, including after an upgrade.
    stats = summarize_forecasts(rows, (*MODELS, "old", "guard", "v3", "v4", "v5", "v6", "auto"))
    stats["counts"] = dict(Counter(choices))
    stats["switches"] = sum(a != b for a, b in pairwise(choices))
    stats["recent"] = choices[-12:]
    stats["limited"] = limited
    stats["post_n"] = account.post_n
    stats["post_delta"] = account.excess / account.post_n if account.post_n else None
    # Compare both policies on the very same post-change questions. An old
    # decision may have changed earlier. Exclude that earlier period here.
    start = len(rows) - account.post_n
    stats["post_old_delta"] = (
        sum((p["auto"] - y) ** 2 - (p["old"] - y) ** 2 for p, y in rows[start:]) / account.post_n
        if account.post_n
        else None
    )
    stats["recent_five_delta"] = (
        sum((p["auto"] - y) ** 2 - (p["v2"] - y) ** 2 for p, y in rows[-5:]) / 5
        if account.post_n >= 5
        else None
    )
    changed = [(p, y) for p, y in rows if abs(p["auto"] - p["v2"]) > TOL]
    stats["changed"] = len(changed)
    stats["changed_worse"] = sum(
        (p["auto"] - y) ** 2 - (p["v2"] - y) ** 2 > TOL for p, y in changed
    )
    stats["changed_delta"] = account.excess / len(changed) if changed else None
    stats["changed_brier"] = {
        name: sum((p[name] - y) ** 2 for p, y in changed) / len(changed) if changed else None
        for name in ("v2", "old", "guard", "v3", "v4", "v5", "v6", "auto")
    }
    stats["changed_reversed"] = sum(
        (p["auto"] - p["v2"]) * (p["old"] - p["v2"]) < 0 for p, y in changed
    )
    return stats


def analyze(events):
    live = CourseForecast()
    learner, switch, actual = live.learner, live.switch, live.account
    simulated, previous, v3 = MarginAccount(), Account(), SwitchAccount()
    v4 = SwitchAccount()
    replayed, logged, served = [], [], []
    replay_choices, saved_choices = [], []
    replay_limited = saved_limited = 0
    for r in events:
        # The learner returns pre-response inputs. Update the switch history
        # and the separate ledgers only after producing all counterfactuals.
        skill = r["primary_knowledge_point_id"]
        pred = _prior_predictions(r, learner)
        decision = switch.decision(simulated, skill, pred)
        probability = decision["probability"]
        guarded = switch.gate.predict(pred, previous)[0]
        # These policies share pre-response inputs. Loss and change counts are separate.
        prior = Switch.decision(switch, v3, skill, pred)["probability"]
        practice = RefinedSwitch.decision(switch, v4, skill, pred)["probability"]
        pair = {
            **pred,
            "old": pred[switch.gate.proposal],
            "guard": guarded,
            "v3": prior,
            "v4": practice,
            "v5": decision["v5_probability"],
            "v6": decision["v6_probability"],
        }
        y = r["is_correct"]
        replayed.append(({**pair, "auto": probability}, y))
        replay_choices.append(decision["model"])
        replay_limited += decision["limited"]
        previous.record(pred["v2"], guarded, y)
        v3.record(pred["v2"], prior, y)
        v4.record(pred["v2"], practice, y)
        simulated.record(
            pred["v2"],
            probability,
            y,
            reference=decision["v5_probability"],
            v6=decision["v6_probability"],
        )
        if r["p_v2"] is not None:
            logged.append((pred, y))
            saved = _charge_saved(r, actual)
            if saved is not None:
                # The paired reference starts with this policy. Replaying from
                # launch day can give different v5 and v6 budgets after an upgrade.
                served.append(
                    (
                        {
                            **pair,
                            "v5": saved["v5_probability"],
                            "v6": saved["v6_probability"],
                            "auto": saved["probability"],
                        },
                        y,
                    )
                )
                saved_choices.append(r["selected_model"])
                saved_limited += saved["limited"]
        switch.observe(skill, pred, y)

    replay = _comparison(replayed, replay_choices, replay_limited, simulated)
    # Matching candidate names alone cannot establish equality of mixed probabilities.
    same = (
        served == replayed and saved_choices == replay_choices and saved_limited == replay_limited
    )
    archived = replay if same else _comparison(served, saved_choices, saved_limited, actual)

    def candidates(stats):
        return {
            "n": stats["n"],
            "correct": stats["correct"],
            "models": {m: stats["models"][m] for m in MODELS},
        }

    report = {
        "version": VERSION,
        "cold": len(learner.history),
        **candidates(replay),
        "logged": candidates(archived)
        if len(logged) == len(served)
        else summarize_forecasts(logged),
        "selection": {"current": switch.decision(actual), "replay": replay, "logged": archived},
    }
    # Keep the original response fields for older clients.
    for legacy, key in (("bkt", "fixed"), ("baseline", "history")):
        report[legacy] = (
            round(sum((p[key] - y) ** 2 for p, y in replayed) / len(replayed), 5)
            if replayed
            else None
        )
    return report, live
