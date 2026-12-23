"""Extra test-only cohorts, distinct from all calibrator training partitions.

python -m experiments.external_data OLD EXTRA EXTERNAL CACHE --download
The existing inputs OLD and EXTRA are the raw pyBKT and public benchmark
folders. The new download and numeric cache folders must be temporary.
"""

import argparse
import csv
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

import numpy as np
import pandas as pd

from .data import CHECKSUM
from .equal_replay import replay
from .practice_replay import histories, version
from .risk_data import checked, ednet_streams, stream_table

# https://kdd.org/kdd-cup/view/kdd-cup-2010-student-performance-evaluation/Data
ALGEBRA = "algebra_2006_2007"
BRIDGE = "bridge_to_algebra_2006_2007"
KDD = {ALGEBRA: "KC(Default)", BRIDGE: "KC(SubSkills)"}
EDNET = {"ednet_x1": (0, 1, 2), "ednet_x2": (3, 4, 5), "ednet_x3": (6, 7, 8, 9)}
NAMES = (*EDNET, *KDD)
SNAPSHOTS = {
    "ednet_fourth.parquet": (
        "https://huggingface.co/datasets/mgor/EDNet/resolve/2e0fb7f2f0dbcb8cd62a29bb30d9e89ec943a145/kt1/train-00003-of-00011.parquet",
        170684579,
        "a47e27a75cb265ad124609a31c3aea2c757940384d55d17c8dcb29a158fb8544",
    ),
    ALGEBRA + ".zip": (
        "https://kdd.org/cupfiles/algebra_2006_2007.zip",
        56219771,
        "934b795de66a8402171b9f98815e10f91c5af93c840225f5c576678bc6a9c49f",
    ),
    BRIDGE + ".zip": (
        "https://kdd.org/cupfiles/bridge_to_algebra_2006_2007.zip",
        68480548,
        "b1294ef413dbf9822a3192f0271a2fed528a067f186739146e2a02bde75081a9",
    ),
}


def snapshot(folder, filename, download):
    url, size, expected = SNAPSHOTS[filename]
    path = folder / filename
    if not path.exists() and download:
        folder.mkdir(exist_ok=True, parents=True)
        with urlopen(url, timeout=300) as response:
            data = response.read(size + 1)
        if len(data) != size or hashlib.sha256(data).hexdigest() != expected:
            raise ValueError("Incorrect external snapshot")
        with path.open("xb") as out:
            out.write(data)
    if path.stat().st_size != size or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError("Incorrect external snapshot")
    return path


def kdd_frames(external, key, columns, download=False):
    path = snapshot(external, key + ".zip", download)
    with ZipFile(path) as archive:
        # The master contains the labels of the test rows. Do not also
        # include the unlabeled test file, which would duplicate those steps.
        for suffix in ("train", "master"):
            with archive.open(f"{key}_{suffix}.txt") as f:
                yield pd.read_csv(
                    f,
                    sep="\t",
                    encoding="latin1",
                    quoting=csv.QUOTE_NONE,
                    usecols=columns,
                    dtype={"Anon Student Id": str},
                )


def prior_users(old, external, key, download=False):
    # Use the raw ID namespace. Source prefixes alone would miss overlaps
    # between the pyBKT Cognitive Tutor sample and this benchmark.
    ct = old / "ct.csv"
    if hashlib.sha256(ct.read_bytes()).hexdigest() != CHECKSUM["ct"]:
        raise ValueError("Unverified CT sample")
    user = "Anon Student Id"
    prior = set(pd.read_csv(ct, usecols=[user], encoding="latin1", dtype=str)[user])
    if key == BRIDGE:
        for frame in kdd_frames(external, ALGEBRA, [user], download):
            prior.update(frame[user].unique())
    return prior


def algebra(old, external, key, download=False):
    user, skill = "Anon Student Id", KDD[key]
    time, outcome = "First Transaction Time", "Correct First Attempt"
    fields = [user, skill, time, outcome, "Row"]
    exclude = prior_users(old, external, key, download)
    df = pd.concat(kdd_frames(external, key, fields, download), ignore_index=True)
    raw = len(df)
    if df["Row"].duplicated().any() or df[user].isna().any():
        raise ValueError("Missing student identifier or duplicate step")
    overlap = set(df[user].unique()) & exclude
    print(key, "overlapping pseudonyms excluded", len(overlap), flush=True)
    # Single-KC steps only, one target per original step. Avoiding expansion
    # prevents a simultaneous outcome appearing as input to the next question.
    keep = ~df[user].isin(exclude) & df[skill].notna() & ~df[skill].str.contains("~~", na=False)
    df = df.loc[keep].dropna(subset=fields).copy()
    if not df[outcome].isin([0, 1]).all():
        raise ValueError("Invalid first-attempt target")
    df[time] = pd.to_datetime(df[time], format="%Y-%m-%d %H:%M:%S.%f", errors="raise")
    table = df.rename(
        columns={user: "user", skill: "skill", time: "time", outcome: "outcome", "Row": "item"}
    )
    return raw, stream_table(table)


def join_ties(source, output):
    """A batch in shard four starts at the previous batch's exact last timestamp.

    Merge touching intervals, never assigning an order by response, and preserve
    file order for the boundary-learner check in ednet_streams.
    """
    import duckdb

    with duckdb.connect(config={"threads": 2, "memory_limit": "800MB"}) as db:
        db.read_parquet(str(source), file_row_number=True).create_view("a")
        db.execute("""CREATE TEMP TABLE ties AS
          WITH spans AS (
            SELECT subject_id, solving_id, min(timestamp) AS lo, max(timestamp) AS hi
              FROM a GROUP BY subject_id, solving_id
          ), previous AS (
            SELECT *, lag(hi) OVER seq AS prev_end, lag(solving_id) OVER seq AS previous_id
            FROM spans WINDOW seq AS (PARTITION BY subject_id ORDER BY solving_id)
          )
          SELECT subject_id, solving_id, previous_id, lo - prev_end AS gap
          FROM previous WHERE lo <= prev_end""")
        if db.execute("SELECT count(*), min(gap) FROM ties").fetchone() != (1, 0):
            raise ValueError("Unexpected EdNet timing pattern")
        db.sql("""SELECT a.* EXCLUDE (solving_id, file_row_number),
                  coalesce(t.previous_id, a.solving_id) AS solving_id
                  FROM a LEFT JOIN ties t USING (subject_id, solving_id)
                  ORDER BY file_row_number""").write_parquet(str(output))


def source(old, extra, external, key, download=False, *, merged=None):
    if key in EDNET:
        if merged is None:
            raise ValueError("Prepare the timestamp ties before replay")
        if not merged.exists():
            join_ties(snapshot(external, "ednet_fourth.parquet", download), merged)
        return ednet_streams(merged, checked(extra, "edquestions.parquet"), EDNET[key])
    return algebra(old, external, key, download)


def signature():
    return hashlib.sha256(version().encode() + Path(__file__).read_bytes()).hexdigest()


def namespace(key):
    return "ct" if key in KDD else "ednet"


def read_external(cache, key):
    if key not in NAMES:
        raise ValueError("Unknown external partition")
    with np.load(cache / f"{key}.npz", allow_pickle=False) as table:
        if str(table["name"]) != key or str(table["version"]) != signature():
            raise ValueError("Incorrect or stale external split")
        return {k: table[k] for k in ("user", "pairs", "items", "x", "raw", "practice")}


def build(old, extra, external, cache, names, download=False):
    cache.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory() as tmp:
        _prepare(old, extra, external, cache, names, download, Path(tmp) / "batch.parquet")


def _prepare(old, extra, external, cache, names, download, merged):
    for key in names:
        target = cache / f"{key}.npz"
        if target.exists():
            data = read_external(cache, key)
        else:
            raw, streams = source(old, extra, external, key, download, merged=merged)
            data = replay(streams, namespace(key), raw)
            _, streams = source(old, extra, external, key, merged=merged)
            data["practice"] = histories(data, streams, namespace(key))
            tmp = target.with_suffix(".part")
            with tmp.open("wb") as f:
                np.savez(f, name=key, version=signature(), **data)
            tmp.replace(target)
        print(key, int(data["pairs"][:, 0].sum()), len(data["user"]), flush=True)
        del data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("old", "extra", "external", "cache"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--only", choices=NAMES, nargs="+")
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args()
    build(args.old, args.extra, args.external, args.cache, args.only or NAMES, args.download)
