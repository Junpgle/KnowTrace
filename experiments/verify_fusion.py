"""Small independent invariants for the numeric experiment runner.

Run with PYTHONPATH=backend python -m experiments.verify_fusion.
No downloads, private history or installed database are used.
"""

import unittest
from contextlib import redirect_stdout
from io import StringIO

import numpy as np
import pandas as pd
from knowtrace import fusion

from .equal_replay import cluster
from .equal_score import Trajectories
from .external_eval import simulate_policy, summary
from .fusion_eval import check_conditions
from .risk_data import stream_table
from .year_data import LABEL, STEP, TIME, USER, math_frames


class Cohorts(unittest.TestCase):
    def test_timestamps_prior_ids_and_single_skill_steps(self):
        table = pd.DataFrame(
            {
                "Row": np.arange(1, 8),
                USER: ["prior", "a", "a", "a", "b", "a", "b"],
                TIME: ["2008-01-03 12:00:00.0"] * 5 + ["2008-01-03 12:00:01.0"] * 2,
                STEP: ["x", "x", "y", "x~~y", "y", "x", None],
                LABEL: [0, 1, 0, 1, 1, 0, 0],
            }
        )
        with redirect_stdout(StringIO()):
            students, counts, keys, frame = math_frames([table[:2], table[2:]], {"prior"}, 3)
        self.assertEqual(students, {"a", "b", "prior"})
        self.assertEqual(keys, ("a", "b"))
        self.assertEqual(counts.sum(), 7)
        self.assertEqual(len(frame), 4)
        a = frame[frame.user == 0]
        self.assertTrue((a.bucket == cluster("ct", "a") % 3).all())
        self.assertEqual(list(stream_table(a)), [(0, [[(0, 1), (1, 0)], [(0, 0)]])])
        with self.assertRaises(ValueError):
            math_frames([table[1:]], set(), 3)
        table.loc[2, LABEL] = 2
        with self.assertRaises(ValueError):
            math_frames([table], set(), 3)

    def test_all_predictions_before_simultaneous_feedback(self):
        # Changing the first two labels can influence the third prediction only.
        rows = np.array(
            [
                [0, 11, 3, 0, 0, 0.61, 0.70, 0.612, 1, 1, 0.66, 2],
                [0, 11, 3, 2, 0, 0.61, 0.70, 0.612, 1, 1, 0.66, 2],
                [0, 14, 1, 0, 2, 0.61, 0.70, 0.612, 1, 1, 0.66, 2],
            ]
        )

        def predict(items):
            return simulate_policy(items, np.full(3, 0.75), np.full(3, 0.7), fusion.serve)[0]

        first = predict(rows)
        rows[:2, 8] = 0
        second = predict(rows)
        self.assertEqual(first[0], first[1])
        self.assertEqual(first[:2].tolist(), second[:2].tolist())
        self.assertNotEqual(first[2], second[2])
        rows[2, 4] = 1
        with self.assertRaises(ArithmeticError):
            predict(rows)
        rows[2, 4] = 2
        rows[1, 10] = 0.2
        with self.assertRaises(ValueError):
            predict(rows)

    def test_equal_pair_and_equal_student_are_separate(self):
        # A has two subjects, one with 3 changes, the other with 1. B has
        # only 1 change. C must stay in the all-answer comparison only.
        ids = np.array([12, 12, 44, 53])
        items = np.zeros((5, 12))
        items[:, 0] = [0, 0, 0, 1, 2]
        items[:, 4] = [0, 1, 2, 0, 0]
        items[:, 5] = 0.5
        active_counts = [3, 1, 1, 0]
        pairs = np.array([[20, 11, 5, 2.25, 5 - 0.001 * k, k] for k in active_counts])
        losses = np.array([-0.001, -0.001, -0.001, 0.004, -0.003])
        q = np.sqrt(0.25 + losses)
        arm = {m: np.sqrt(0.25 - np.full(5, 0.001)) for m in ("guard", "v3", "v4", "v41")}
        arm.update(v2=items[:, 5], switch=q)
        rows = Trajectories(ids, pairs, items, arm, np.zeros(5, bool), np.zeros(5, bool), 80)
        result = summary(rows, 32)
        group = result["same_items"]
        self.assertEqual((group["people"], group["courses"], group["n"]), (2, 3, 5))
        self.assertEqual(result["all"]["people"], 3)
        self.assertEqual(result["post"]["n"], 27)
        m = group["models"]["switch"]
        self.assertAlmostEqual(m["brier"], 0.25 + losses.mean())
        self.assertAlmostEqual(m["macro_brier"], 0.25 + (-0.001 + 0.004 - 0.003) / 3)
        self.assertAlmostEqual(m["person_brier"], 0.25 + ((-0.001 + 0.004) / 2 - 0.003) / 2)
        self.assertEqual(m["people_better"], 1)
        self.assertEqual(m["people_any_better"], 2)
        self.assertEqual(group["learners_vs_v4"]["lost"], 1)
        self.assertEqual(group["learners_vs_v41"]["retained"], 1)
        self.assertFalse(check_conditions(group)["v41"]["maintained_people"])
        self.assertFalse(check_conditions(group)["v2"]["lower_macro"])
        # An unchanged v5 forecast must not silently pass as a switch.
        q[0] = 0.5
        with self.assertRaises(ArithmeticError):
            summary(rows, 0)

    def test_improved_brier_alone_does_not_pass(self):
        baseline = {"brier": 0.24, "macro_brier": 0.25, "people_better": 5, "people_over_002": 2}
        current = dict(baseline, brier=0.23, macro_brier=0.24)

        def passes():
            group = {"models": {"v2": baseline, "v4": baseline, "v41": baseline, "switch": current}}
            return all(all(checks.values()) for checks in check_conditions(group).values())

        self.assertTrue(passes())
        for key, value in [
            ("brier", 0.24),
            ("macro_brier", 0.25),
            ("people_better", 4),
            ("people_over_002", 3),
        ]:
            old = current[key]
            current[key] = value
            self.assertFalse(passes())
            current[key] = old


if __name__ == "__main__":
    unittest.main()
