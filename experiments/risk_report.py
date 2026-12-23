"""Render the frozen public appendix offline, without a database or personal data."""

import argparse
import csv
import json
from dataclasses import asdict
from pathlib import Path

from knowtrace.guard import DEFAULT_RULE, POLICY, Account, Guard
from knowtrace.predictor import Learner

from .risk_data import EXTERNAL, HOLDOUT


def trace():
    # Identical skill sequence to the disposable Structures course, then one
    # incorrect response. Only past labels are available to each forecast.
    model, ledger, policy = Learner(), Account(), Guard()
    result = []
    for step in range(18):
        skill = step if step < 12 else 0
        pred = model.predict(skill)
        d = policy.decision(ledger, pred)
        result.append(
            {
                "model": d["model"],
                "reason": d["reason"],
                "proposal": d["proposal"],
                "p": d["probability"],
                "v2": pred["v2"],
                "pooled": pred["pooled"],
                "weight": d["weight"],
                "limited": d["limited"],
                "recent": d["recent_gain"],
                "bias": d["bias"],
                "prior_excess": d["safety"]["excess"],
            }
        )
        if step == 17:
            break
        y = int(step != 16)
        ledger.record(pred["v2"], d["probability"], y)
        policy.observe(pred, y)
        model.observe(skill, y)
    return result


def diagnostics(folder, datasets):
    """Allow only aggregate, finite numeric fields in the report extension."""

    def read_table(name, keys, fields):
        output = {}
        with (folder / name).open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                target = output
                for key in keys[:-1]:
                    target = target.setdefault(row[key], {})
                item = row[keys[-1]]
                if item in target:
                    raise ValueError(f"Duplicate record in {name}")
                target[item] = {field: float(row[field]) for field in fields}
        return output

    pairs = read_table(
        "risk_matched.csv",
        ["dataset", "scope", "method"],
        [
            "people",
            "courses",
            "n",
            "changes",
            "brier",
            "macro_brier",
            "better",
            "worse",
            "over_005",
        ],
    )
    intervals = read_table(
        "risk_matched_intervals.csv", ["dataset", "scope", "measure"], ["difference", "low", "high"]
    )
    trials = read_table(
        "risk_challengers.csv",
        ["split", "method"],
        [
            "courses",
            "n",
            "as_gain",
            "ct_gain",
            "micro_gain",
            "macro_gain",
            "mean_positive_excess",
            "better",
            "worse",
            "better_0001",
            "worse_0001",
        ],
    )
    if (
        set(pairs) != set(datasets)
        or set(intervals) != {k for k, v in pairs.items() if v["shared"]["v2"]["people"] > 1}
        or set(trials) != {"train", "valid"}
    ):
        raise ValueError("Unexpected diagnostic sample")
    for name, source in datasets.items():
        sample = pairs[name]
        if set(sample) != {"all", "shared", "same_items", "skipped"}:
            raise ValueError("Incomplete matched comparison")
        if (
            sample["all"]["guard"]["n"] != source["n"]
            or sample["same_items"]["guard"]["n"] != source["models"]["guard"]["changes"]
            or sample["shared"]["guard"]["courses"] != source["models"]["guard"]["active"]
            or sample["all"]["guard"]["worse"] != source["models"]["guard"]["worse"]
        ):
            raise ValueError("Mismatched selection statistics")
    main = pairs["all_new"]
    if (
        main["shared"]["old"]["worse"] != 3674
        or main["same_items"]["old"]["worse"] != 3374
        or trials["valid"]["guard"]["worse"] != 86
        or trials["valid"]["context_adjusted"]["better"] != 84
    ):
        raise ValueError("Update interpretations for a new diagnostic sample")
    return {"pairs": pairs, "intervals": intervals, "trials": trials}


def render(folder):
    data = json.loads((folder / "risk.json").read_text(encoding="utf-8"))
    scopes = {
        "as",
        "ct",
        *EXTERNAL,
        *HOLDOUT,
        "slp",
        "external",
        "holdout",
        "new",
        "ednet",
        "all_new",
        "eedi_day",
    }
    if (
        set(data["datasets"]) != scopes
        or data["policy"] != POLICY
        or data["rule"] != asdict(DEFAULT_RULE)
    ):
        raise ValueError("Generate a public run with the deployed policy first")
    # This edition includes written interpretations of this specific public run.
    # Stop if the snapshots, rule or results change; do not publish stale prose.
    total = data["datasets"]["all_new"]
    if [
        total["n"],
        total["courses"],
        total["models"]["old"]["worse"],
        total["models"]["guard"]["worse"],
        total["models"]["guard"]["better"],
    ] != [3634615, 42141, 6629, 3413, 2145]:
        raise ValueError("Update the written appendix for a new sample before rendering")
    data["audit"] = diagnostics(folder, data["datasets"])
    data["demo"] = trace()
    with (folder / "risk_limits.csv").open(encoding="utf-8") as f:
        data["limits"] = list(csv.DictReader(f))
    template = Path(__file__).with_name("risk_template.html").read_text(encoding="utf-8")
    payload = json.dumps(data, allow_nan=False, separators=(",", ":")).replace("<", r"\u003c")
    (folder / "risk.html").write_text(template.replace("/*DATA*/null", payload), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    render(parser.parse_args().folder)
