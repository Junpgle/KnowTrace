"""Audit the distinction between retrospective model selection and saved forecasts."""

import copy
import math

import pytest
from knowtrace.adaptive import choose
from knowtrace.predictor import Learner, metrics


def test_predict_does_not_mutate_or_read_the_next_answer():
    model = Learner()
    first = model.predict("a")
    assert first["fixed"] == pytest.approx(0.34)
    assert first["history"] == 0.5
    assert not model.history and not model.states
    assert model.observe("a", 1) == first
    second = model.predict("b")
    assert second["fixed"] == first["fixed"]
    assert second["independent"] == pytest.approx(first["independent"])
    assert second["pooled"] > first["pooled"]
    other = copy.deepcopy(model)
    assert model.observe("b", 0) == other.observe("b", 1) == second
    assert model.predict("b")["v2"] < other.predict("b")["v2"]
    with pytest.raises(ValueError):
        model.observe("x", 2)


@pytest.mark.parametrize("pattern", [(0,), (1,), (1, 0), (1, 1, 0, 1, 0, 0)])
def test_numerical_stability(pattern):
    model = Learner()
    for i in range(2500):
        preds = model.observe(i % 3, pattern[i % len(pattern)])
        assert all(0 < p < 1 and math.isfinite(p) for p in preds.values())
    assert sum(model.weights) == pytest.approx(1)
    assert all(0 <= p <= 1 for row in model.states.values() for p in row)


def test_metrics_ties_empty_and_single_class():
    assert metrics([])["brier"] is None
    assert metrics([(0.8, 1)])["auc"] is None
    tied = metrics([(0.5, 1), (0.5, 0)])
    assert tied == pytest.approx({"brier": 0.25, "logloss": math.log(2), "auc": 0.5, "ece": 0})
    assert metrics([(0.9, 1), (0.2, 0)])["auc"] == 1
    assert metrics([(0.2, 1), (0.9, 0)])["auc"] == 0


def test_breadth_only_breaks_ties():
    rows = [
        {"knowledge_point_id": k, "difficulty": d, "attempts": 0}
        for k, d in (("a", 2), ("b", 2), ("c", 3))
    ]
    prior = {"primary_knowledge_point_id": "a", "difficulty": 1, "is_correct": True}
    assert choose(rows, prior, visits={"a": 1})[0] == rows[0]
    assert choose(rows, prior, visits={"a": 2})[0] == rows[1]
    assert choose(rows[::2], prior, visits={"a": 2})[0] == rows[0]
