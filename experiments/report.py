"""Render an offline, printable report from aggregate results. No network assets."""

import json
import sys
from pathlib import Path


def render(folder):
    data = json.loads((folder / "results.json").read_text())
    template = Path(__file__).with_name("template.html").read_text()
    safe = json.dumps(data, allow_nan=False).replace("<", r"\u003c")
    (folder / "report.html").write_text(template.replace("/*DATA*/null", safe), encoding="utf-8")


if __name__ == "__main__":
    render(Path(sys.argv[1]))
