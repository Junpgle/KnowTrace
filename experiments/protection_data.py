"""Public cohorts reserved for the additional per-course protection check.

Run from the project root with PYTHONPATH=backend:
python -m experiments.protection_data EXTRA DOWNLOADS CACHE --download
All directories are temporary. Use protection_eval to verify disjoint learners.
"""

import argparse
import csv
import hashlib
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

import numpy as np
import pandas as pd

from .equal_replay import replay
from .practice_replay import histories
from .risk_data import checked, ednet_streams, stream_table
from .year_data import LABEL, TIME, USER
from .year_data import signature as previous_signature

ALGEBRA = "algebra_2005_2006"
SKILL = "KC(Default)"
EDNET = {"ednet_z1": (0, 1, 2), "ednet_z2": (3, 4, 5), "ednet_z3": (6, 7, 8, 9)}
NAMES = (ALGEBRA, *EDNET)
SNAPSHOTS = {
    ALGEBRA + ".zip": (
        "https://kdd.org/cupfiles/algebra_2005_2006.zip",
        22442608,
        "a38d1fb55b139a38dfb019391417824855aef9104f51291d93fba614dacc9c84",
    ),
    "ednet_sixth.parquet": (
        "https://huggingface.co/datasets/mgor/EDNet/resolve/2e0fb7f2f0dbcb8cd62a29bb30d9e89ec943a145/kt1/train-00005-of-00011.parquet",
        171146215,
        "e155dc9ed2bc30483f0fb3038ea0afbc3b825624b1a67ee168066425378bb75b",
    ),
}


def snapshot(folder, name, download):
    path = folder / name
    url, size, digest = SNAPSHOTS[name]
    if not path.exists() and download:
        folder.mkdir(exist_ok=True, parents=True)
        with urlopen(url, timeout=300) as res:
            data = res.read(size + 1)
        if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("Invalid protection-test snapshot")
        with path.open("xb") as out:
            out.write(data)
    if path.stat().st_size != size or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("Incorrect protection-test cohort")
    return path


def algebra(path):
    # train + master includes every labeled step once. The archive also contains
    # an unlabeled test split and a combined copy, both deliberately skipped.
    fields = [USER, "Row", TIME, SKILL, LABEL]
    frames = []
    with ZipFile(path) as z:
        for suffix in ("train", "master"):
            with z.open(f"{ALGEBRA}_{suffix}.txt") as f:
                frames.append(
                    pd.read_csv(
                        f,
                        sep="\t",
                        encoding="latin1",
                        quoting=csv.QUOTE_NONE,
                        usecols=fields,
                        dtype={USER: str},
                    )
                )
    df = pd.concat(frames, ignore_index=True)
    if df[USER].isna().any() or df["Row"].duplicated().any():
        raise ValueError("Missing learner or repeated step")
    raw = len(df)
    df = df.loc[~df[SKILL].str.contains("~~", na=False)].dropna().copy()
    if not df[LABEL].isin([0, 1]).all():
        raise ValueError("Invalid first-attempt response")
    df[TIME] = pd.to_datetime(df[TIME], format="%Y-%m-%d %H:%M:%S.%f", errors="raise")
    table = df.rename(
        columns={USER: "user", TIME: "time", "Row": "item", LABEL: "outcome", SKILL: "skill"}
    )
    return raw, stream_table(table)


def signature():
    return hashlib.sha256(previous_signature().encode() + Path(__file__).read_bytes()).hexdigest()


def read(cache, key):
    if key not in NAMES:
        raise ValueError("Unknown final split")
    with np.load(cache / (key + ".npz"), allow_pickle=False) as f:
        if str(f["name"]) != key or str(f["version"]) != signature():
            raise ValueError("Stale or mismatched final split")
        return {k: f[k] for k in ("user", "pairs", "items", "x", "practice", "raw")}


def build(extra, folder, cache, keys, download=False):
    cache.mkdir(exist_ok=True, parents=True)
    for key in keys:
        target = cache / (key + ".npz")
        if target.exists():
            data = read(cache, key)
        else:

            def source(key=key):
                if key == ALGEBRA:
                    return algebra(snapshot(folder, ALGEBRA + ".zip", download))
                return ednet_streams(
                    snapshot(folder, "ednet_sixth.parquet", download),
                    checked(extra, "edquestions.parquet"),
                    EDNET[key],
                )

            name = "ct" if key == ALGEBRA else "ednet"
            raw, streams = source()
            data = replay(streams, name, raw)
            data["practice"] = histories(data, source()[1], name)
            tmp = target.with_suffix(".part")
            with tmp.open("wb") as out:
                np.savez(out, version=signature(), name=key, **data)
            tmp.replace(target)
        print(key, int(data["pairs"][:, 0].sum()), len(data["user"]), flush=True)
        del data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("extra", "folder", "cache"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--only", nargs="+", choices=NAMES)
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args()
    build(args.extra, args.folder, args.cache, args.only or NAMES, args.download)
