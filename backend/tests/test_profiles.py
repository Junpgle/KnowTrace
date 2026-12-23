"""Shared materials with independent learning records and reproducible review."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from demo_course import TOPICS, build, simulate, simulate_selection
from fastapi.testclient import TestClient
from knowtrace.db import transaction
from knowtrace.main import create_app

BASE = "/api/courses/demo"
START = BASE + "/quiz-sessions"
REPORT = BASE + "/learning-report"
HEADER = "X-KnowTrace-Profile"


@pytest.fixture
def env(tmp_path):
    path = build(tmp_path / "profiles")
    with TestClient(create_app(db_path=path, storage_dir=path.parent / "uploads")) as c:
        made = c.post("/api/profiles", json={"name": "  试练同学  "})
        assert made.status_code == 201 and made.json()["name"] == "试练同学"
        yield c, {HEADER: made.json()["id"]}, path


def answer(item, correct=True):
    a, b = map(int, item["question_version_id"][1:].split("-"))
    return {"client_request_id": uuid4().hex, "response": TOPICS[a][1][b][1] == correct}


def send(c, item, h, correct=True):
    data = answer(item, correct)
    url = "/api/quiz-items/" + item["quiz_item_id"] + "/answer"
    r = c.post(url, headers=h, json=data)
    assert r.status_code == 200, r.text
    assert c.post(url, headers=h, json=data).json() == r.json()
    return r.json()


def test_creation_is_unique_and_profiles_survive_restart(env):
    c, h, path = env
    for name in ("试练同学", "默认学习者"):
        assert c.post("/api/profiles", json={"name": name}).status_code == 409
    for name in ("   ", "0" * 25, "错\u202e字"):
        assert c.post("/api/profiles", json={"name": name}).status_code == 422
    assert c.post("/api/profiles", json={"name": "new", "id": "local"}).status_code == 422

    def create(n):
        return c.post("/api/profiles", json={"name": n}).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(create, ["Student 3", "ＳＴＵＤＥＮＴ ３"])) == [201, 409]
    people = c.get("/api/profiles").json()
    assert len(people) == 3 and people[0]["id"] == "local" and people[1]["id"] == h[HEADER]
    with TestClient(create_app(db_path=path, storage_dir=path.parent / "storage")) as again:
        assert people == again.get("/api/profiles").json()
        assert again.get(REPORT, headers=h).json()["user_id"] == h[HEADER]


def test_personal_access_and_unanswered_count_do_not_cross_profiles(env):
    c, h, path = env
    other = {HEADER: "unknown"}
    for suffix in ("/knowledge-graph", "/study-path", "/quiz-availability", "/learning-report"):
        assert c.get(BASE + suffix, headers=other).status_code == 404
    assert c.post(START, headers=other, json={"count": 1}).status_code == 404
    for user in ({}, h):
        quiz = c.post(START, json={"mode": "adaptive", "count": 2}, headers=user).json()
        item = quiz["items"][0]
        owner = user or {HEADER: "local"}
        foreign = h if not user else {}
        url = "/api/quiz-sessions/" + quiz["id"]
        endpoint = "/api/quiz-items/" + item["quiz_item_id"]
        assert c.get(url, headers=foreign).status_code == 404
        assert c.post(endpoint + "/answer", headers=foreign, json=answer(item)).status_code == 404
        result = send(c, item, owner, correct=not user)
        assert result["forecast"]["history_size"] == 0
        assert len(c.get(url, headers=owner).json()["items"]) == 2
        assert (
            c.post(
                endpoint + "/short-answer-review",
                headers=foreign,
                json={"mode": "self", "verdict": "learned"},
            ).status_code
            == 404
        )
        assert (
            c.post(endpoint + "/tutor", headers=foreign, json={"question": "解释一下"}).status_code
            == 409
        )
        assert (
            c.get(BASE + "/quiz-availability?unanswered_only=true", headers=owner).json()[
                "available"
            ]
            == 23
        )
        if not user:
            assert (
                c.get(BASE + "/quiz-availability?unanswered_only=true", headers=h).json()[
                    "available"
                ]
                == 24
            )
    for header, correct in (({}, 1), (h, 0)):
        report = c.get(REPORT, headers=header).json()
        assert report["answered"] == 1 and report["correct"] == correct
        assert report["insights"]["review"]["available"] == 1 - correct
        assert report["insights"]["scores"]["selection"]["logged"]["n"] == 1
        assert all(point["display_mastery"] is None for point in report["knowledge_points"])
    with transaction(path) as db:
        assert db.execute("SELECT count(*) FROM mastery_states").fetchone()[0] == 2


def test_graph_path_and_selection_respect_both_keys(env):
    c, h, path = env
    simulate(path)
    simulate_selection(path)

    def stats(user):
        graph = c.get(BASE + "/knowledge-graph", headers=user).json()
        values = [n for n in graph["nodes"] if n["kind"] == "knowledge"]
        route = c.get(BASE + "/study-path", headers=user).json()["items"]
        for group in (values, route):
            assert len(group) == 4
            assert sum(v["observations"] for v in group) == (0 if user else 14)
            assert sum(v["display_mastery"] is not None for v in group) == (0 if user else 2)
        return [
            c.get(f"/api/courses/{k}/learning-report", headers=user).json()["insights"]["scores"][
                "selection"
            ]["logged"]["n"]
            for k in ("demo", "structures")
        ]

    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(stats, [{}, h, {}, h])) == [[14, 16], [0, 0]] * 2


def test_mistake_retries_use_stable_ids_and_do_not_double_count(env):
    c, h, _ = env

    def state():
        x = c.get(REPORT, headers=h).json()["insights"]
        return x["review"], x["behavior"], x["scores"]["n"]

    def start(n, **opts):
        r = c.post(START, headers=h, json={"count": n, **opts})
        assert r.status_code == 201, r.text
        return r.json()["items"]

    items = start(3)
    for i, item in enumerate(items):
        send(c, item, h, correct=i == 1)
    assert state()[0]["available"] == 2
    assert c.post(START, json={"count": 1, "review_only": True}).status_code == 409
    for opts in (
        {"mode": "adaptive"},
        {"source": "pending"},
        {"unanswered_only": True},
        {"question_types": ["true_false"]},
    ):
        assert (
            c.post(START, headers=h, json={"count": 1, "review_only": True, **opts}).status_code
            == 422
        )
    assert (
        c.post(
            START, headers=h, json={"count": 1, "review_only": True, "focus_id": "kp1"}
        ).status_code
        == 409
    )
    redo = start(2, review_only=True, focus_id="kp0")
    assert all(
        "result" not in i and "correct_answer" not in i and "forecast" not in i for i in redo
    )
    assert {i["question_version_id"] for i in redo} == {
        items[i]["question_version_id"] for i in (0, 2)
    }
    for i, item in enumerate(redo):
        assert "forecast" not in send(c, item, h, correct=i == 1)
    review, behavior, n = state()
    assert (review["available"], review["topics"][0]["repeated"], n) == (1, 1, 3)
    assert behavior["repeat_errors"] == behavior["recovered"] == 1
    assert "forecast" not in send(c, start(1, review_only=True)[0], h)
    review, behavior, n = state()
    assert review == {"available": 0, "topics": []} and behavior["recovered"] == 2 and n == 3
    assert c.post(START, headers=h, json={"count": 1, "review_only": True}).status_code == 409


def test_hide_unapproved_revisions_and_ignore_blind_feedback(env):
    c, h, path = env
    first = c.post(START, headers=h, json={"count": 1}).json()["items"][0]
    send(c, first, h, False)
    with transaction(path) as db:
        db.execute(
            """INSERT INTO question_versions
           (id,question_id,version_no,question_type,stem,correct_answer_json,explanation,difficulty,review_status)
           SELECT 'revision',question_id,2,question_type,stem||'（新）',correct_answer_json,explanation,difficulty,'pending'
           FROM question_versions WHERE id=?""",
            (first["question_version_id"],),
        )
        db.execute("INSERT INTO question_knowledge_points VALUES('revision','kp0',1)")
    assert c.get(REPORT, headers=h).json()["insights"]["review"]["available"] == 0
    s = c.post(START, headers=h, json={"count": 1, "source": "pending"}).json()
    c.post(
        "/api/quiz-items/" + s["items"][0]["quiz_item_id"] + "/answer",
        headers=h,
        json=answer(first, True),
    ).raise_for_status()
    with transaction(path) as db:
        db.execute("UPDATE question_versions SET review_status='approved' WHERE id='revision'")
    redo = c.post(START, headers=h, json={"count": 1, "review_only": True})
    assert redo.json()["items"][0]["question_version_id"] == "revision"
    assert c.get(REPORT, headers=h).json()["answered"] == 1
    with transaction(path) as db:
        db.execute(
            "UPDATE questions SET archived_at='2026-12-01' WHERE id=?",
            (first["question_version_id"],),
        )
    assert c.get(REPORT, headers=h).json()["insights"]["review"]["available"] == 0


def test_offline_tutor_reads_only_submitted_history_of_this_learner(env):
    c, h, path = env
    opts = {"count": 2}
    session = c.post(START, headers=h, json=opts).json()
    first, second = session["items"]
    url = "/api/quiz-items/" + first["quiz_item_id"] + "/tutor"

    def ask(question, owner=h):
        return c.post(url, headers=owner, json={"provider": "guide", "question": question})

    assert ask("为什么？").status_code == 409
    send(c, c.post(START, json=opts).json()["items"][0], {})
    send(c, first, h, False)
    assert ask("下一步怎么练？", {}).status_code == 409
    send(c, second, h)
    before = c.get(REPORT, headers=h).json()
    with transaction(path) as db:
        snapshot = list(db.iterdump())
    assert "1 次作答中有 0 次正确" in ask("下一步怎么练？").json()["answer"]
    assert "参考答案" in ask("为什么是这个答案？").json()["answer"]
    assert "给出一个例子" in ask("给我自检提示").json()["answer"]
    source = ask("课件出处在哪里？").json()
    assert source["source"] is None and "无法确认页码" in source["answer"]
    assert "自由提问需要" in ask("背一首宋词").json()["answer"]
    assert ask("   ").status_code == 422
    with transaction(path) as db:
        assert list(db.iterdump()) == snapshot
    after = c.get(REPORT, headers=h).json()
    for key in ("scores", "review", "behavior"):
        assert before["insights"][key] == after["insights"][key]


def test_demo_sheets_are_real_scoped_resources_without_new_answers(env):
    from demo_materials import seed_materials

    c, h, path = env
    simulate(path)
    simulate_selection(path)
    saved = c.get(REPORT).json()["insights"]["scores"]
    seed_materials(path)
    assert c.get(REPORT).json()["insights"]["scores"] == saved
    for course, count in (("demo", 4), ("structures", 12)):
        prefix = f"/api/courses/{course}"
        docs = c.get(prefix + "/documents").json()
        assert len(docs) == 1 and docs[0]["total_pages"] == count
        plan = c.get(prefix + "/learning-report", headers=h).json()["insights"]["path"]
        for step in plan:
            source = step["source"]
            assert source["document_id"] == docs[0]["id"]
            assert step["name"] in source["excerpt"].replace(" ", "")
            assert source["media_type"] == "application/pdf"
            preview = c.get(
                f"/api/documents/{source['document_id']}/pages/{source['page']}/preview"
            )
            assert preview.status_code == 200 and preview.content.startswith(b"\x89PNG")
        assert c.get(prefix + "/learning-report", headers=h).json()["answered"] == 0
    item = c.post(START, headers=h, json={"count": 1}).json()["items"][0]
    url = "/api/quiz-items/" + item["quiz_item_id"] + "/tutor"
    query = {"provider": "guide", "question": "课件出处在哪里？"}
    assert c.post(url, headers=h, json=query).status_code == 409
    send(c, item, h, False)
    guide = c.post(url, headers=h, json=query).json()
    assert guide["source"]["page_start"] == 1
    assert "二进制位权" in guide["source"]["excerpt"]
    assert "下方列出" in guide["answer"]
    assert (
        "二进制位权"
        in c.post(url, headers=h, json={"provider": "guide", "question": "怎么练"}).json()["answer"]
    )
    with transaction(path) as db:
        assert db.execute("SELECT count(*) FROM question_sources").fetchone()[0] == 41
        assert db.execute("SELECT count(*) FROM knowledge_point_sources").fetchone()[0] == 16
