"""Independent cross-year replay: two new math cohorts and a fifth KT1 shard.

Run after external_data. The 2008-09 challenge test file has masked labels.
Only its labeled training stream is used for evaluation, never for fitting or
model selection. Keep all downloads and numeric matrices in temporary folders.
"""

import argparse
import csv
import hashlib
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

import numpy as np
import pandas as pd

from . import external_data as previous
from .equal_replay import cluster, replay
from .practice_replay import histories
from .risk_data import checked, ednet_streams, stream_table

ALGEBRA = "algebra_2008_2009"
BRIDGE = "bridge_to_algebra_2008_2009"
MATH = {ALGEBRA: 3, BRIDGE: 6}
KDD = {f"{name}_{i}": (name, i) for name, folds in MATH.items() for i in range(folds)}
EDNET = {"ednet_y1": (0, 1, 2), "ednet_y2": (3, 4, 5), "ednet_y3": (6, 7, 8, 9)}
NAMES = (*KDD, *EDNET)
USER = "Anon Student Id"
STEP = "KC(SubSkills)"
TIME = "First Transaction Time"
LABEL = "Correct First Attempt"
SNAPSHOTS = {
    ALGEBRA + ".zip": (
        "https://kdd.org/cupfiles/algebra_2008_2009.zip",
        238797806,
        "8871ec1ea627cba4d88ecec578af1502a814a0ebe48288bed3a577cbe443086f",
    ),
    BRIDGE + ".zip": (
        "https://kdd.org/cupfiles/bridge_to_algebra_2008_2009.zip",
        460467110,
        "4b776ac65f8de9b03c67e3892fb874fd85d8348156269ab8e97cde58b602d75b",
    ),
    "ednet_fifth.parquet": (
        "https://huggingface.co/datasets/mgor/EDNet/resolve/2e0fb7f2f0dbcb8cd62a29bb30d9e89ec943a145/kt1/train-00004-of-00011.parquet",
        170671996,
        "e3d9091f342e6310a18ad2a396561f464e14c7cf5692591b4d10e79d3b8d0bab",
    ),
}


def snapshot(folder, name, download):
    url, size, digest = SNAPSHOTS[name]
    path = folder / name
    if not path.exists() and download:
        folder.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".part")
        with urlopen(url, timeout=300) as res, tmp.open("xb") as out:
            while block := res.read(4 * 1024**2):
                if out.tell() + len(block) > size:
                    raise ValueError("Oversized input")
                out.write(block)
        with tmp.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                raise ValueError("Invalid cross-year download")
        tmp.rename(path)
    with path.open("rb") as f:
        if path.stat().st_size != size or hashlib.file_digest(f, "sha256").hexdigest() != digest:
            raise ValueError("Invalid cross-year snapshot")
    return path


def chunks(folder, name, fields, download):
    path = snapshot(folder, name + ".zip", download)
    with (
        ZipFile(path) as archive,
        archive.open(name + "_train.txt") as f,
        pd.read_csv(
            f,
            sep="\t",
            quoting=csv.QUOTE_NONE,
            encoding="latin1",
            usecols=fields,
            dtype={USER: str},
            chunksize=300_000,
        ) as chunks,
    ):
        yield from chunks


def math_frames(frames, exclude, parts):
    """Assign each learner once before filtering. Compact codes are for matching only."""
    seen = set()
    names, skills = {}, {}
    batches = []
    total = np.zeros(parts, dtype=int)
    n = 0

    def codes(column, vocabulary):
        encoded, keys = pd.factorize(column)
        if (encoded < 0).any():
            raise ValueError("Missing identifier")
        lookup = np.array([vocabulary.setdefault(k, len(vocabulary)) for k in keys], dtype=np.int32)
        return lookup[encoded]

    for frame in frames:
        if not np.array_equal(frame["Row"], np.arange(n + 1, n + len(frame) + 1)):
            raise ValueError("Repeated, missing or shuffled challenge rows")
        n += len(frame)
        if frame[USER].isna().any():
            raise ValueError("Unidentified student")
        unique = frame[USER].unique()
        seen.update(unique)
        bins = {user: cluster("ct", user) % parts for user in unique}
        bucket = frame[USER].map(bins)
        total += np.bincount(bucket, minlength=parts)
        keep = ~frame[USER].isin(exclude) & ~frame[STEP].str.contains("~~", na=False)
        data = frame.loc[keep].dropna()
        if not data[LABEL].isin([0, 1]).all():
            raise ValueError("Invalid first-attempt target")
        times = pd.to_datetime(data[TIME], format="%Y-%m-%d %H:%M:%S.%f", errors="raise")
        batches.append(
            pd.DataFrame(
                {
                    "user": codes(data[USER], names),
                    "skill": codes(data[STEP], skills),
                    "item": data["Row"].to_numpy(np.int32),
                    "time": times.to_numpy(np.int64),
                    "outcome": data[LABEL].to_numpy(np.int8),
                    "bucket": bucket.loc[data.index].to_numpy(np.int8),
                }
            )
        )
    print(
        "raw students, excluded overlaps, raw steps", len(seen), len(exclude & seen), n, flush=True
    )
    return seen, total, tuple(names), pd.concat(batches, ignore_index=True)


def signature():
    return hashlib.sha256(previous.signature().encode() + Path(__file__).read_bytes()).hexdigest()


def read(cache, key):
    if key not in NAMES:
        raise ValueError("Unknown year cohort")
    with np.load(cache / (key + ".npz"), allow_pickle=False) as f:
        if str(f["name"]) != key or str(f["version"]) != signature():
            raise ValueError("Stale or mismatched year cache")
        return {k: f[k] for k in ("user", "pairs", "items", "x", "practice", "raw")}


def make(cache, key, namespace, raw, streams, initial=None):
    target = cache / (key + ".npz")
    if target.exists():
        data = read(cache, key)
    else:
        data = replay(streams() if initial is None else initial, namespace, raw)
        data["practice"] = histories(data, streams(), namespace)
        tmp = target.with_suffix(".part")
        with tmp.open("wb") as out:
            np.savez(out, name=key, version=signature(), **data)
        tmp.replace(target)
    print(key, int(data["pairs"][:, 0].sum()), len(data["user"]), flush=True)


def build(old, extra, external, folder, cache, keys, download=False):
    cache.mkdir(parents=True, exist_ok=True)
    if any(k in KDD for k in keys):
        prior = previous.prior_users(old, external, previous.BRIDGE, download)
        for frame in previous.kdd_frames(external, previous.BRIDGE, [USER], download):
            prior.update(frame[USER].unique())
        for name, parts in MATH.items():
            requested = [k for k in keys if k in KDD and KDD[k][0] == name]
            if not requested:
                if name == ALGEBRA:
                    for block in chunks(folder, name, [USER], download):
                        prior.update(block[USER].unique())
                continue
            frames = chunks(folder, name, ["Row", USER, STEP, TIME, LABEL], download)
            learners, raw, users, table = math_frames(frames, prior, parts)
            prior.update(learners)
            for k in requested:
                bucket = KDD[k][1]
                sub = table[table.bucket == bucket]

                def streams(sub=sub, users=users):
                    for user, batches in stream_table(sub):
                        yield users[user], batches

                make(cache, k, "ct", int(raw[bucket]), streams)
                del streams, sub
            del table
    if any(k in EDNET for k in keys):
        answers = snapshot(folder, "ednet_fifth.parquet", download)
        questions = checked(extra, "edquestions.parquet")
        for k in keys:
            if k in EDNET:
                # ednet_streams checks for touching or overlapping solving intervals.
                raw, iterator = ednet_streams(answers, questions, EDNET[k])

                def streams(k=k):
                    return ednet_streams(answers, questions, EDNET[k])[1]

                make(cache, k, "ednet", raw, streams, iterator)
                del iterator, streams


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("old", "extra", "external", "folder", "cache"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--only", choices=NAMES, nargs="+")
    args = parser.parse_args()
    build(
        args.old,
        args.extra,
        args.external,
        args.folder,
        args.cache,
        args.only or NAMES,
        args.download,
    )
