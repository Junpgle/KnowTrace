"""Reproduce the response calibrators with whole-person exclusions.

PYTHONPATH=backend python -m experiments.fusion_fit CACHE PRACTICE
checks the packaged models. --export creates new files in a fresh directory.
The held-out checks use disjoint people; group sizes only weight fitting rows.
"""

import argparse
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

import numpy as np
from knowtrace.fusion import MODELS as TARGETS
from knowtrace.fusion import model_path

from .equal_data import FRESH, REFERENCE
from .equal_fit import FOLDS, JUNYI_WEIGHT
from .equal_replay import read
from .refine_fit import TRAINING, Training, anchor, check_export, design, serialize

FIT_SOURCES = (*TRAINING, *FRESH)
CROSSFIT = (*REFERENCE, *FRESH)
ROUNDS = 340


class Samples(Training):
    def include(self, *, fold=None, omit=()):
        if fold is None:
            return super().include(omit=omit)
        if omit or not 0 <= fold < FOLDS:
            raise ValueError("Choose one exclusion scheme")
        return ~((self.people % FOLDS == fold) & np.isin(self.sources, CROSSFIT))


@dataclass
class Dataset:
    inputs: np.ndarray
    outcomes: np.ndarray
    up: np.ndarray
    offset: np.ndarray
    people: np.ndarray
    counts: np.ndarray
    scale: np.ndarray
    sources: np.ndarray

    @classmethod
    def load(cls, cache, practice):
        groups = []
        for name in FIT_SOURCES:
            part = read(cache, name)
            rows = part["items"]
            user = rows[:, 0].astype(int)
            up, offset = anchor(rows)
            scale = 0.50 if name in FRESH else (JUNYI_WEIGHT if name == "junyi_train" else 1.0)
            groups.append(
                (
                    design(part, practice, name),
                    rows[:, 8].copy(),
                    up,
                    offset,
                    part["user"][user],
                    part["pairs"][user, 5],
                    np.full(len(rows), scale),
                    np.full(len(rows), name),
                )
            )
        return cls(*(np.concatenate(values) for values in zip(*groups, strict=True)))

    def fit(self, *, fold=None, omit=()):
        models = {}
        for target in TARGETS:
            if target == "oriented":
                y = np.where(self.up, self.outcomes, 1 - self.outcomes)
                offset = self.offset
            else:
                y = self.outcomes
                offset = np.where(self.up, self.offset, -self.offset)
            samples = Samples(
                self.inputs, y, offset, self.people, self.counts, self.scale, self.sources
            )
            models[target] = samples.fit(fold=fold, omit=omit, rounds=ROUNDS)
        return models


def estimate(models, rows, matrix):
    up, offset = anchor(rows)

    def response(key):
        z = models[key].predict(matrix, raw_score=True, num_threads=3)
        if key == "oriented":
            z += offset
        else:
            z += np.where(up, offset, -offset)
        q = 1 / (1 + np.exp(-np.clip(z, -25, 25)))
        return np.where(up, q, 1 - q) if key == "oriented" else q

    return sum(response(name) for name in TARGETS) / len(TARGETS)


def verify_fit(dataset, models, export=None):
    if export is not None:
        export.mkdir(exist_ok=False, parents=True)
    print("training rows", len(dataset.people), flush=True)
    for name, booster in models.items():
        payload = serialize(booster)
        path = model_path(name)
        if export is None and payload != path.read_bytes():
            raise ValueError(f"Installed {name} model does not match training")
        worst = max(
            check_export(booster, payload, dataset.inputs[i : i + 8192])
            for i in range(0, len(dataset.inputs), 8192)
        )
        if export is not None:
            with (export / path.name).open("xb") as out:
                out.write(payload)
        print(name, sha256(payload).hexdigest(), "max margin error", worst, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument("practice", type=Path)
    parser.add_argument("--export", type=Path)
    args = parser.parse_args()
    dataset = Dataset.load(args.cache, args.practice)
    verify_fit(dataset, dataset.fit(), args.export)
