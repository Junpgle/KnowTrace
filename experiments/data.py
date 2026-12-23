"""Prepare deterministic user-disjoint streams. Input files stay outside git."""

import hashlib
import sqlite3
from collections import defaultdict
from pathlib import Path

import pandas as pd

CHECKSUM = {
    "as": "f22e3fb7872c1784ce93b0f9ebabbe0cbcac4f896fd8b4a11667b9715d77dbdc",
    "ct": "161e598a609ecdf829938f8453c15da445ca0c65558367e95ac9f412929b9e55",
}


def split(name, user):
    key = f"knowtrace-2026/{name}/{user}".encode()
    bucket = int.from_bytes(hashlib.sha256(key).digest()[:8], "big") % 10
    return "train" if bucket < 6 else "valid" if bucket < 8 else "test"


def public(folder, name):
    file = Path(folder) / (name + ".csv")
    if hashlib.sha256(file.read_bytes()).hexdigest() != CHECKSUM[name]:
        raise ValueError(f"Unexpected snapshot: {file}")
    if name == "as":
        cols = ["user_id", "order_id", "skill_id", "correct", "original"]
        frame = pd.read_csv(file, encoding="latin1", usecols=cols)
        # A single action can appear once per labelled skill. Exclude all such rows
        # BEFORE filtering missing skills so a second label cannot reveal the outcome.
        frame = frame[
            ~frame.duplicated(["user_id", "order_id"], keep=False)
            & frame.skill_id.notna()
            & (frame.original == 1)
        ].copy()
        frame["skill_id"] = frame.skill_id.astype(int)
        order = ["user_id", "order_id"]
    else:
        cols = ["Anon Student Id", "Row", "KC(Default)", "Correct First Attempt", "Step End Time"]
        frame = pd.read_csv(file, encoding="latin1", usecols=cols)
        frame = frame.dropna(subset=cols)
        order = ["Anon Student Id", "Step End Time", "Row"]
    streams = {k: defaultdict(list) for k in ["train", "valid", "test"]}
    for u, _, k, y in frame.sort_values(order)[cols[:4]].itertuples(index=False, name=None):
        if y not in (0, 1):
            raise ValueError("Non-binary outcome")
        streams[split(name, u)][u].append((k, int(y)))
    return streams


def personal(path):
    from contextlib import closing

    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("""SELECT s.course_id,e.knowledge_point_id,a.is_correct
            FROM mastery_events e JOIN answer_records a ON a.id=e.answer_record_id
            JOIN quiz_items i ON i.id=a.quiz_item_id JOIN quiz_sessions s ON s.id=i.session_id
            WHERE e.user_id='local' AND s.user_id=e.user_id AND e.model_key='bkt_v1'
            AND coalesce(i.selection_reason,'')<>'blind_pending_v1'
            ORDER BY a.answered_at,a.rowid""").fetchall()
    by_course = defaultdict(list)
    for course, skill, y in rows:
        by_course[course].append((skill, y))
    return by_course
