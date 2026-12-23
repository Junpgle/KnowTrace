"""PYTHONPATH=backend python -m experiments.run --data PATH --out PATH [--db PATH]"""

import argparse
import csv
import json
from pathlib import Path

from knowtrace.predictor import COEFFICIENTS, HISTORY_PRIOR, PRECISION, SHARE, VERSION

from .compare import fit, predict, select
from .data import personal, public
from .evaluate import bootstrap, calibration, summarize
from .policies import simulate


def evaluate(folder, db, out):
    out.mkdir(exist_ok=True, parents=True)
    datasets = {name: public(folder, name) for name in ("as", "ct")}
    selection, coeff = select(datasets)
    if selection["chosen"] != [SHARE, PRECISION, HISTORY_PRIOR]:
        raise ValueError("Validation selection does not match deployment")
    if max(abs(a - b) for a, b in zip(coeff, COEFFICIENTS, strict=True)) > 1e-7:
        raise ValueError("Train data or code changed. Revalidate before replacing weights.")
    results = {
        "version": VERSION,
        "selection": selection,
        "simulation": simulate(),
        "coefficients": coeff,
        "datasets": {},
    }
    for name, ds in datasets.items():
        trained = fit(ds["train"])
        rows = predict(ds["test"], trained)
        results["datasets"][name] = {
            "split": {k: [len(d), sum(map(len, d.values()))] for k, d in ds.items()},
            "global_params": trained[0],
            "skill_params": trained[1],
            "metrics": summarize(rows),
            "ci": bootstrap(rows),
            "calibration": calibration(rows),
        }
    if db:
        for i, stream in enumerate(personal(db).values(), 1):
            rows = predict({0: stream})
            results["datasets"][f"local_{i}"] = {
                "metrics": summarize(rows),
                "calibration": calibration(rows),
                "ci": {},
            }
    (out / "results.json").write_text(json.dumps(results, indent=2, allow_nan=False) + "\n")
    with (out / "metrics.csv").open("w", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(
            [
                "dataset",
                "segment",
                "users",
                "n",
                "correct",
                "model",
                "brier",
                "logloss",
                "auc",
                "ece",
                "macro_brier",
            ]
        )
        for name, result in results["datasets"].items():
            for segment, record in result["metrics"].items():
                for model, metrics in record["models"].items():
                    writer.writerow(
                        [
                            name,
                            segment,
                            record["users"],
                            record["n"],
                            record["correct"],
                            model,
                            *metrics.values(),
                        ]
                    )
                    if segment == "all":
                        print(
                            name,
                            model,
                            *[None if x is None else round(x, 5) for x in metrics.values()],
                        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--db", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    evaluate(args.data, args.db, args.out)
