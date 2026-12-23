"""Independent aggregate and split checks; run after experiments.run."""

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from .compare import fit, predict
from .data import public
from .policies import simulate


def verify(data, results):
    report = json.loads((results / "results.json").read_text())
    for d in ("as", "ct"):
        sets = public(data, d)
        for a, b in (("train", "test"), ("train", "valid"), ("valid", "test")):
            assert sets[a].keys().isdisjoint(sets[b])
        fitted = fit(sets["train"])
        rows = predict(sets["test"], fitted)
        expected = report["datasets"][d]["metrics"]
        y = np.array([r[3] for r in rows])
        cold = np.array([r[1] for r in rows])
        for name, mask in [("all", np.ones(len(y), dtype=bool)), ("cold", cold), ("repeat", ~cold)]:
            summary = expected[name]
            z = y[mask]
            assert (len(z), int(sum(z))) == (summary["n"], summary["correct"])
            for model, metrics in summary["models"].items():
                p = np.array([r[4][model] for r in rows])[mask]
                assert np.isfinite(p).all() and min(p) > 0 and max(p) < 1
                # Arithmetic average ranks provide an independent check of tie handling.
                ranks = pd.Series(p).rank(method="average").to_numpy()
                positive = z.sum()
                auc = (ranks[z == 1].sum() - positive * (positive + 1) / 2) / (
                    positive * (len(z) - positive)
                )
                assert abs(metrics["auc"] - auc) < 1e-10
                assert abs(metrics["brier"] - np.mean((p - z) ** 2)) < 1e-10
                assert (
                    abs(metrics["logloss"] + np.mean(z * np.log(p) + (1 - z) * np.log1p(-p)))
                    < 1e-10
                )
                bins = np.floor(p * 10).astype(int)
                assert (
                    abs(metrics["ece"] - np.abs(np.bincount(bins, weights=p - z)).sum() / len(p))
                    < 1e-10
                )
        print(d, "user split and 13 x 3 x 4 metric checks passed")
    sim = simulate()
    for domain in ("selection", "review"):
        for model, metrics in sim[domain].items():
            for key, result in metrics.items():
                assert np.allclose(
                    result, report["simulation"][domain][model][key], atol=1e-10, rtol=0
                )
    assert sim["review"]["path"]["violations"][0] == 0
    print("Simulation replay passed")


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]))
