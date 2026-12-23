"""Build held-out student histories without scoring or fitting new policies."""

import argparse
import hashlib
from pathlib import Path
from urllib.request import urlopen

import numpy as np

from .equal_data import junyi
from .equal_replay import fingerprint, replay
from .risk_data import checked, ednet_streams

EDNET = {"ednet_r1": (0, 1, 2), "ednet_r2": (3, 4, 5), "ednet_r3": (6, 7, 8, 9)}
JUNYI = {f"junyi_r{i}": i for i in range(5, 10)}
NAMES = (*EDNET, *JUNYI)
URL = "https://huggingface.co/datasets/mgor/EDNet/resolve/2e0fb7f2f0dbcb8cd62a29bb30d9e89ec943a145/kt1/train-00002-of-00011.parquet"
DIGEST = "5aa2a171813f5361e0dbd757affaf5cbb69fe194e84b8d5a9bca42f927f7ad86"


def snapshot(folder, download):
    file = folder / "ednet_third.parquet"
    if download and not file.exists():
        with urlopen(URL, timeout=360) as stream:
            raw = stream.read(170874138)
        if hashlib.sha256(raw).hexdigest() != DIGEST:
            raise ValueError("Unexpected third EdNet snapshot")
        with file.open("xb") as f:
            f.write(raw)
    if hashlib.sha256(file.read_bytes()).hexdigest() != DIGEST:
        raise ValueError("Invalid third EdNet snapshot")
    return file


def version():
    return hashlib.sha256(
        (fingerprint() + Path(__file__).read_text(encoding="utf-8")).encode()
    ).hexdigest()


def read_reserve(cache, name):
    if name not in NAMES:
        raise ValueError("Unknown partition")
    with np.load(cache / f"{name}.npz", allow_pickle=False) as table:
        if str(table["version"]) != version() or str(table["name"]) != name:
            raise ValueError("Stale or mismatched held-out features")
        return {k: table[k] for k in ("user", "pairs", "items", "x", "raw")}


def prepare(extra, cache, names, download=False):
    cache.mkdir(parents=True, exist_ok=True)
    for name in names:
        path = cache / f"{name}.npz"
        if path.exists():
            data = read_reserve(cache, name)
        else:
            if name in EDNET:
                raw, streams = ednet_streams(
                    snapshot(extra, download), checked(extra, "edquestions.parquet"), EDNET[name]
                )
            else:
                raw, streams = junyi(extra, JUNYI[name])
            data = replay(streams, name, raw)
            tmp = path.with_suffix(".part")
            with tmp.open("wb") as f:
                np.savez(f, name=name, version=version(), **data)
            tmp.replace(path)
        print(name, int(data["pairs"][:, 0].sum()), len(data["user"]), flush=True)
        del data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("extra", type=Path)
    parser.add_argument("cache", type=Path)
    parser.add_argument(
        "--download", action="store_true", help="Download the third EdNet shard if missing"
    )
    parser.add_argument("--only", choices=NAMES, nargs="+")
    args = parser.parse_args()
    prepare(args.extra, args.cache, args.only or NAMES, args.download)
