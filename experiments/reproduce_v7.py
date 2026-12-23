"""Verify the release offline or replay its two new cohorts using frozen models.

No arguments: stdlib-only checks. For raw replication see V7.md. The disjointness
check against historical people requires all previous caches and independent_eval.
"""

import argparse
import json
from hashlib import sha256
from math import isclose, isfinite
from pathlib import Path

from .export_validation import ROOT, SOURCE, VIEW, export

FOLDER = SOURCE.parent
POLICY = "brier_switch_v7"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def same(observed, expected, key):
    if isinstance(expected, dict):
        if observed.keys() != expected.keys():
            raise ValueError("Unexpected fields in " + key)
        for k, v in expected.items():
            same(observed[k], v, key + "/" + k)
    elif isinstance(expected, list):
        for i, (a, b) in enumerate(zip(observed, expected, strict=True)):
            same(a, b, f"{key}/{i}")
    elif isinstance(expected, float):
        if not (isfinite(observed) and isclose(observed, expected, abs_tol=1e-10, rel_tol=1e-10)):
            raise ValueError(f"{key}: {observed} != {expected}")
    elif observed != expected:
        raise ValueError(f"{key}: {observed} != {expected}")


def verify():
    evidence = read(SOURCE)
    lock = read(FOLDER / "locked7.json")
    same(lock["policy"], POLICY, "frozen policy")
    for name, digest in lock["hashes"].items():
        path = ROOT / name
        if name == "backend/knowtrace/forecast_log.py":
            # The application chose v6 until the challenge passed. Keep the
            # pre-integration source as a snapshot, not an importable module.
            path = FOLDER / "pre_v7_forecast_log.txt"
        if not path.resolve().is_relative_to(ROOT):
            raise ValueError("Unexpected path in locked7.json")
        same(sha256(path.read_bytes()).hexdigest(), digest, name)
    same(export(evidence), read(VIEW), "public display")
    checks = [v for group in evidence["acceptance"].values() for v in group.values()]
    if len(checks) != 17 or not all(v is True for v in checks):
        raise ValueError("Frozen acceptance criteria did not pass")
    candidates = read(FOLDER / "candidates7.json")
    for group, windows in candidates.items():
        for window, block in windows.items():
            expected = evidence["datasets"][group][window]
            for key in ("n", "courses"):
                same(block[key], expected[key], key)
            for name in ("v2", "switch"):
                m = expected["models"][name]
                for key, x in block["models"][name].items():
                    if key in m:
                        same(x, m[key], f"{group}/{window}/{name}/{key}")
    for tag in ("earlier", "reserve", "external", "year", "final", "independent"):
        data = read(FOLDER / f"v7{tag}.json")
        same(data["mode"], tag, "mode")
        same(data["switch"], POLICY, "policy")
        same(data["sha256"], evidence["sha256"], "model hashes")
        same(data["split_counts"], evidence["split_counts"], "split")
        match = data["datasets"][tag]["same_items"]
        old, prior, new = (match["models"][k] for k in ("v2", "v6", "switch"))
        same(new["changes"], match["n"], "changes")
        same(prior["changes"], match["n"], "prior changes")
        same(match["learners_vs_v6"]["lost"], 0, "lost beneficiaries")
        if new["macro_brier"] >= prior["macro_brier"] or new["brier"] >= prior["brier"]:
            raise ValueError("Regressed from v6 on " + tag)
        print(
            f"{tag:12} {match['n']:7} changes   macro Brier v2/v6/v7 "
            f"{old['macro_brier']:.8f} {prior['macro_brier']:.8f} {new['macro_brier']:.8f}"
        )
    print(
        f"Offline checks passed: {len(lock['hashes'])} frozen files, {len(checks)} recorded criteria. No raw histories read."
    )
    return evidence


def replay(args, expected):
    from . import independent_data as cohorts
    from .equal_score import Trajectories
    from .independent_eval import conditions, evaluate, summary
    from .risk_data import checked

    if args.download:
        args.extra.mkdir(exist_ok=True, parents=True)
    checked(args.extra, "edquestions.parquet", args.download)
    cohorts.build(args.extra, args.downloads, args.cache, cohorts.NAMES, args.download)
    parts = {}
    known = set()
    for key in cohorts.NAMES:
        trial = evaluate(None, None, {"independent": args.cache}, "independent", key)
        ids = set(trial.user.tolist())
        if len(ids) != len(trial.user) or not known.isdisjoint(ids):
            raise ValueError("Repeated learner in the new cohorts")
        known.update(ids)
        same(summary(trial), expected["datasets"][key], key)
        parts[key] = trial
    same(len(known), expected["split_counts"]["new"], "new learners")
    for name, keys in (
        ("xes", cohorts.XES),
        ("ednet", cohorts.EDNET),
        ("independent", cohorts.NAMES),
    ):
        merged = Trajectories.combine([parts[key] for key in keys])
        actual = summary(merged, expected["repetitions"])
        same(actual, expected["datasets"][name], name)
        if name == "independent":
            same(conditions(actual["same_items"]), expected["acceptance"], "recomputed criteria")
        print("Reproduced", name, flush=True)
    print("Historical overlap check not run. Use independent_eval to include earlier cohorts.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extra", type=Path)
    parser.add_argument("--downloads", type=Path)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args()
    paths = (args.extra, args.downloads, args.cache)
    if (args.download or any(paths)) and not all(paths):
        parser.error("Replay requires --extra, --downloads and --cache")
    frozen = verify()
    if all(paths):
        replay(args, frozen)
