"""Course-local, auditable feedback from formal objective answers only."""

from collections import Counter, defaultdict
from statistics import median

from .forecast_log import analyze
from .mastery_evidence import MIN_UNIQUE_QUESTIONS
from .predictor import VERSION, forecast


def summarize(rows):
    days = defaultdict(list)
    levels = defaultdict(list)
    mistakes = Counter()
    recent = {}
    durations = []
    for row in rows:
        days[row["answered_at"][:10]].append(row["is_correct"])
        levels[row["difficulty"]].append(row)
        if row["elapsed_ms"] is not None:
            durations.append(row["elapsed_ms"])
        if not row["is_correct"]:
            mistakes[row["question_id"]] += 1
        recent[row["question_id"]] = row
    by_level = []
    for level in range(1, 4):
        group = levels[level]
        by_level.append(
            {
                "difficulty": level,
                "n": len(group),
                "correct": sum(r["is_correct"] for r in group),
                "ms": sum(r["elapsed_ms"] or 0 for r in group),
            }
        )
    unresolved = Counter(
        r["primary_knowledge_point_id"] for r in recent.values() if not r["is_correct"]
    )
    skills = []
    for label in ("recall", "application", "reasoning", None):
        group = [r for r in rows if r["skill"] == label]
        skills.append(
            {
                "skill": label,
                "n": len(group),
                "correct": sum(r["is_correct"] for r in group),
                "unique": len({r["question_id"] for r in group}),
            }
        )
    return {
        "skills": skills,
        "days": len(days),
        "timed": len(durations),
        "ms": sum(durations),
        "median_ms": median(durations) if durations else None,
        "levels": by_level,
        "repeat_errors": sum(n > 1 for n in mistakes.values()),
        "recovered": sum(bool(recent[q]["is_correct"]) for q in mistakes),
        "unresolved": sum(unresolved.values()),
        "trend": [
            {"date": day, "n": len(vals), "correct": sum(vals)}
            for day, vals in list(days.items())[-14:]
        ],
    }, unresolved


def review_order(approved, errors, counts, parents):
    """Return the priority list and at most six prerequisite-first (step, child) pairs."""

    def priority(k):
        p = approved[k]
        prob = p["display_mastery"]
        return (
            -errors[k],
            0 if prob is not None and prob < 0.6 else 1,
            0 if counts[k] else 1,
            p["observations"] or 0,
            prob if prob is not None else 1,
            p["canonical_name"],
            k,
        )

    ordered = sorted(approved, key=priority)
    path = []
    visited = set()
    # Iterative post-order keeps required prerequisites before each target.
    for root in ordered:
        if len(path) >= 6:
            break
        stack = [(root, None, False)]
        while stack and len(path) < 6:
            k, child, done = stack.pop()
            if not done:
                if k in visited:
                    continue
                visited.add(k)
                stack.append((k, child, True))
                for parent in sorted(parents[k], key=priority, reverse=True):
                    stack.append((parent, k, False))
                continue
            path.append((k, child))
    return ordered, path


def learning_insights(db, course, user, blind, model, points, candidates, bkt):
    rows = db.execute(
        """SELECT i.primary_knowledge_point_id,v.question_id,v.difficulty,
        tag.skill,a.elapsed_ms,a.answered_at,a.is_correct,e.p_before,e.parameters_json,
        f.p_fixed,f.p_history,f.p_pooled,f.p_v2,c.selected_model,c.policy,c.basis_json
        FROM quiz_sessions s JOIN quiz_items i ON s.id=i.session_id
        JOIN question_versions v ON i.question_version_id=v.id
        JOIN answer_records a ON a.quiz_item_id=i.id
        LEFT JOIN question_skills tag ON tag.version_id=v.id
        LEFT JOIN mastery_events e ON e.answer_record_id=a.id
          AND e.knowledge_point_id=i.primary_knowledge_point_id AND e.user_id=? AND e.model_key=?
        LEFT JOIN response_forecasts f ON f.answer_record_id=e.answer_record_id AND f.version=?
        LEFT JOIN forecast_choices c ON c.answer_record_id=f.answer_record_id AND c.version=f.version
        WHERE s.course_id=? AND s.user_id=? AND COALESCE(i.selection_reason,'')<>?
        AND v.question_type<>'short_answer' ORDER BY a.answered_at,a.rowid""",
        (user, model, VERSION, course, user, blind),
    ).fetchall()
    behavior, errors = summarize(rows)
    scores, live = analyze([r for r in rows if r["p_before"] is not None])
    approved = {p["knowledge_point_id"]: p for p in points if p["review_status"] == "approved"}
    counts = Counter(r["knowledge_point_id"] for r in candidates)
    parents = defaultdict(list)
    for source, target in db.execute(
        """SELECT r.source_kp_id,r.target_kp_id
        FROM knowledge_relations r JOIN knowledge_points t ON t.id=r.target_kp_id
        WHERE t.course_id=? AND r.review_status='approved'
        AND r.relation_type='prerequisite_required' ORDER BY 1,2""",
        (course,),
    ):
        if source in approved and target in approved:
            parents[target].append(source)

    ordered, steps = review_order(approved, errors, counts, parents)
    path = []
    for k, child in steps:
        p = approved[k]
        prob = p["display_mastery"]
        reason = (
            f"「{approved[child]['canonical_name']}」的必要前置"
            if child
            else f"{errors[k]} 道题最近一次仍答错"
            if errors[k]
            else "实验掌握度偏低，建议巩固"
            if prob is not None and prob < 0.6
            else "补充诊断证据"
            if prob is None
            else "间隔复习"
        )
        source = db.execute(
            """SELECT d.id AS document_id,d.media_type,d.original_filename AS filename,c.page_start AS page,
            substr(coalesce(nullif(s.evidence_note,''),c.content_text),1,320) AS excerpt
            FROM knowledge_point_sources s JOIN document_chunks c ON c.id=s.chunk_id
            JOIN documents d ON d.id=c.document_id WHERE s.knowledge_point_id=?
            AND d.course_id=? AND d.status='ready' ORDER BY d.id,c.page_start,c.id LIMIT 1""",
            (k, course),
        ).fetchone()
        selected = probability = weight = None
        if prob is not None:
            # Match the next submission even if the stored v1 state was migrated.
            _, _, decision = live.preview(k, forecast(prob, bkt.p_guess, bkt.p_slip))
            selected = decision["model"]
            probability = decision["probability"]
            weight = decision["weight"]
        path.append(
            {
                "id": k,
                "name": p["canonical_name"],
                "reason": reason,
                "available": counts[k],
                "source": dict(source) if source else None,
                "prediction": round(probability, 4) if probability is not None else None,
                "prediction_model": selected,
                "prediction_weight": weight,
            }
        )
    gaps = [k for k in ordered if counts[k] < MIN_UNIQUE_QUESTIONS]
    return {
        "behavior": behavior,
        "scores": scores,
        "path": path,
        "coverage": {
            "eligible": len(candidates),
            "by_point": dict(counts),
            "covered": len(counts),
            "ready": len(approved) - len(gaps),
            "minimum": MIN_UNIQUE_QUESTIONS,
            "gaps": [
                {"id": k, "name": approved[k]["canonical_name"], "available": counts[k]}
                for k in gaps[:12]
            ],
        },
    }
