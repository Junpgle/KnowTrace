"""Create the small, public-only validation snapshot used in the learning report."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "experiments/results/v7independent.json"
VIEW = ROOT / "frontend/src/validation.json"


def export(data):
    if data["switch"] != "brier_switch_v7" or data["mode"] != "independent":
        raise ValueError("Unexpected policy or split")
    for filename, expected in data["sha256"].items():
        if Path(filename).name != filename:
            raise ValueError("Invalid path")
        path = ROOT / "backend/knowtrace" / filename
        if not path.exists():
            path = ROOT / "experiments" / filename
        if sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError("The frozen policy or evaluator changed: " + filename)
    groups = {}
    for key in ("independent", "xes", "ednet"):
        group = data["datasets"][key]
        matched = group["same_items"]
        changes = matched["learners_vs_v6"]
        groups[key] = {
            "learners": group["all"]["people"],
            "answers": group["all"]["n"],
            "active": matched["people"],
            "n": matched["n"],
            "added": changes["added"],
            "lost": changes["lost"],
            "declined": changes["declined_vs_v6"],
            "improved": changes["improved_vs_v6"],
            "interval": matched["intervals"]["macro_vs_v6"][1:],
            "models": {
                name: {
                    k: matched["models"][model][k]
                    for k in ("macro_brier", "brier", "people_better", "people_worse")
                }
                for model, name in (("v2", "v2"), ("v6", "v6"), ("switch", "v7"))
            },
        }
    for field in ("n", "active", "answers", "learners"):
        if groups["independent"][field] != groups["xes"][field] + groups["ednet"][field]:
            raise ValueError("Missing records or non-disjoint learners")
    return {"repetitions": data["repetitions"], "groups": groups}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    snapshot = export(json.loads(SOURCE.read_text(encoding="utf-8")))
    if args.check:
        if json.loads(VIEW.read_text(encoding="utf-8")) != snapshot:
            raise SystemExit("Regenerate validation.json")
        print("Verified frozen policy, evaluator and aggregate data")
    else:
        VIEW.write_text(json.dumps(snapshot, indent=2, allow_nan=False) + "\n", encoding="utf-8")
