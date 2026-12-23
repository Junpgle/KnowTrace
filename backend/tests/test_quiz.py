"""End-to-end tests of quiz records, BKT, and published question versions."""
import json
import fitz
import pytest
from fastapi.testclient import TestClient
from knowtrace.main import create_app
from knowtrace.db import connect

QUOTE = "The source sends a signal to the transmission system"


class FakeAI:
    text_model = "mock"
    vision_model = ""

    def extract(self, pages):
        return json.dumps({"items": [{"name": "Source system", "summary": "Source sends a signal.",
            "quote": QUOTE, "page": 1, "difficulty": 2}]})

    def generate_questions(self, *, knowledge_name, knowledge_summary, sources, count, question_types):
        src = sources[0]["id"]
        return json.dumps({"items": [
            {"question_type": "single_choice", "stem": "Which component sends the signal to the network?",
             "options": {"A":"Source", "B":"Receiver", "C":"Monitor", "D":"Printer"},
             "correct_answer":"A", "explanation":"The source sends the signal.",
             "difficulty":1,"source_chunk_id":src,"quote":QUOTE},
            {"question_type":"true_false", "stem":"The source sends a signal to the transmission system.",
             "options":{},"correct_answer":True,"explanation":"Source sends the signal.",
             "difficulty":1,"source_chunk_id":src,"quote":QUOTE}]})


@pytest.fixture
def env(tmp_path):
    db = tmp_path / "test.sqlite3"
    with TestClient(create_app(db_path=db, storage_dir=tmp_path / "uploads", ai_provider=FakeAI())) as http:
        yield http, db


def seed(http):
    course = http.post("/api/courses", json={"title":"Networks"}).json()["id"]
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((25,60), QUOTE)
    page.insert_text((25,100), "Transmission and reception of signals are important in communication.")
    upload = http.post(f"/api/courses/{course}/documents",files={"file":("notes.pdf",pdf.tobytes(),"application/pdf")})
    assert upload.status_code == 201
    did = upload.json()["id"]
    extracted = http.post(f"/api/documents/{did}/extract-knowledge",json={"page_start":1})
    assert extracted.status_code == 200,extracted.text
    kp = extracted.json()["created_ids"][0]
    assert http.post(f"/api/knowledge-points/{kp}/generate-questions",json={}).status_code == 409
    http.post(f"/api/knowledge-points/{kp}/review",json={"decision":"approved"})
    generated = http.post(f"/api/knowledge-points/{kp}/generate-questions",json={"count":2})
    assert generated.status_code == 200,generated.text
    versions = generated.json()["question_version_ids"]
    assert len(versions) == 2
    return course,kp,versions


def approve(http,versions):
    for vid in versions:
        assert http.post(f"/api/question-versions/{vid}/review",json={"decision":"approved"}).status_code == 200


def test_quiz_answer_and_bkt_report(env):
    http,db = env
    course,kp,versions = seed(http)
    assert http.post(f"/api/courses/{course}/quiz-sessions",json={"count":1}).status_code == 409
    approve(http,versions)
    started = http.post(f"/api/courses/{course}/quiz-sessions",json={"count":2})
    assert started.status_code == 201,started.text
    session = started.json()
    assert session["status"] == "active" and session["answered"] == 0
    assert len(session["items"]) == 2
    for item in session["items"]:
        assert "result" not in item and "correct_answer" not in item and "explanation" not in item
    single = next(i for i in session["items"] if i["question_type"] == "single_choice")
    boolean = next(i for i in session["items"] if i["question_type"] == "true_false")
    assert http.post(f"/api/quiz-items/{single['quiz_item_id']}/answer",json={
        "client_request_id":"bad-type", "response":True}).status_code == 422
    correct = http.post(f"/api/quiz-items/{single['quiz_item_id']}/answer",json={
        "client_request_id":"first-answer-111", "response":"A", "elapsed_ms":1200})
    assert correct.status_code == 200,correct.text
    assert correct.json()["is_correct"] and correct.json()["mastery"]["before"] == pytest.approx(.2)
    assert correct.json()["mastery"]["after"] > .2
    replay = http.post(f"/api/quiz-items/{single['quiz_item_id']}/answer",json={
        "client_request_id":"first-answer-111", "response":"A"})
    assert replay.status_code == 200 and replay.json()["answer_id"] == correct.json()["answer_id"]
    assert http.post(f"/api/quiz-items/{single['quiz_item_id']}/answer",json={
        "client_request_id":"second-answer-111", "response":"B"}).status_code == 409
    wrong = http.post(f"/api/quiz-items/{boolean['quiz_item_id']}/answer",json={
        "client_request_id":"second-answer-222", "response":False})
    assert wrong.status_code == 200 and wrong.json()["is_correct"] is False
    assert wrong.json()["mastery"]["before"] == pytest.approx(correct.json()["mastery"]["after"])
    assert http.get(f"/api/quiz-sessions/{session['id']}").json()["status"] == "completed"
    report = http.get(f"/api/courses/{course}/learning-report").json()
    assert report["answered"] == 2 and report["correct"] == 1 and report["accuracy"] == .5
    point = next(x for x in report["knowledge_points"] if x["knowledge_point_id"] == kp)
    assert point["observations"] == 2 and point["accuracy"] == .5
    assert point["p_mastery"] == pytest.approx(wrong.json()["mastery"]["after"])
    with connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM answer_records").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM mastery_events").fetchone()[0] == 2


def test_latest_approval_controls_selection(env):
    http,_ = env
    course,kp,versions = seed(http)
    approve(http,versions)
    updated = http.post(f"/api/question-versions/{versions[0]}/revise",json={
        "stem":"Which component generates the outgoing signal?"})
    assert updated.status_code == 201
    v2 = updated.json()["id"]
    one = http.post(f"/api/courses/{course}/quiz-sessions",json={"count":1})
    assert one.status_code == 201
    assert one.json()["items"][0]["question_version_id"] == versions[1]
    assert http.post(f"/api/courses/{course}/quiz-sessions",json={"count":2}).status_code == 409
    http.post(f"/api/question-versions/{v2}/review",json={"decision":"approved"})
    assert http.post(f"/api/courses/{course}/quiz-sessions",json={"count":2}).status_code == 201
    http.patch(f"/api/knowledge-points/{kp}",json={"summary":"New explanation"})
    assert http.post(f"/api/courses/{course}/quiz-sessions",json={"count":1}).status_code == 409


def test_duplicate_keys_types_and_missing_resources(env):
    http,_ = env
    course,_,versions = seed(http)
    approve(http,versions)
    items = http.post(f"/api/courses/{course}/quiz-sessions",json={"count":2}).json()["items"]
    one = next(i for i in items if i["question_type"] == "single_choice")
    two = next(i for i in items if i["question_type"] == "true_false")
    url = f"/api/quiz-items/{one['quiz_item_id']}/answer"
    assert http.post(url,json={"client_request_id":"key-1111111","response":"B"}).status_code == 200
    assert http.post(url,json={"client_request_id":"key-1111111","response":"A"}).status_code == 409
    other = f"/api/quiz-items/{two['quiz_item_id']}/answer"
    assert http.post(other,json={"client_request_id":"key-1111111","response":True}).status_code == 409
    assert http.post(other,json={"client_request_id":"key-2222222","response":"true"}).status_code == 422
    assert http.post(other,json={"client_request_id":"key-2222222","response":True}).status_code == 200
    assert http.post(other,json={"client_request_id":"key-3333333","response":False}).status_code == 409
    assert http.get("/api/quiz-sessions/missing").status_code == 404
    assert http.post("/api/quiz-items/missing/answer",json={"client_request_id":"key-4444444","response":"A"}).status_code == 404
    assert http.get("/api/courses/missing/learning-report").status_code == 404
    # Adaptive is now a supported, single-concept diagnosis mode.
    adaptive=http.post(f"/api/courses/{course}/quiz-sessions",
                       json={"mode":"adaptive","count":1})
    assert adaptive.status_code == 201, adaptive.text
    assert adaptive.json()["mode"] == "adaptive"
    assert http.post(f"/api/courses/{course}/quiz-sessions",
                     json={"mode":"unsupported"}).status_code == 422
    assert http.post(f"/api/courses/{course}/quiz-sessions",json={"count":0}).status_code == 422


def test_persists_after_restart(tmp_path):
    db = tmp_path / "persistent.sqlite3"
    uploads = tmp_path / "uploads"
    with TestClient(create_app(db_path=db,storage_dir=uploads,ai_provider=FakeAI())) as http:
        first = http.post("/api/courses",json={"title":"Empty"}).json()["id"]
        assert http.get(f"/api/courses/{first}/learning-report").json()["accuracy"] is None
        assert http.post(f"/api/courses/{first}/quiz-sessions",json={"count":1}).status_code == 409
        course,_,versions = seed(http)
        approve(http,versions)
        session = http.post(f"/api/courses/{course}/quiz-sessions",json={"count":1}).json()
        item = session["items"][0]
        answer = "A" if item["question_type"] == "single_choice" else True
        submitted = http.post(f"/api/quiz-items/{item['quiz_item_id']}/answer",json={
            "client_request_id":"persisted-key", "response":answer})
        assert submitted.status_code == 200,submitted.text
        sid = session["id"]
    with TestClient(create_app(db_path=db,storage_dir=uploads,ai_provider=FakeAI())) as http:
        assert http.get(f"/api/quiz-sessions/{sid}").json()["status"] == "completed"
        report = http.get(f"/api/courses/{course}/learning-report").json()
        assert report["answered"] == 1 and report["knowledge_points"][0]["observations"] == 1

def test_pending_blind_trial_does_not_spoil_answers_or_change_mastery(env):
    http, db = env
    course, kp, versions = seed(http)  # generated candidates are pending
    assert http.post(f"/api/courses/{course}/quiz-sessions",
                     json={"count":1}).status_code == 409
    assert http.post(f"/api/courses/{course}/quiz-sessions",
                     json={"count":1,"mode":"adaptive","source":"pending"}).status_code == 422
    created = http.post(f"/api/courses/{course}/quiz-sessions",
                        json={"count":2,"source":"pending","mode":"normal"})
    assert created.status_code == 201, created.text
    quiz = created.json()
    assert quiz["blind_pending"] is True
    assert quiz["correct"] is None
    assert quiz["answered"] == 0
    assert len(quiz["items"]) == 2
    assert all(item["provisional"] and not item["answered"] for item in quiz["items"])
    assert all("correct_answer" not in item and "result" not in item
               for item in quiz["items"])
    first, second = quiz["items"]
    first_answer = http.post(f"/api/quiz-items/{first['quiz_item_id']}/answer",
       json={"client_request_id":"blind-first-1000","response":
             "A" if first["question_type"]=="single_choice" else True})
    assert first_answer.status_code == 200, first_answer.text
    assert http.post(f"/api/quiz-items/{first['quiz_item_id']}/tutor",
                     json={"question":"解释答案"}).status_code == 409
    info = http.get(f"/api/courses/{course}/learning-report").json()["insights"]
    assert info["behavior"]["days"] == info["scores"]["n"] == 0
    assert first_answer.json()["deferred"] is True
    assert "correct_answer" not in first_answer.json()
    assert "is_correct" not in first_answer.json()
    mid = http.get(f"/api/quiz-sessions/{quiz['id']}").json()
    assert mid["correct"] is None and mid["status"] == "active"
    assert mid["answered"] == 1
    assert mid["items"][0]["answered"]
    assert "result" not in mid["items"][0]
    assert mid["items"][0]["submitted_response"] == (
        "A" if first["question_type"]=="single_choice" else True)
    assert http.get(f"/api/courses/{course}/learning-report").json()["answered"] == 0
    with connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM mastery_events").fetchone()[0] == 0
    final = http.post(f"/api/quiz-items/{second['quiz_item_id']}/answer",
       json={"client_request_id":"blind-last-1000","response":
             "A" if second["question_type"]=="single_choice" else True})
    assert final.status_code == 200, final.text
    assert final.json()["diagnostic"] is False
    complete = http.get(f"/api/quiz-sessions/{quiz['id']}").json()
    assert complete["blind_pending"] and complete["status"] == "completed"
    assert complete["correct"] is not None
    assert all("correct_answer" in item["result"] for item in complete["items"])
    official = http.get(f"/api/courses/{course}/learning-report").json()
    assert official["answered"] == 0
    assert official["provisional_answers"] == 2
    with connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM mastery_events").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM mastery_states").fetchone()[0] == 0


def test_blind_trial_prefers_unattempted_candidates(env):
    http, _ = env
    course, _, versions = seed(http)
    first = http.post(f"/api/courses/{course}/quiz-sessions",
        json={"count":1,"source":"pending"}).json()["items"][0]
    response = "A" if first["question_type"] == "single_choice" else True
    submitted = http.post(f"/api/quiz-items/{first['quiz_item_id']}/answer",
        json={"client_request_id":"blind-novelty-101","response":response})
    assert submitted.status_code == 200, submitted.text
    second = http.post(f"/api/courses/{course}/quiz-sessions",
        json={"count":1,"source":"pending"}).json()["items"][0]
    assert second["question_version_id"] != first["question_version_id"]
    assert {first["question_version_id"],second["question_version_id"]} == set(versions)


def test_bkt_evidence_report_requires_independent_items(env):
    """The first correct answer is 57.65% under fixed v1 assumptions,
    but is not advertised as a measured course proficiency percentage."""
    http, _ = env
    course, kp, versions = seed(http)
    approve(http, versions)
    session = http.post(f"/api/courses/{course}/quiz-sessions",json={"count":2}).json()
    single = next(item for item in session["items"]
                  if item["question_type"] == "single_choice")
    response = http.post(f"/api/quiz-items/{single['quiz_item_id']}/answer",
        json={"client_request_id":"evidence-report-101","response":"A"})
    assert response.status_code == 200,response.text
    report = http.get(f"/api/courses/{course}/learning-report").json()
    summary = report["evidence_summary"]
    assert summary["approved_points"] == 1
    assert summary["observed_points"] == 1
    assert summary["repeated_evidence_points"] == 0
    assert summary["observation_coverage"] == 1
    point = next(x for x in report["knowledge_points"] if x["knowledge_point_id"] == kp)
    assert point["p_mastery"] == pytest.approx(.5764705882352941)
    assert point["display_mastery"] is None
    assert point["evidence_level"] == "limited"
    assert point["distinct_questions"] == 1
    assert point["practice_days"] == 1
    assert point["practice_sessions"] == 1


def test_same_question_repetition_not_counted_twice_in_bkt(env):
    """Repeated same-day recognition is practice, not independent BKT data."""
    http, db = env
    course, kp, versions = seed(http)
    approve(http, versions)
    for number in range(2):
        session = http.post(f"/api/courses/{course}/quiz-sessions", json={"count":2}).json()
        single = next(x for x in session["items"] if x["question_type"] == "single_choice")
        response = http.post(f"/api/quiz-items/{single['quiz_item_id']}/answer",json={
            "client_request_id":f"repeat-bkt-1{number:03d}", "response":"A"})
        assert response.status_code == 200,response.text
        assert (response.json()["mastery"] is not None) == (number == 0)
    with connect(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM mastery_events").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM answer_records").fetchone()[0] == 2
    report = http.get(f"/api/courses/{course}/learning-report").json()
    p = next(x for x in report["knowledge_points"] if x["knowledge_point_id"] == kp)
    assert p["observations"] == 1
    assert p["answered"] == 2
    assert p["distinct_questions"] == 1
    assert p["display_mastery"] is None


def test_revising_question_does_not_reset_repetition_guard(env):
    http, db = env
    course, kp, versions = seed(http)
    approve(http, versions)
    first = http.post(f"/api/courses/{course}/quiz-sessions",json={"count":2}).json()
    original = next(x for x in first["items"] if x["question_type"]=="single_choice")
    assert http.post(f"/api/quiz-items/{original['quiz_item_id']}/answer",json={
        "client_request_id":"rev-bkt-first","response":"A"}).status_code==200
    next_version = http.post(f"/api/question-versions/{versions[0]}/revise",
        json={"stem":"Which original component sends network signals?"})
    assert next_version.status_code == 201,next_version.text
    v2 = next_version.json()["id"]
    assert http.post(f"/api/question-versions/{v2}/review",
        json={"decision":"approved"}).status_code==200
    other = http.post(f"/api/courses/{course}/quiz-sessions",json={"count":2})
    assert other.status_code==201,other.text
    revised = next(x for x in other.json()["items"] if x["question_version_id"]==v2)
    result = http.post(f"/api/quiz-items/{revised['quiz_item_id']}/answer",json={
        "client_request_id":"rev-bkt-second","response":"A"})
    assert result.status_code == 200,result.text
    assert result.json()["mastery"] is None
    with connect(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM mastery_events").fetchone()[0]==1


def test_mastery_evidence_display_threshold_is_not_a_confidence_interval():
    from knowtrace.mastery_evidence import evidence_level,overview_stats
    assert evidence_level(observations=0,distinct_questions=0,practice_days=0)=="unobserved"
    assert evidence_level(observations=20,distinct_questions=1,practice_days=10)=="limited"
    assert evidence_level(observations=5,distinct_questions=3,practice_days=1)=="limited"
    assert evidence_level(observations=5,distinct_questions=3,practice_days=2)=="repeated"
    summary = overview_stats([
        {"review_status":"approved","evidence_level":"limited"},
        {"review_status":"approved","evidence_level":"repeated"},
        {"review_status":"approved","evidence_level":"unobserved"},
        {"review_status":"pending","evidence_level":"unobserved"},
    ])
    assert summary["approved_points"]==3
    assert summary["observed_points"]==2
    assert summary["repeated_evidence_points"]==1
    assert summary["observation_coverage"]==pytest.approx(2/3,abs=.0001)


def test_quiz_type_and_unanswered_filters_share_exact_availability(env):
    http, _ = env
    course, _, versions = seed(http)
    approve(http, versions)
    base = f"/api/courses/{course}"
    url = base + "/quiz-availability"
    start = base + "/quiz-sessions"

    assert http.get(url).json()["available"] == 2
    assert http.get(url, params={"question_types":"single_choice"}).json()["available"] == 1
    assert http.get(url, params={"question_types":"multiple_choice"}).json()["available"] == 0
    assert http.get(url, params={"unanswered_only":"true"}).json()["available"] == 2

    # Merely including a question in a session does not make it attempted.
    skipped = http.post(start, json={"count":1, "question_types":["single_choice"],
                                     "unanswered_only":True})
    assert skipped.status_code == 201, skipped.text
    assert http.get(url, params={"unanswered_only":"true"}).json()["available"] == 2

    answered = http.post(f"/api/quiz-items/{skipped.json()['items'][0]['quiz_item_id']}/answer",
                         json={"client_request_id":"filter-answer-111", "response":"A"})
    assert answered.status_code == 200, answered.text
    assert http.get(url, params={"unanswered_only":"true"}).json()["available"] == 1
    assert http.get(url, params={"unanswered_only":"true",
                                  "question_types":"single_choice"}).json()["available"] == 0
    assert http.post(start, json={"count":1,"unanswered_only":True,
                                  "question_types":["single_choice"]}).status_code == 409
    untried = http.post(start, json={"count":1,"unanswered_only":True,
                                     "question_types":["true_false"]})
    assert untried.status_code == 201, untried.text
    assert untried.json()["items"][0]["question_type"] == "true_false"
    assert http.post(start, json={"count":1,"question_types":[]}).status_code == 422

    # Revising/approving a new version must not turn an answered logical
    # question back into an "unanswered" one.
    revised = http.post(f"/api/question-versions/{versions[0]}/revise",
                        json={"stem":"Which component sends data to the network?"})
    assert revised.status_code == 201, revised.text
    assert http.post(f"/api/question-versions/{revised.json()['id']}/review",
                     json={"decision":"approved"}).status_code == 200
    assert http.get(url, params={"unanswered_only":"true",
                                  "question_types":"single_choice"}).json()["available"] == 0


def test_quiz_filter_validation_and_pending_scope(env):
    http, _ = env
    course, _, versions = seed(http)
    url = f"/api/courses/{course}/quiz-availability"
    start = f"/api/courses/{course}/quiz-sessions"
    assert http.get(url, params={"source":"pending"}).json()["available"] == 2
    assert http.get(url, params={"mode":"adaptive","source":"pending"}).status_code == 422
    assert http.post(start, json={"mode":"adaptive","source":"pending",
                                  "count":1}).status_code == 422
    assert http.get(url, params={"question_types":"not_a_type"}).status_code == 422
    assert http.get("/api/courses/missing/quiz-availability").status_code == 404

    trial = http.post(start, json={"count":1,"source":"pending",
                                   "question_types":["single_choice"],
                                   "unanswered_only":True})
    assert trial.status_code == 201, trial.text
    assert trial.json()["items"][0]["question_type"] == "single_choice"
    assert http.get(url, params={"source":"pending","unanswered_only":"true",
                                 "question_types":"single_choice"}).json()["available"] == 1
    assert http.post(f"/api/quiz-items/{trial.json()['items'][0]['quiz_item_id']}/answer",
                     json={"client_request_id":"pending-filter-111", "response":"A"}).status_code == 200
    assert http.get(url, params={"source":"pending","unanswered_only":"true",
                                 "question_types":"single_choice"}).json()["available"] == 0


def test_adaptive_direction_and_priority():
    from knowtrace.adaptive import choose
    rows = [dict(knowledge_point_id=k, difficulty=d, attempts=0)
            for k in ["other", "parent", "current"] for d in [1, 2, 3]]
    last = dict(primary_knowledge_point_id="current", difficulty=2, is_correct=True)
    assert choose(rows, last)[0] == rows[-1]
    last["is_correct"] = False
    assert choose(rows, last)[0] == rows[-3]
    assert choose(rows[:6], last, {"parent"})[0] == rows[3]


def test_adaptive_resume_retry_focus_and_insights(env, monkeypatch):
    http, db = env
    course, kp, versions = seed(http)
    approve(http, versions)
    start = f"/api/courses/{course}/quiz-sessions"
    opts = {"mode":"adaptive", "count":2, "focus_id":kp, "unanswered_only":True}
    assert http.post(start,json={**opts, "focus_id":"missing"}).status_code == 409
    session = http.post(start,json=opts).json()
    assert session["total"] == 2 and len(session["items"]) == 1
    url = "/api/quiz-sessions/" + session["id"]
    first = session["items"][0]
    item = "/api/quiz-items/" + first["quiz_item_id"]
    ask = {"provider":"default", "question":"为什么？"}
    assert http.post(item + "/tutor",json=ask).status_code == 409
    payload = {"client_request_id":"first-item", "elapsed_ms":4000,
               "response": False if first["question_type"] == "true_false" else "B"}
    for _ in range(2):
        assert http.post(item + "/answer",json=payload).status_code == 200
    def generate(self, prompt, *, model):
        assert QUOTE in prompt and "为什么" in prompt
        return '{"answer":"先分析信号源。"}'
    monkeypatch.setattr(FakeAI, "_generate", generate, raising=False)
    result = http.post(item + "/tutor",json=ask).json()
    assert result["source"]["page_start"] == 1 and "信号源" in result["answer"]
    guide = http.post(item + "/tutor", json={"provider": "guide", "question": "课件出处在哪里？"}).json()
    assert guide["source"] == result["source"] and "下方列出" in guide["answer"]
    resumed = http.get(url).json()
    assert resumed["answered"] == 1 and len(resumed["items"]) == 2
    second = resumed["items"][1]
    assert second["question_version_id"] != first["question_version_id"]
    assert "答错" in second["selection_reason"]
    assert "result" not in second
    answer = True if second["question_type"] == "true_false" else "A"
    assert http.post("/api/quiz-items/" + second["quiz_item_id"] + "/answer",
                     json={"client_request_id":"second-item","response":answer}).is_success
    assert http.get(url).json()["status"] == "completed"
    report = http.get(f"/api/courses/{course}/learning-report").json()["insights"]
    assert report["behavior"]["ms"] == 4000 and report["behavior"]["timed"] == 1
    assert report["behavior"]["unresolved"] == 1
    assert report["scores"]["n"] == 2
    assert report["coverage"]["ready"] == 0 and report["path"][0]["available"] == 2
    assert report["path"][0]["prediction"] is None
    assert report["path"][0]["source"]["page"] == 1


def test_replay_uses_pre_answer_state():
    from knowtrace.forecast_log import analyze
    event = {"parameters_json": '{"p_guess":0.2,"p_slip":0.1}', "p_before":.2, "is_correct":1,
             "primary_knowledge_point_id":"x", "p_v2":None}
    scores, _ = analyze([event])
    assert scores["bkt"] == .4356 and scores["baseline"] == .25
    assert scores["logged"]["n"] == 0
    assert analyze([])[0]["bkt"] is None


def test_skill_is_version_metadata_not_a_grade(env):
    http, db = env
    course,kp,versions = seed(http)
    approve(http,versions)
    item = http.post(f"/api/courses/{course}/quiz-sessions",json={"count":1}).json()["items"][0]
    answer = True if item["question_type"] == "true_false" else "A"
    http.post("/api/quiz-items/" + item["quiz_item_id"] + "/answer",
              json={"client_request_id":"skill-check", "response":answer}).raise_for_status()
    url = "/api/question-versions/" + item["question_version_id"]
    assert http.put(url+"/skill",json={"skill":"hard"}).status_code == 422
    http.put(url+"/skill",json={"skill":"reasoning"}).raise_for_status()
    assert http.get(url).json()["skill"] == "reasoning"
    def summary():
        return http.get(f"/api/courses/{course}/learning-report").json()["insights"]
    assert summary()["behavior"]["skills"][2] == {"skill":"reasoning","n":1,"correct":1,"unique":1}
    http.put(url+"/skill",json={"skill":None}).raise_for_status()
    assert summary()["behavior"]["skills"][3]["n"] == 1
    assert summary()["scores"]["n"] == 1


def test_pool_shrinks_without_losing_last_answer(env):
    http, db = env
    course, kp, versions = seed(http)
    approve(http, versions)
    session = http.post(f"/api/courses/{course}/quiz-sessions",
                        json={"mode":"adaptive","count":2}).json()
    first = session["items"][0]
    with connect(db) as c:
        c.execute("""UPDATE questions SET archived_at=CURRENT_TIMESTAMP
            WHERE id IN (SELECT question_id FROM question_versions WHERE id<>?)""",
            (first["question_version_id"],))
    answer = True if first["question_type"] == "true_false" else "A"
    http.post("/api/quiz-items/"+first["quiz_item_id"]+"/answer",
              json={"response":answer,"client_request_id":"shrink-test"}).raise_for_status()
    result = http.get("/api/quiz-sessions/"+session["id"]).json()
    assert result["status"] == "completed" and result["requested"] == 2
    assert result["answered"] == result["total"] == 1


def test_demo_path_and_prediction(tmp_path):
    from demo_course import build, simulate
    db = build(tmp_path / "demo")
    simulate(db)
    with TestClient(create_app(db_path=db, storage_dir=tmp_path/"uploads")) as client:
        report = client.get("/api/courses/demo/learning-report").json()
        insights = report["insights"]
        assert insights["behavior"]["days"] == 3
        assert insights["scores"]["n"] == 14
        assert insights["scores"]["models"] == insights["scores"]["logged"]["models"]
        with connect(db) as conn:
            sizes = conn.execute("""SELECT f.history_size FROM response_forecasts f
                JOIN answer_records a ON a.id=f.answer_record_id ORDER BY a.answered_at""")
            assert [r[0] for r in sizes] == list(range(14))
        assert insights["coverage"]["ready"] == 4
        assert [x["id"] for x in insights["path"]] == ["kp0","kp1","kp2","kp3"]
        assert "前置" in insights["path"][0]["reason"]
        assert [x["prediction"] is not None for x in insights["path"]] == [True,True,False,False]
        assert report["evidence_summary"]["repeated_evidence_points"] == 2


def test_error_patterns_and_unrecorded_time():
    from knowtrace.learning_insights import summarize
    rows = [dict(knowledge_point_id='a', primary_knowledge_point_id='a', question_id=q,
                 answered_at='2026-01-01', is_correct=c, elapsed_ms=None, difficulty=1, skill=None)
            for q,c in [('1',0),('1',0),('1',1),('2',0)]]
    behavior, pending = summarize(rows)
    assert behavior["repeat_errors"] == behavior["recovered"] == pending["a"] == 1
    assert behavior["median_ms"] is None


def test_logged_values_survive_retries_and_do_not_backfill(env):
    from knowtrace.predictor import Learner, VERSION
    http, db = env
    course, kp, versions = seed(http)
    approve(http, versions)
    path = f"/api/courses/{course}"
    start = path+"/quiz-sessions"
    quiz = http.post(start,json={"count":2}).json()
    items = quiz["items"]
    assert all("result" not in r for r in items)
    def answer(item, key, positive):
        y = positive if item["question_type"] == "true_false" else ("A" if positive else "B")
        r = http.post("/api/quiz-items/"+item["quiz_item_id"]+"/answer",
                      json={"response":y,"client_request_id":key})
        r.raise_for_status()
        return r.json()
    def stats():
        return http.get(path+"/learning-report").json()["insights"]["scores"]
    first = answer(items[0],"forecast-001",True)
    with connect(db) as c:
        # Emulate an upgrade from a database with one existing v1 event.
        c.execute("DELETE FROM response_forecasts WHERE answer_record_id=?", (first["answer_id"],))
    assert stats()["n"]==1 and stats()["logged"]["n"]==0
    second = answer(items[1],"forecast-002",False)
    assert answer(items[1],"forecast-002",False) == second
    model = Learner()
    model.observe(kp, True)
    expected = model.predict(kp)
    with connect(db) as c:
        rows = c.execute("SELECT * FROM response_forecasts").fetchall()
        assert len(rows)==1 and rows[0]["version"]==VERSION
        assert rows[0]["history_size"]==1
        for name in ("history","fixed","pooled","v2"):
            assert rows[0]["p_"+name] == pytest.approx(expected[name])
    detail = http.get("/api/quiz-sessions/"+quiz["id"]).json()["items"]
    assert "forecast" not in detail[0]["result"] and "mastery" in detail[0]["result"]
    assert detail[1]["result"]["forecast"]["p_v2"] == expected["v2"]
    repeat = http.post(start,json={"count":1}).json()["items"][0]
    assert not answer(repeat,"forecast-003",True)["diagnostic"]
    report = stats()
    assert report["n"]==2 and report["cold"]==1 and report["logged"]["n"]==1
    assert report["logged"]["models"]["v2"]["brier"] == round(expected["v2"]**2,6)
    assert report["logged"]["models"]["v2"]["auc"] is None
