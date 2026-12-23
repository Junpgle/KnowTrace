"""Checks for grouping and missing data. Run with python -m experiments.verify_independent."""

import unittest

import numpy as np
import pandas as pd

from .independent_data import collapse, merge_ties
from .risk_data import stream_table


def fixture():
    return {
        "uid": np.array([1, 1, 2]),
        "timestamps": [[12, 13, 15], [15, 15, 15], [90, 90, -1]],
        "questions": [[9, 8, 7], [7, 7, 9], [6, 8, -1]],
        "concepts": [[0, 1, 2], [3, 2, 1], [1, 2, -1]],
        "responses": [[0, 1, 1], [1, 1, 0], [1, 0, -1]],
        "is_repeat": [[0, 0, 0], [1, 0, 0], [0, 0, -1]],
        "selectmasks": [[1, 1, 1], [1, 1, 1], [1, 1, -1]],
    }


class Grouping(unittest.TestCase):
    def test_duplicates_removed_before_single_skill_filtering(self):
        # The multi-skill question crosses a chunk boundary and is repeated
        # independently at the same time. Neither copy can be used.
        n, rows = collapse(fixture())
        self.assertEqual(n, 7)
        self.assertEqual(
            list(stream_table(rows)), [(1, [[(0, 0)], [(1, 1)], [(1, 0)]]), (2, [[(1, 1), (2, 0)]])]
        )

    def test_inconsistent_chunks_fail_closed(self):
        for key, index, value in [
            ("timestamps", 1, 11),
            ("responses", 0, 0),
            ("questions", 0, 99),
            ("is_repeat", 0, -1),
            ("selectmasks", 2, -1),
        ]:
            bad = fixture()
            bad[key][1][index] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                collapse(bad)
        bad = fixture()
        bad["questions"][0].pop()
        with self.assertRaises(ValueError):
            collapse(bad)

    def test_connected_bundles_share_a_single_feedback_time(self):
        df = pd.DataFrame(
            {
                "user": [1, 1, 1, 1, 1, 1, 2, 2],
                "time": [1, 1, 2, 2, 3, 4, 1, 2],
                "stamp": [10, 11, 11, 12, 12, 14, 14, 16],
                "outcome": [0, 1, 0, 1, 0, 0, 1, 1],
            }
        )
        groups = merge_ties(df)
        self.assertEqual(groups.time.tolist(), [1, 1, 1, 1, 1, 2, 1, 2])
        df.outcome = 1 - df.outcome
        self.assertEqual(merge_ties(df).time.tolist(), groups.time.tolist())
        df.loc[5, "stamp"] = 11
        with self.assertRaises(ValueError):
            merge_ties(df)


if __name__ == "__main__":
    unittest.main()
