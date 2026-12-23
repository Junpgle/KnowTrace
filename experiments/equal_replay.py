"""Replay responses to build pre-feedback inputs. Only temporary local numeric caches."""

import argparse
import hashlib
import json
from array import array
from pathlib import Path

import numpy as np
from knowtrace.guard import Account
from knowtrace.predictor import Learner
from knowtrace.selector import MODELS
from knowtrace.switch import TOL, WEIGHTS, Switch

from .equal_data import CONFIRM, FRESH, PRECHECK, REFERENCE, TRAIN, VALID, source

SOURCES = (
    *TRAIN,
    *REFERENCE,
    "junyi_train",
    *VALID,
    "as",
    "ct",
    *PRECHECK,
    *CONFIRM,
    "junyi",
    *FRESH,
    "eedi_day",
)
# No raw user IDs or skill IDs in numeric buffers. Group IDs only for scoring / folds.
ITEM_FIELDS = (
    "pair",
    "prefix",
    "batch",
    "position",
    "prior",
    "base",
    "raw",
    "guard",
    "label",
    "model",
    "history",
    "attempts",
)
PAIR_FIELDS = ("length", "onset", "base_total", "base_after", "guard_total", "count")
CACHE_VERSION = 3


def cluster(name, user):
    # Same learner across SLP subjects. All partitions of a source share the
    # namespace, so the overlap check can also detect an incorrect train split.
    if name.startswith("slp_"):
        name = "slp"
    elif name in ("ed1", "ed2", *FRESH) or name.startswith("ednet_"):
        name = "ednet"
    elif name.startswith("junyi_"):
        name = "junyi"
    elif name in (*TRAIN, *VALID):
        name = name.split("_")[0]
    elif name == "eedi_day":
        name = "eedi"
    digest = hashlib.sha256(f"{name}/{user}".encode()).digest()
    return int.from_bytes(digest[:7], "big")


def replay(streams, name, raw):
    features = array("d")
    items = array("d")
    pairs = array("d")
    learners = []
    for group, (user, batches) in enumerate(streams):
        learners.append(cluster(name, user))
        model, learner, prior = Switch(), Learner(), Account()
        changed = 0
        onset = None
        base_total = base_after = guard_total = 0.0
        for batch in batches:
            n, size = prior.n, len(batch)
            if not size:
                continue
            # observe returns strictly pre-response predictions. For singletons
            # no other prediction in this batch can see the updated learner.
            if size == 1:
                skill, y = batch[0]
                forecasts = [learner.observe(skill, y)]
            else:
                forecasts = [learner.predict(k) for k, _ in batch]
            offers = [
                model.offer(k, p, changed, size) for (k, _), p in zip(batch, forecasts, strict=True)
            ]
            old = [model.gate.predict(p, prior, size)[0] for p in forecasts]
            if onset is None and any(offers):
                onset = n
            feedback = []
            before = changed
            for pos, ((skill, y), pred, offer, q) in enumerate(
                zip(batch, forecasts, offers, old, strict=True)
            ):
                p = pred["v2"]
                if (offer is not None) != (abs(q - p) > TOL):
                    raise ArithmeticError("Inconsistent adjustment mask")
                if offer is not None:
                    if offer.model != model.gate.proposal or offer.raw != pred[offer.model]:
                        raise ArithmeticError("Changed the original proposal")
                    if tuple(offer.inputs) != tuple(WEIGHTS):
                        raise ValueError("Feature schema changed")
                    features.extend(offer.inputs.values())
                    items.extend(
                        (
                            group,
                            n,
                            size,
                            pos,
                            before,
                            p,
                            offer.raw,
                            q,
                            y,
                            MODELS.index(offer.model),
                            offer.history,
                            offer.attempts,
                        )
                    )
                    changed += 1
                loss = (p - y) ** 2
                base_total += loss
                guard_total += (q - y) ** 2
                if onset is not None:
                    base_after += loss
                prior.record(p, q, y)
                if size > 1:
                    learner.observe(skill, y)
                feedback.append((skill, pred, y))
            model.observe_batch(feedback)
        if prior.n <= 0:
            raise ValueError("Empty course")
        pairs.extend(
            (
                prior.n,
                prior.n if onset is None else onset,
                base_total,
                base_after,
                guard_total,
                changed,
            )
        )
    if len(set(learners)) != len(learners):
        raise ValueError("A learner occurs twice within a single course")
    m = np.frombuffer(items, dtype=np.float64).reshape(-1, len(ITEM_FIELDS))
    v = np.frombuffer(pairs, dtype=np.float64).reshape(-1, len(PAIR_FIELDS))
    x = np.frombuffer(features, dtype=np.float64).reshape(len(m), len(WEIGHTS))
    if not np.isfinite(x).all():
        raise ArithmeticError("Non-finite input")
    return {
        "raw": raw,
        "items": m,
        "pairs": v,
        "x": x,
        "user": np.asarray(learners, dtype=np.uint64),
    }


def fingerprint():
    # Refuse to reuse stale feature caches after a code or input schema change.
    paths = [Path(__file__), Path(__file__).with_name("equal_data.py")]
    root = paths[0].parents[1]
    paths.extend(
        root / "backend" / "knowtrace" / (key + ".py")
        for key in ("switch", "selector", "guard", "predictor", "bkt")
    )
    paths.extend(root / "experiments" / (key + ".py") for key in ("risk_data", "data"))
    texts = [p.read_text(encoding="utf-8") for p in paths]
    return hashlib.sha256(json.dumps([CACHE_VERSION, list(WEIGHTS), *texts]).encode()).hexdigest()


def validate(name, data):
    ref = json.loads(
        Path(__file__).with_name("reference").joinpath("risk.json").read_text(encoding="utf-8")
    )["datasets"]
    if name not in ref:
        return
    previous = ref[name]
    n = data["pairs"][:, 0].sum()
    if (len(data["pairs"]), n, len(data["items"])) != (
        previous["courses"],
        previous["n"],
        previous["models"]["guard"]["changes"],
    ):
        raise ValueError(f"Prior counts do not match for {name}")
    for col, key in ((2, "v2"), (4, "guard")):
        if abs(data["pairs"][:, col].sum() / n - previous["models"][key]["brier"]) > TOL:
            raise ValueError(f"Prior forecasts do not match for {name}/{key}")


def read(cache, name):
    if name not in SOURCES:
        raise ValueError("Unknown split")
    with np.load(cache / f"{name}.npz", allow_pickle=False) as f:
        if str(f["version"]) != fingerprint() or str(f["name"]) != name:
            raise ValueError(f"Stale experiment cache for {name}, rerun experiments.equal_replay")
        return {key: f[key] for key in ("items", "pairs", "x", "user", "raw")}


def build(name, old, extra, cache):
    path = cache / f"{name}.npz"
    if path.exists():
        with np.load(path, allow_pickle=False) as f:
            if str(f["version"]) == fingerprint() and str(f["name"]) == name:
                print(name, "reused", flush=True)
                return
    raw, streams = source(name, old, extra)
    data = replay(streams, name, raw)
    validate(name, data)
    tmp = path.with_suffix(".tmp")
    with tmp.open("wb") as out:
        np.savez(out, version=fingerprint(), name=name, **data)
    tmp.replace(path)
    print(name, int(data["pairs"][:, 0].sum()), len(data["pairs"]), len(data["items"]), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old", type=Path)
    parser.add_argument("extra", type=Path)
    parser.add_argument("cache", type=Path)
    parser.add_argument("--only", nargs="+", choices=SOURCES)
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    for dataset in args.only or SOURCES:
        build(dataset, args.old, args.extra, args.cache)
