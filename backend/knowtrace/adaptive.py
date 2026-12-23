"""Choose one item per response. All writes share the answer transaction."""

import json
from collections import Counter
from uuid import uuid4


def choose(rows, previous=None, prerequisites=(), visits=None):
    if not previous:
        return rows[0], "起始诊断 · 按历史证据、题目新颖度和难度排序"
    correct = previous["is_correct"]
    target = max(1, min(3, previous["difficulty"] + (1 if correct else -1)))
    concept = previous["primary_knowledge_point_id"]

    def key(row):
        kp = row["knowledge_point_id"]
        # Prefer an unseen follow-up over a recently practised item. Stable ties
        # retain the evidence-based ordering produced by the eligibility query.
        # After two observations, break ties in favour of under-covered
        # concepts. Focused sessions have just one concept and are unchanged.
        saturated = visits is not None and visits.get(kp, 0) >= 2
        return (
            bool(row["attempts"]),
            abs(row["difficulty"] - target),
            saturated,
            0 if kp == concept else 1 if kp in prerequisites else 2,
        )

    row = min(rows, key=key)
    relation = (
        "同一知识点"
        if row["knowledge_point_id"] == concept
        else "回顾必要前置知识"
        if row["knowledge_point_id"] in prerequisites
        else "切换知识点"
    )
    reason = f"上题{'答对' if correct else '答错'} · 目标难度 {target} · {relation}"
    return row, reason


def add_item(db, session_id, position, row, reason):
    db.execute(
        """INSERT INTO quiz_items(id,session_id,question_version_id,
        primary_knowledge_point_id,position,selection_reason) VALUES (?,?,?,?,?,?)""",
        (str(uuid4()), session_id, row["version_id"], row["knowledge_point_id"], position, reason),
    )


def advance(db, session_id, course_id, eligible):
    plan = db.execute("SELECT * FROM adaptive_plans WHERE session_id=?", (session_id,)).fetchone()
    if not plan:
        return False
    history = db.execute(
        """SELECT v.question_id,v.difficulty,i.primary_knowledge_point_id,a.is_correct
        FROM quiz_items i JOIN question_versions v ON i.question_version_id=v.id
        JOIN answer_records a ON a.quiz_item_id=i.id WHERE i.session_id=? ORDER BY i.position""",
        (session_id,),
    ).fetchall()
    if len(history) >= plan["requested"]:
        return False
    seen = {r["question_id"] for r in history}
    rows = eligible(
        db,
        course_id,
        "adaptive",
        "approved",
        json.loads(plan["types_json"]),
        plan["unanswered_only"],
    )
    rows = [
        r
        for r in rows
        if r["question_id"] not in seen
        and (not plan["focus_id"] or r["knowledge_point_id"] == plan["focus_id"])
    ]
    if not rows:  # The pool may have changed while the session was paused.
        return False
    last = history[-1]
    parents = set()
    if not last["is_correct"]:
        parents = {
            r[0]
            for r in db.execute(
                """SELECT source_kp_id FROM knowledge_relations
            WHERE target_kp_id=? AND relation_type='prerequisite_required'
            AND review_status='approved'""",
                (last["primary_knowledge_point_id"],),
            )
        }
    visits = Counter(r["primary_knowledge_point_id"] for r in history)
    row, reason = choose(rows, last, parents, visits)
    add_item(db, session_id, len(history) + 1, row, reason)
    return True
