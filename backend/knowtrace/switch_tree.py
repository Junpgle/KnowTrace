"""Portable additive tree calibration. LightGBM is only needed for offline fitting."""

import json
from dataclasses import dataclass
from functools import lru_cache
from math import exp, isfinite, log
from pathlib import Path

MODEL_FILE = Path(__file__).with_name("switch_tree.json")
BASE_KEYS = (
    "up",
    "early",
    "total",
    "changes",
    "batch",
    "p",
    "move",
    "history",
    "fixed",
    "pool",
    "strength",
    "streak",
    "gain",
    "recent",
    "ispool",
    "mbias",
    "mrecent",
    "madv",
    "mgap",
    "stable",
    "cold",
    "shrink",
    "independent",
    "skill",
    "offset",
    "cal",
    "space",
    "skill_n",
    "skills",
    "unique",
    "err1",
    "err3",
    "err5",
    "err20",
    "ctxauto",
    "ctxaccuracy",
    "ctxsame",
    "ctxmass",
    "ctxlast",
    "ctxstreak",
    "ctxsingle",
    "ctxconsist",
    "ctxsuccess",
    "ctxordered",
    "ctxlocal",
    "ctxrepeat",
    "ctxchain",
    "ctxrun",
    "ctxreturns",
    "ctxerrors",
    "ctxex",
    "ctxsame_errors",
)


@dataclass(frozen=True)
class Forest:
    keys: tuple
    trees: tuple

    @classmethod
    def load(cls, raw):
        data = json.loads(raw)
        keys = tuple(data["keys"])
        if (
            data["format"] != 1
            or keys[: len(BASE_KEYS)] != BASE_KEYS
            or len(set(keys)) != len(keys)
            or not data["trees"]
        ):
            raise ValueError("Invalid switch tree schema")

        def parse(node):
            if isinstance(node, list):
                column, cut, left, right = node
                if type(column) is int and 0 <= column < len(keys) and isfinite(cut):
                    return (column, cut, parse(left), parse(right))
            elif type(node) in (int, float) and isfinite(node):
                return float(node)
            raise ValueError("Invalid switch tree node")

        return cls(keys, tuple(parse(tree) for tree in data["trees"]))

    def margin(self, values):
        """Sum leaf contributions in boosting order, using numeric <= splits."""
        total = 0.0
        for node in self.trees:
            while isinstance(node, tuple):
                col, threshold, left, right = node
                node = left if values[col] <= threshold else right
            total += node
        return total

    def probability(self, offer, practice):
        inputs = {**offer.inputs, **practice}
        residual = self.margin([inputs[key] for key in self.keys])
        # The binary target is the answer favoured by the original proposal.
        p = min(1.0 - 1e-12, max(1e-12, offer.oriented))
        score = log(p / (1 - p)) + residual
        q = 1.0 / (1.0 + exp(-min(25.0, max(-25.0, score))))
        return q if offer.up else 1 - q


@lru_cache(maxsize=1)
def forest():
    return Forest.load(MODEL_FILE.read_bytes())
