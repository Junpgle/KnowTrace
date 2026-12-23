"""Append strictly past practice summaries to the original frozen switch rows.

Run as a module with PYTHONPATH=backend. The four paths are the two raw
data directories, the v3 numeric cache and a separate working directory.
To include the sealed sources, also pass --reserve and --only for those names.
All cached matrices are local, temporary and never read by the application.
"""

import argparse
from hashlib import sha256
from pathlib import Path

import numpy as np
from knowtrace import practice

from . import reserve_data
from .equal_data import source
from .equal_replay import SOURCES, cluster, fingerprint, read
from .risk_data import checked, ednet_streams


def schema():
    history = practice.PracticeHistory()
    history.observe_batch([(1, 0)])
    return tuple(history.features(1, 0.5, 0.6))


PRACTICE_KEYS = schema()


def version():
    digest = sha256(reserve_data.version().encode())
    for path in (__file__, practice.__file__):
        digest.update(Path(path).read_bytes())
    return digest.hexdigest()


def histories(data, streams, name):
    """Join by the same pseudonym and feedback position, independent of labels."""
    rows, pairs = data["items"], data["pairs"]
    result = np.empty((len(rows), len(PRACTICE_KEYS)))
    lookup = {int(user): i for i, user in enumerate(data["user"])}
    counts = pairs[:, 5].astype(int)
    ends = counts.cumsum()
    if len(lookup) != len(pairs) or counts.sum() != len(rows):
        raise ValueError("Inconsistent practice histories")
    for uid, batches in streams:
        group = lookup.pop(cluster(name, uid))
        stop = ends[group]
        i = stop - counts[group]
        if i == stop:
            continue
        history = practice.PracticeHistory()
        for batch in batches:
            prefix = history.course.n
            while i < stop and rows[i, 1] == prefix:
                row = rows[i]
                if row[0] != group or row[2] != len(batch) or not 0 <= row[3] < len(batch):
                    raise ValueError("Mismatched feedback batch")
                skill, label = batch[int(row[3])]
                values = history.features(skill, row[5], row[6])
                # These checks validate alignment. Neither the label nor the
                # final length of this history is a feature of any forecast.
                if (
                    label != row[8]
                    or tuple(values) != PRACTICE_KEYS
                    or values["trace_correct"] + values["trace_missed"] != row[11]
                    or abs((history.course.hits + 1) / (prefix + 2) - row[10]) > 1e-12
                ):
                    raise ValueError("Mismatched pre-response state")
                result[i] = tuple(values.values())
                i += 1
            if i == stop:
                break
            history.observe_batch(batch)
        if i != stop:
            raise ValueError("Incomplete feedback history")
    if lookup or not np.isfinite(result).all():
        raise ValueError("Missing or invalid practice features")
    return result


def part(cache, reserve, name):
    if name in SOURCES:
        return read(cache, name)
    if reserve is None or name not in reserve_data.NAMES:
        raise ValueError("A separate reserve cache is required for this partition")
    return reserve_data.read_reserve(reserve, name)


def raw_source(old, extra, name):
    if name in reserve_data.EDNET:
        return ednet_streams(
            reserve_data.snapshot(extra, False),
            checked(extra, "edquestions.parquet"),
            reserve_data.EDNET[name],
        )
    if name in reserve_data.JUNYI:
        return reserve_data.junyi(extra, reserve_data.JUNYI[name])
    return source(name, old, extra)


def read_features(folder, name, rows):
    if name not in (*SOURCES, *reserve_data.NAMES):
        raise ValueError("Unknown partition")
    with np.load(folder / (name + ".npz"), allow_pickle=False) as f:
        if (
            str(f["version"]) != version()
            or str(f["name"]) != name
            or str(f["base"]) != fingerprint()
            or str(f["alignment"]) != sha256(rows.tobytes()).hexdigest()
            or tuple(f["names"].tolist()) != PRACTICE_KEYS
        ):
            raise ValueError(f"Stale practice features for {name}")
        x = f["x"]
    if x.shape != (len(rows), len(PRACTICE_KEYS)) or not np.isfinite(x).all():
        raise ValueError("Invalid practice matrix")
    return x


def prepare(old, extra, cache, folder, names, reserve=None):
    folder.mkdir(exist_ok=True, parents=True)
    if folder.resolve() in {p.resolve() for p in (cache, reserve) if p is not None}:
        raise ValueError("Choose a new directory for the practice cache")
    for name in names:
        data = part(cache, reserve, name)
        rows = data["items"]
        path = folder / (name + ".npz")
        if path.exists():
            x = read_features(folder, name, rows)
        else:
            raw, streams = raw_source(old, extra, name)
            if int(data["raw"]) != raw:
                raise ValueError("The raw snapshot has changed")
            x = histories(data, streams, name)
            temp = path.with_suffix(".part")
            with temp.open("wb") as out:
                np.savez(
                    out,
                    version=version(),
                    name=name,
                    base=fingerprint(),
                    alignment=sha256(rows.tobytes()).hexdigest(),
                    names=PRACTICE_KEYS,
                    x=x,
                )
            temp.replace(path)
        print(name, len(x), flush=True)
        del data, rows, x


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("old", "extra", "cache", "folder"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--reserve", type=Path)
    parser.add_argument("--only", nargs="+", choices=(*SOURCES, *reserve_data.NAMES))
    args = parser.parse_args()
    prepare(args.old, args.extra, args.cache, args.folder, args.only or SOURCES, args.reserve)
