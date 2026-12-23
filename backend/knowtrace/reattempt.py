"""Recoverable mistakes from the last formal answer to each logical question."""


def queue(db, course, learner, blind):
    """Use the current approved version. Never return an answer key in a preview."""
    return db.execute(
        """WITH attempts AS (
            SELECT prev.question_id,a.is_correct,a.answered_at,
                ROW_NUMBER() OVER (
                    PARTITION BY prev.question_id ORDER BY a.answered_at DESC,a.rowid DESC
                ) AS recent,
                SUM(1-a.is_correct) OVER (PARTITION BY prev.question_id) AS errors
            FROM quiz_sessions s
            JOIN quiz_items i ON i.session_id=s.id
            JOIN answer_records a ON a.quiz_item_id=i.id
            JOIN question_versions prev ON prev.id=i.question_version_id
            WHERE s.user_id=? AND s.course_id=? AND COALESCE(i.selection_reason,'')<>?
                AND prev.question_type<>'short_answer'
        )
        SELECT v.id AS version_id, v.question_id, k.id AS knowledge_point_id,
            k.canonical_name AS name, a.errors
        FROM attempts a JOIN questions q ON q.id=a.question_id
        JOIN question_versions v ON v.question_id=q.id
        JOIN question_knowledge_points link ON link.question_version_id=v.id AND link.is_primary=1
        JOIN knowledge_points k ON k.id=link.knowledge_point_id
        WHERE a.recent=1 AND a.is_correct=0
            AND q.course_id=? AND k.course_id=q.course_id
            AND q.archived_at IS NULL AND k.archived_at IS NULL
            AND k.review_status='approved' AND v.review_status='approved'
            AND v.question_type<>'short_answer'
            AND v.version_no=(SELECT MAX(version_no) FROM question_versions WHERE question_id=q.id)
        ORDER BY a.errors DESC,a.answered_at DESC,q.id""",
        (learner, course, blind, course),
    ).fetchall()


def summary(rows):
    topics = {}
    for row in rows:
        k = row["knowledge_point_id"]
        topic = topics.setdefault(k, {"id": k, "name": row["name"], "count": 0, "repeated": 0})
        topic["count"] += 1
        topic["repeated"] += int(row["errors"] > 1)
    return {"available": len(rows), "topics": list(topics.values())}
