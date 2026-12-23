"""Offline appendix. Only published aggregates and a fresh synthetic demo enter the HTML."""

import json
import sys
import tempfile
from pathlib import Path

from demo_course import build, simulate, simulate_selection
from knowtrace.db import connect
from knowtrace.selector import MODELS, Selector


def demo_traces():
    output = {}
    with tempfile.TemporaryDirectory() as root:
        db = build(Path(root) / "demo")
        simulate(db)
        simulate_selection(db, legacy=True)
        with connect(db) as c:
            for course in ("demo", "structures"):
                rows = c.execute(
                    """SELECT a.is_correct,f.*,d.selected_model,d.basis_json
                    FROM forecast_choices d JOIN response_forecasts f USING(answer_record_id,version)
                    JOIN answer_records a ON a.id=f.answer_record_id
                    JOIN quiz_items i ON i.id=a.quiz_item_id
                    JOIN quiz_sessions s ON s.id=i.session_id
                    WHERE s.course_id=? ORDER BY a.answered_at,a.rowid""",
                    (course,),
                )
                selector = Selector()
                steps = [selector.decision()]
                for row in rows:
                    # Reproduce the historical first stage, including on new simulated archives.
                    basis = json.loads(row["basis_json"])
                    if (
                        basis.get("proposal", row["selected_model"]) != selector.pick()
                        or row["history_size"] != selector.n
                    ):
                        raise ValueError("Archived simulated choice and prefix replay disagree")
                    if basis["criteria"] != steps[-1]["criteria"]:
                        raise ValueError("Simulated selection criteria changed")
                    selector.observe({m: row["p_" + m] for m in MODELS}, row["is_correct"])
                    steps.append(selector.decision())
                output[course] = steps
    return output


def render(folder):
    data = json.loads((folder / "selection.json").read_text(encoding="utf-8"))
    if set(data["datasets"]) != {"as", "ct"}:
        raise ValueError("Generate the public run without --db before publishing the appendix.")
    data["demo"] = demo_traces()
    template = Path(__file__).with_name("selection_template.html").read_text(encoding="utf-8")
    safe = json.dumps(data, allow_nan=False).replace("<", r"\u003c")
    (folder / "selection.html").write_text(template.replace("/*DATA*/null", safe), encoding="utf-8")


if __name__ == "__main__":
    render(Path(sys.argv[1]))
