"""Download only the two checksum-pinned public pyBKT examples."""

import argparse
import hashlib
from pathlib import Path
from urllib.request import urlopen

from .data import CHECKSUM

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    folder = parser.parse_args().folder
    folder.mkdir(parents=True, exist_ok=True)
    for name, expected in CHECKSUM.items():
        path = folder / (name + ".csv")
        if path.exists():
            content = path.read_bytes()
        else:
            url = (
                "https://raw.githubusercontent.com/CAHLR/pyBKT-examples/master/data/"
                + name
                + ".csv"
            )
            with urlopen(url, timeout=180) as response:
                content = response.read(100_000_000)
        if hashlib.sha256(content).hexdigest() != expected:
            raise SystemExit(f"Unexpected snapshot for {name}. No files overwritten.")
        if not path.exists():
            path.write_bytes(content)
        print(path, "verified")
