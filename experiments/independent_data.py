"""Independent math and language cohorts for a frozen, paired switch evaluation.

PYTHONPATH=backend python -m experiments.independent_data EXTRA DOWNLOADS CACHE --download

XES3G5M (https://github.com/ai4ed/XES3G5M) records are expanded by skill
in this public snapshot. Reconstruct attempts before filtering. Both shards
are evaluation only, including the file named "train". No metadata about
learners, question text, or student identifiers are features.
"""

import argparse
import hashlib
from pathlib import Path
from urllib.request import urlopen

import duckdb
import numpy as np
import pandas as pd

from .equal_replay import replay
from .practice_replay import histories
from .protection_data import signature as prior_signature
from .risk_data import checked, stream_table

XES = ("xes_test", "xes_train")
EDNET = {"ednet_w1": (0, 1, 2), "ednet_w2": (3, 4, 5), "ednet_w3": (6, 7, 8, 9)}
NAMES = (*XES, *EDNET)
SNAPSHOTS = {
    "xes_train.parquet": (
        "https://huggingface.co/datasets/Atomi/XES3G5M_interaction_sequences/resolve/1954b417f2743af92be45218f79f61e4a4d4a78b/data/train-00000-of-00001.parquet",
        38266051,
        "0be9cb7fed2951ac28ecc0410df3fd075489cdddcafeb3f809fcd4cba817485d",
    ),
    "xes_test.parquet": (
        "https://huggingface.co/datasets/Atomi/XES3G5M_interaction_sequences/resolve/1954b417f2743af92be45218f79f61e4a4d4a78b/data/test-00000-of-00001.parquet",
        9611422,
        "973314486eb65f246dac4d856d6ac79e40c5223aa03f6e045ef43ca4256b4cbf",
    ),
    "ednet_seventh.parquet": (
        "https://huggingface.co/datasets/mgor/EDNet/resolve/2e0fb7f2f0dbcb8cd62a29bb30d9e89ec943a145/kt1/train-00006-of-00011.parquet",
        170933762,
        "5ec03091ca37faca0bf9f6be4aeed75dfef8ad702421a81703b5680d01f248f4",
    ),
}


def snapshot(folder, name, download):
    url, size, digest = SNAPSHOTS[name]
    path = folder / name
    if not path.exists() and download:
        folder.mkdir(exist_ok=True, parents=True)
        with urlopen(url, timeout=300) as incoming:
            data = incoming.read(size + 1)
        if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("Incorrect independent cohort")
        with path.open("xb") as out:
            out.write(data)
    if path.stat().st_size != size or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("Invalid independent snapshot")
    return path


def collapse(table):
    """Restore actual questions before excluding ambiguous multi-skill or repeated items."""
    columns = ("questions", "concepts", "responses", "timestamps", "is_repeat", "selectmasks")
    lengths = np.array([len(a) for a in table["timestamps"]])
    if any(any(len(a) != n for a, n in zip(table[k], lengths, strict=True)) for k in columns):
        raise ValueError("Different XES sequence lengths")
    user = np.repeat(table["uid"], lengths)
    item, skill, label, time, repeated, mask = [np.concatenate(table[k]) for k in columns]
    if not np.array_equal(mask == -1, item == -1) or not np.isin(mask, (-1, 1)).all():
        raise ValueError("Invalid XES padding")
    keep = mask == 1
    user, item, skill, label, time, repeated = [
        a[keep] for a in (user, item, skill, label, time, repeated)
    ]
    if (
        not len(user)
        or np.min(skill) < 0
        or not np.isin(label, (0, 1)).all()
        or not np.isin(repeated, (0, 1)).all()
    ):
        raise ValueError("Invalid XES skill, response or repetition marker")
    same = np.r_[False, user[1:] == user[:-1]]
    if np.sum(~same) != len(np.unique(user)) or np.any(same & (np.diff(time, prepend=0) < 0)):
        raise ValueError("Discontinuous learner history or unordered XES timestamps")
    valid_repeat = (
        same
        & np.r_[
            False, (time[1:] == time[:-1]) & (item[1:] == item[:-1]) & (label[1:] == label[:-1])
        ]
    )
    if ((repeated == 1) & ~valid_repeat).any():
        raise ValueError("A repeated skill does not belong to the preceding attempt")
    start = np.flatnonzero(repeated == 0)
    df = pd.DataFrame(
        {
            "user": user[start],
            "time": time[start],
            "question": item[start],
            "item": start,
            "outcome": label[start],
            "skill": skill[start],
        }
    )
    # Drop all copies of an ambiguous attempt, even if one has multiple skills.
    duplicate = df.duplicated(["user", "time", "question"], keep=False)
    single = np.diff(np.r_[start, len(user)]) == 1
    return len(start), df[single & ~duplicate].drop(columns="question")


def mathematics(path):
    with duckdb.connect(config={"threads": 2, "memory_limit": "750MB"}) as db:
        db.read_parquet(str(path), file_row_number=True).create_view("events")
        table = db.execute("""SELECT uid, questions, concepts, responses, timestamps,
                               is_repeat, selectmasks FROM events ORDER BY file_row_number""").fetchnumpy()
    raw, df = collapse(table)
    return raw, stream_table(df)


def merge_ties(df):
    """Predict adjacent bundles sharing an endpoint as one batch, including chains."""
    times = df.groupby(["user", "time"], sort=True).stamp.agg(["min", "max"])
    prior = times.groupby(level=0)["max"].shift()
    if (times["min"] < prior).any() or df.stamp.isna().any():
        raise ValueError("Reversed or missing language timestamps")
    tied = times["min"] == prior
    if not tied.any():
        return df
    # Label-independent and deterministic. Drop ambiguous duplicates after merging.
    starts = (~tied).groupby(level=0).cumsum().rename("batch")
    return (
        df.join(starts, on=["user", "time"], validate="many_to_one")
        .drop(columns="time")
        .rename(columns={"batch": "time"})
    )


def language(answers, questions, buckets):
    """Use whole interior learner blocks from a verified KT1 shard."""

    with duckdb.connect(config={"threads": 2, "memory_limit": "750MB"}) as db:
        db.read_parquet(str(answers), file_row_number=True).create_view("answers")
        db.read_parquet(str(questions)).create_view("questions")
        # The file is grouped by learner. Discard both boundary blocks. No
        # outcomes, duration or sequence lengths enter the hash selection.
        runs = db.execute("""SELECT count(DISTINCT subject_id),
            count(*) FILTER (WHERE prior IS NULL OR prior <> subject_id) FROM
            (SELECT subject_id,lag(subject_id) OVER (ORDER BY file_row_number) AS prior
             FROM answers)""").fetchone()
        if runs[0] != runs[1]:
            raise ValueError("Noncontiguous EdNet shard")
        ids = db.execute("""SELECT subject_id FROM answers GROUP BY subject_id
                            ORDER BY min(file_row_number)""").fetchall()
        selected = [
            u
            for (u,) in ids[1:-1]
            if int.from_bytes(
                hashlib.sha256(("knowtrace/ednet-2026/" + u).encode()).digest()[:8], "big"
            )
            % 10
            in buckets
        ]
        keep = pd.DataFrame({"subject_id": selected})
        db.register("selected", keep)
        df = db.execute("""SELECT subject_id AS "user", solving_id AS "time",
                  question_id AS item, tags AS skill, is_correct AS outcome,
                  a.timestamp AS stamp, a.user_answer=q.correct_answer AS check_label
            FROM answers a JOIN selected USING(subject_id)
            LEFT JOIN questions q USING(question_id)""").df()
    raw = len(df)
    df = merge_ties(df)
    df = df[~df.duplicated(["user", "time", "item"], keep=False)]
    df = df[df.skill.notna() & (df.skill != "-1")]
    df = df.dropna(subset=["check_label", "outcome"])
    if not df.outcome.eq(df.check_label).all():
        raise ValueError("EdNet grading mismatch")
    return raw, stream_table(df)


def signature():
    return hashlib.sha256(prior_signature().encode() + Path(__file__).read_bytes()).hexdigest()


def read(cache, key):
    if key not in NAMES:
        raise ValueError("Unknown independent split")
    with np.load(cache / (key + ".npz"), allow_pickle=False) as f:
        if str(f["name"]) != key or str(f["version"]) != signature():
            raise ValueError("Stale or mismatched independent split")
        return {k: f[k] for k in ("user", "pairs", "items", "x", "practice", "raw")}


def source(extra, folder, key, download=False):
    if key in XES:
        return mathematics(snapshot(folder, key + ".parquet", download))
    return language(
        snapshot(folder, "ednet_seventh.parquet", download),
        checked(extra, "edquestions.parquet"),
        EDNET[key],
    )


def build(extra, folder, cache, keys, download=False):
    cache.mkdir(exist_ok=True, parents=True)
    for key in keys:
        target = cache / (key + ".npz")
        if target.exists():
            data = read(cache, key)
        else:
            raw, streams = source(extra, folder, key, download)
            name = "xes3g5m" if key in XES else "ednet"
            data = replay(streams, name, raw)
            data["practice"] = histories(data, source(extra, folder, key)[1], name)
            tmp = target.with_suffix(".part")
            with tmp.open("xb") as out:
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
