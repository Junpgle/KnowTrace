"""Streams for fitting, replay and independent checks of the switch calibrator."""

import argparse
import hashlib
from pathlib import Path
from urllib.request import Request, urlopen

import pandas as pd

from .data import public
from .risk_data import (
    EXTERNAL,
    HOLDOUT,
    checked,
    dataset,
    ednet,
    ednet_streams,
    stream_table,
)

REFERENCE = (*EXTERNAL, *HOLDOUT, "ednet")
TRAIN = ("as_train", "ct_train", "ed1")
VALID = ("as_valid", "ct_valid", "ed2")
PRECHECK = ("ednet_before", "junyi_before")
EDNET_FINAL = ("ednet_b", "ednet_c")
JUNYI_FINAL = ("junyi_b", "junyi_c")
CONFIRM = (*EDNET_FINAL, *JUNYI_FINAL)
NEXT_URL = "https://huggingface.co/datasets/mgor/EDNet/resolve/2e0fb7f2f0dbcb8cd62a29bb30d9e89ec943a145/kt1/train-00001-of-00011.parquet"
NEXT_HASH = "36c5a9d10e0321b7fdd71446204f72ce168088ae542985f03434f3f449109473"
FRESH = tuple(f"ed{i}" for i in range(3, 10))
JUNYI_URL = "https://huggingface.co/datasets/Lucy9999/junyi2015/resolve/33fbc47196bbc0d8aa02818e0618cf1d977fbee0/junyi_ProblemLog_original.csv"
JUNYI_BYTES = 2668566436
JUNYI_HASH = "a7c99ede1f9b19648fdcd953b6ca0b0282bd31f2f913bd9d26b23aa9fcb36a25"


def check_next(folder, download=False):
    path = folder / "ednet_next.parquet"
    if not path.exists() and download:
        folder.mkdir(exist_ok=True, parents=True)
        with urlopen(NEXT_URL, timeout=300) as source:
            data = source.read(170953952)
        if hashlib.sha256(data).hexdigest() != NEXT_HASH:
            raise ValueError("Invalid second EdNet shard")
        with path.open("xb") as f:
            f.write(data)
    with path.open("rb") as f:
        digest = hashlib.sha256()
        while block := f.read(4 * 1024**2):
            digest.update(block)
        if digest.hexdigest() != NEXT_HASH:
            raise ValueError("Invalid second EdNet shard")
    return path


def check_junyi(folder, download=False):
    """Pinned complete file. A prefix of this shuffled data would omit learners' answers."""
    path = folder / "junyi.csv"
    if not path.exists() and download:
        folder.mkdir(exist_ok=True, parents=True)
        partial = folder / "junyi.csv.part"
        block = 48 * 1024**2
        with partial.open("ab") as out:
            for start in range(out.tell(), JUNYI_BYTES, block):
                end = min(start + block, JUNYI_BYTES) - 1
                request = Request(JUNYI_URL, headers={"Range": f"bytes={start}-{end}"})
                expected = f"bytes {start}-{end}/{JUNYI_BYTES}"
                with urlopen(request, timeout=180) as response:
                    if response.status != 206 or response.headers.get("Content-Range") != expected:
                        raise ValueError("Unexpected byte range for Junyi")
                    data = response.read(block + 1)
                if len(data) != end - start + 1:
                    raise ValueError("Incomplete Junyi block, rerun to resume")
                out.write(data)
                out.flush()
    else:
        partial = path
    digest = hashlib.sha256()
    with partial.open("rb") as file:
        while chunk := file.read(4 * 1024**2):
            digest.update(chunk)
    if digest.hexdigest() != JUNYI_HASH:
        raise ValueError(f"Unexpected Junyi snapshot in {partial}")
    if path != partial:
        if path.exists():
            raise FileExistsError(path)
        partial.rename(path)
    return path


def junyi_member(user, bucket=0):
    code = hashlib.sha256(f"knowtrace/junyi-2026/{user}".encode()).digest()
    return int.from_bytes(code[:8], "big") % 10 == bucket


def junyi(folder, bucket=0):
    columns = ["user_id", "exercise", "time_done", "problem_number", "correct"]
    keep = {}
    parts = []
    with pd.read_csv(check_junyi(folder), usecols=columns, chunksize=400_000) as chunks:
        for part in chunks:
            for uid in part.user_id.unique():
                if uid not in keep:
                    keep[uid] = junyi_member(uid, bucket)
            parts.append(part.loc[part.user_id.map(keep)].copy())
    selected = pd.concat(parts, ignore_index=True)
    raw = len(selected)
    duplicate = selected.duplicated(["user_id", "exercise", "time_done"], keep=False)
    duplicate |= selected.duplicated(["user_id", "exercise", "problem_number"], keep=False)
    df = selected[~duplicate].dropna(subset=columns).copy()
    if not df.correct.isin([True, False]).all() or not pd.api.types.is_integer_dtype(df.time_done):
        raise ValueError("Unexpected Junyi grading or timestamps")
    df["item"] = df.exercise
    return raw, stream_table(
        df.rename(
            columns={
                "user_id": "user",
                "exercise": "skill",
                "correct": "outcome",
                "time_done": "time",
            }
        )
    )


def source(name, old, extra):
    ednet_buckets = {"ednet_before": (0, 1, 2), "ednet_b": (3, 4, 5), "ednet_c": (6, 7, 8, 9)}
    if name in ednet_buckets:
        return ednet_streams(
            check_next(extra), checked(extra, "edquestions.parquet"), ednet_buckets[name]
        )
    buckets = {"junyi": 0, "junyi_train": 1, "junyi_before": 2, "junyi_b": 3, "junyi_c": 4}
    if name in buckets:
        return junyi(extra, buckets[name])
    if name in (*TRAIN, *VALID, *FRESH):
        if name.startswith("ed"):
            return ednet(extra, int(name[2:]))
        key, split = name.split("_")
        users = public(old, key)[split]
        return sum(map(len, users.values())), (
            (uid, [[row] for row in answers]) for uid, answers in users.items()
        )
    if name in (*REFERENCE, "as", "ct", "eedi_day"):
        return dataset(name, old, extra)
    raise ValueError(f"Unknown source {name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Verify or fetch extra EdNet and Junyi snapshots for academic replication"
    )
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    print(check_junyi(args.folder, download=True), "verified")
    print(check_next(args.folder, download=True), "verified")
