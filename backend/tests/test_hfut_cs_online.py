from __future__ import annotations
import pytest
from fastapi.testclient import TestClient
from knowtrace.db import connect, initialize
from knowtrace.main import create_app
from knowtrace import hfut_cs_online_api as api
from knowtrace.hfut_cs_online_parser import parse_module

MODULE = """
const ch = {
  id: 'ch1',
  no: '第1章',
  title: '操作系统引论',
  toc: [
    { id: 'sec-what', text: '1. 什么是操作系统', level: 2 },
    { id: 'sec-definition', text: '操作系统的定义', level: 3 },
    { id: 'sec-goal', text: '2. 操作系统的目标', level: 2 },
  ],
  sections: [
    { id: 'sec-what', heading: '1. 什么是操作系统',
      blocks: [{ type: 'html', html: '<p>操作系统负责管理计算机资源。</p><h3 id="sec-definition">操作系统的定义</h3><p>操作系统是管理软硬件资源的软件集合。</p>' }] },
    { id: 'sec-goal', heading: '2. 操作系统的目标',
      blocks: [{ type: 'html', html: '<p>方便性与有效性。</p>' }] },
  ],
};
export default ch;
"""

def source_fixture():
    return {
      "id":"operating-system","name":"操作系统","semester":"大三上","route":"os",
      "revision":"revision-1","license":"Apache-2.0",
      "repository":"SaltGardenia/HFUT-CS-Online",
      "source_url":"https://saltgardenia.github.io/HFUT-CS-Online/os",
      "chapters":[{
        "module_key":"ch1","path":"src/content/os/ch1.ts","module_hash":"module-hash-1",
        "source_url":"https://github.com/SaltGardenia/HFUT-CS-Online/blob/main/src/content/os/ch1.ts",
        "no":"第1章","title":"操作系统引论",
        "sections":[
          {"id":"sec-what","heading":"1. 什么是操作系统","text":"操作系统负责管理计算机资源。"},
          {"id":"sec-goal","heading":"2. 操作系统的目标","text":"方便性与有效性。"}],
        "points":[
          {"id":"ch1#sec-what","title":"1. 什么是操作系统","level":2,"summary":"上游更新后的内容",
           "section_id":"sec-what","section_title":"1. 什么是操作系统","source_url":"https://example.test/ch1","content_hash":"point-hash-1"},
          {"id":"ch1#sec-definition","title":"操作系统的定义","level":3,"summary":"管理软硬件资源的软件集合。",
           "section_id":"sec-what","section_title":"1. 什么是操作系统","source_url":"https://example.test/ch1","content_hash":"point-hash-2"},
          {"id":"ch1#sec-goal","title":"2. 操作系统的目标","level":2,"summary":"方便性与有效性。",
           "section_id":"sec-goal","section_title":"2. 操作系统的目标","source_url":"https://example.test/ch1","content_hash":"point-hash-3"}]}],
      "total_points":3
    }

@pytest.fixture
def app_db(tmp_path,monkeypatch):
    db=tmp_path/"external-source.sqlite3"
    initialize(db)
    with connect(db) as c:
        c.execute("INSERT INTO users(id,username) VALUES ('local','local')")
        c.execute("INSERT INTO courses(id,owner_user_id,title) VALUES ('course1','local','操作系统')")
        c.execute("""INSERT INTO chapters(id,course_id,title,ordinal)
          VALUES ('existing-chapter','course1','第1章 操作系统引论',1)""")
        c.execute("""INSERT INTO knowledge_points
          (id,course_id,chapter_id,canonical_name,summary,review_status)
          VALUES ('existing-point','course1','existing-chapter','1. 什么是操作系统',
                  '用户自己写的摘要','approved')""")
    source=source_fixture()
    monkeypatch.setattr(api,"load_source_course",lambda source_id:source)
    with TestClient(create_app(db_path=db,storage_dir=tmp_path/"files")) as client:
        yield client,db,source

def test_parser_extracts_main_and_nested_toc_items():
    parsed=parse_module("src/content/os/ch1.ts",MODULE)
    assert parsed["title"]=="操作系统引论"
    assert len(parsed["points"])==3
    assert "管理计算机资源" in parsed["points"][0]["summary"]
    assert parsed["points"][1]["title"]=="操作系统的定义"
    assert "管理软硬件资源" in parsed["points"][1]["summary"]

def test_preview_is_read_only_and_counts_duplicates(app_db):
    client,db,_=app_db
    response=client.get("/api/courses/course1/external-sources/hfut-cs-online/operating-system/preview")
    assert response.status_code==200,response.text
    body=response.json()
    assert body["chapter_count"]==1 and body["total_points"]==3
    assert body["duplicate_points"]==1 and body["new_points"]==2
    with connect(db) as c:
        assert c.execute("SELECT COUNT(*) FROM external_source_imports").fetchone()[0]==0
        assert c.execute("SELECT COUNT(*) FROM knowledge_points").fetchone()[0]==1

def test_import_is_idempotent_and_preserves_existing_point(app_db):
    client,db,_=app_db
    url="/api/courses/course1/external-sources/hfut-cs-online/operating-system/import"
    assert client.post(url,json={"confirmed":False}).status_code==422
    response=client.post(url,json={"confirmed":True})
    assert response.status_code==200,response.text
    result=response.json()
    assert result["created_points"]==2 and result["reused_points"]==1
    assert result["created_chapters"]==0 and result["preserved_local_edits"] is True
    with connect(db) as c:
        row=c.execute("SELECT canonical_name,summary,review_status FROM knowledge_points WHERE id='existing-point'").fetchone()
        assert tuple(row)==("1. 什么是操作系统","用户自己写的摘要","approved")
        assert c.execute("SELECT COUNT(*) FROM knowledge_point_sources").fetchone()[0]==3
        assert c.execute("SELECT COUNT(*) FROM external_source_items").fetchone()[0]==3
        assert c.execute("SELECT COUNT(*) FROM documents WHERE source_provider='hfut-cs-online'").fetchone()[0]==1
    again=client.post(url,json={"confirmed":True})
    assert again.status_code==200
    assert again.json()["created_points"]==0 and again.json()["refreshed_sources"]==0

def test_update_adds_evidence_without_overwriting_approved_point(app_db):
    client,db,source=app_db
    url="/api/courses/course1/external-sources/hfut-cs-online/operating-system/import"
    assert client.post(url,json={"confirmed":True}).status_code==200
    changed={**source,"revision":"revision-2","chapters":[{
      **source["chapters"][0],"module_hash":"module-hash-2",
      "points":[{**p,"content_hash":p["content_hash"]+"-updated","summary":"上游新版正文"}
                for p in source["chapters"][0]["points"]]}]}
    api.load_source_course=lambda _source_id:changed
    preview=client.get("/api/courses/course1/external-sources/hfut-cs-online/operating-system/preview")
    assert preview.status_code==200 and preview.json()["changed_points"]==3
    updated=client.post(url,json={"confirmed":True})
    assert updated.status_code==200 and updated.json()["refreshed_sources"]==3
    with connect(db) as c:
        row=c.execute("SELECT summary,review_status FROM knowledge_points WHERE id='existing-point'").fetchone()
        assert tuple(row)==("用户自己写的摘要","approved")
        assert c.execute("SELECT COUNT(*) FROM documents WHERE source_provider='hfut-cs-online'").fetchone()[0]==2
        assert c.execute("SELECT COUNT(*) FROM knowledge_point_sources WHERE knowledge_point_id='existing-point'").fetchone()[0]==2

def test_missing_course_and_unknown_source_are_rejected(app_db):
    client,_,_=app_db
    assert client.get("/api/courses/missing/external-sources/hfut-cs-online/operating-system/preview").status_code==404
    api.load_source_course=lambda _source_id: (_ for _ in ()).throw(KeyError("unknown"))
    assert client.get("/api/courses/course1/external-sources/hfut-cs-online/not-supported/preview").status_code==404
