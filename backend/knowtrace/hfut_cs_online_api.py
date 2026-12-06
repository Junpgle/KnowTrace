"""HTTP endpoints and idempotent database import for HFUT-CS-Online."""
from __future__ import annotations
from hashlib import sha256
import re
from uuid import uuid4
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from .db import transaction
from .hfut_cs_online_catalog import LICENSE, PROVIDER, REPOSITORY, list_source_courses
from .hfut_cs_online_parser import SourceUnavailable, load_source_course

def _id(): return str(uuid4())
def _norm(s): return re.sub(r"\s+"," ",s).strip().casefold()
def _chapter_title(ch,n):
    return ((ch.get("no") or f"第{n}章")+" "+ch.get("title","")).strip()[:160]
def _record(db,course_id,source_id):
    return db.execute("""SELECT * FROM external_source_imports
      WHERE course_id=? AND provider=? AND source_course_id=?""",
      (course_id,PROVIDER,source_id)).fetchone()

def _preview(db,course_id,source):
    record=_record(db,course_id,source["id"]); mapped={}
    if record:
        mapped={r["source_item_id"]:dict(r) for r in db.execute(
          "SELECT source_item_id,content_hash,status FROM external_source_items WHERE import_id=?",
          (record["id"],))}
    chapters={_norm(r["title"]):r["id"] for r in db.execute(
      "SELECT id,title FROM chapters WHERE course_id=?",(course_id,))}
    points={(r["chapter_id"],_norm(r["canonical_name"])) for r in db.execute(
      "SELECT chapter_id,canonical_name FROM knowledge_points WHERE course_id=? AND archived_at IS NULL",
      (course_id,))}
    totals={"new_points":0,"duplicate_points":0,"changed_points":0,"unchanged_points":0}
    previews=[]; current=set()
    for n,ch in enumerate(source["chapters"],1):
        local=chapters.get(_norm(_chapter_title(ch,n)))
        counts={k:0 for k in totals}
        for p in ch["points"]:
            current.add(p["id"]); old=mapped.get(p["id"])
            if old:
                key="changed_points" if old["content_hash"]!=p["content_hash"] or old["status"]!="active" else "unchanged_points"
            elif local and (local,_norm(p["title"])) in points: key="duplicate_points"
            else: key="new_points"
            counts[key]+=1; totals[key]+=1
        previews.append({"id":ch["module_key"],"title":_chapter_title(ch,n),
                         "point_count":len(ch["points"]),**counts})
    missing=sum(1 for k,v in mapped.items() if k not in current and v["status"]=="active")
    return {"source_course_id":source["id"],"source_course_name":source["name"],
      "source_semester":source["semester"],"source_url":source["source_url"],
      "license":source["license"],"source_revision":source["revision"],
      "already_imported":record is not None,"chapter_count":len(source["chapters"]),
      "total_points":source["total_points"],**totals,"missing_points":missing,
      "chapters":previews,
      "note":"只复用同一目标章节内名称一致的知识点；不会覆盖本地摘要、审核状态或学习记录。"}

class ImportRequest(BaseModel):
    confirmed: bool = False

def register_hfut_cs_online_routes(app:FastAPI,database) -> None:
    @app.get("/api/external-sources/hfut-cs-online/courses")
    def source_courses():
        return list_source_courses()

    @app.get("/api/courses/{course_id}/external-sources/hfut-cs-online/{source_id}/preview")
    def preview(course_id:str,source_id:str):
        try: source=load_source_course(source_id)
        except KeyError as exc: raise HTTPException(404,"Unsupported HFUT-CS-Online course") from exc
        except (SourceUnavailable,ValueError) as exc: raise HTTPException(502,str(exc)) from exc
        with transaction(database) as db:
            if not db.execute("SELECT 1 FROM courses WHERE id=? AND status='active'",(course_id,)).fetchone():
                raise HTTPException(404,"Course not found")
            return _preview(db,course_id,source)

    @app.post("/api/courses/{course_id}/external-sources/hfut-cs-online/{source_id}/import")
    def import_course(course_id:str,source_id:str,payload:ImportRequest):
        if not payload.confirmed: raise HTTPException(422,"Explicit confirmation is required")
        try: source=load_source_course(source_id)
        except KeyError as exc: raise HTTPException(404,"Unsupported HFUT-CS-Online course") from exc
        except (SourceUnavailable,ValueError) as exc: raise HTTPException(502,str(exc)) from exc

        created=reused=refreshed=created_chapters=0; imported=set()
        with transaction(database) as db:
            if not db.execute("SELECT 1 FROM courses WHERE id=? AND status='active'",(course_id,)).fetchone():
                raise HTTPException(404,"Course not found")
            db.execute("INSERT OR IGNORE INTO users(id,username,display_name) VALUES ('local','local','Local learner')")
            record=_record(db,course_id,source_id)
            if record: import_id=record["id"]
            else:
                import_id=_id()
                db.execute("""INSERT INTO external_source_imports
                  (id,course_id,provider,source_course_id,source_course_name,source_semester,
                   source_repository,source_url,source_license,source_revision)
                  VALUES (?,?,?,?,?,?,?,?,?,?)""",
                  (import_id,course_id,PROVIDER,source_id,source["name"],source["semester"],
                   source["repository"],source["source_url"],LICENSE,source["revision"]))

            old=db.execute("SELECT id,title,ordinal FROM chapters WHERE course_id=?",(course_id,)).fetchall()
            chapter_map={_norm(r["title"]):r["id"] for r in old}
            next_ordinal=max((r["ordinal"] for r in old),default=0)
            for n,ch in enumerate(source["chapters"],1):
                title=_chapter_title(ch,n); chapter_id=chapter_map.get(_norm(title))
                if not chapter_id:
                    next_ordinal+=1; chapter_id=_id()
                    db.execute("INSERT INTO chapters(id,course_id,title,ordinal) VALUES (?,?,?,?)",
                               (chapter_id,course_id,title,next_ordinal))
                    chapter_map[_norm(title)]=chapter_id; created_chapters+=1

                storage=f"external:{PROVIDER}:{import_id}:{ch['module_key']}:{ch['module_hash']}"
                doc=db.execute("SELECT id FROM documents WHERE storage_key=?",(storage,)).fetchone()
                chunks={}
                if doc:
                    doc_id=doc["id"]
                    chunks={r["source_section_id"]:r["id"] for r in db.execute(
                      """SELECT id,source_section_id FROM document_chunks
                         WHERE document_id=? AND source_section_id IS NOT NULL""",(doc_id,))}
                else:
                    previous=db.execute("""SELECT id FROM documents WHERE course_id=? AND source_provider=?
                      AND source_url=? ORDER BY created_at DESC LIMIT 1""",
                      (course_id,PROVIDER,ch["source_url"])).fetchone()
                    doc_id=_id(); filename=f"HFUT-CS-Online · {source['name']} · {title}"
                    db.execute("""INSERT INTO documents
                      (id,course_id,uploaded_by,original_filename,media_type,storage_key,sha256,
                       supersedes_document_id,status,source_provider,source_url,source_revision,source_license)
                      VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (doc_id,course_id,"local",filename,"text/html",storage,ch["module_hash"],
                       previous["id"] if previous else None,"ready",PROVIDER,ch["source_url"],
                       source["revision"],LICENSE))
                    for i,sec in enumerate(ch["sections"]):
                        cid=_id(); body=(sec["heading"]+"\n\n"+sec["text"]).strip()
                        db.execute("""INSERT INTO document_chunks
                          (id,document_id,chunk_index,page_start,page_end,content_kind,content_text,
                           content_sha256,source_section_id,source_section_title)
                          VALUES (?,?,?,1,1,'text',?,?,?,?)""",
                          (cid,doc_id,i,body,sha256(body.encode()).hexdigest(),sec["id"],sec["heading"]))
                        chunks[sec["id"]]=cid

                for point in ch["points"]:
                    sid=point["id"]; imported.add(sid); chunk=chunks.get(point["section_id"])
                    if not chunk and chunks: chunk=next(iter(chunks.values()))
                    if not chunk: continue
                    note=f"HFUT-CS-Online · {point['section_title']} · {point['title']} · Apache-2.0 · {point['source_url']}"
                    old_item=db.execute("""SELECT knowledge_point_id,content_hash,status,chunk_id
                      FROM external_source_items WHERE import_id=? AND source_item_id=?""",
                      (import_id,sid)).fetchone()
                    if old_item:
                        kp=old_item["knowledge_point_id"]
                        db.execute("""INSERT OR IGNORE INTO knowledge_point_sources
                          (knowledge_point_id,chunk_id,evidence_note) VALUES (?,?,?)""",(kp,chunk,note))
                        if old_item["content_hash"]!=point["content_hash"] or old_item["status"]!="active" or old_item["chunk_id"]!=chunk:
                            refreshed+=1
                        db.execute("""UPDATE external_source_items SET source_chapter_id=?,source_chapter_title=?,
                          source_title=?,chunk_id=?,source_url=?,content_hash=?,status='active',
                          updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                          WHERE import_id=? AND source_item_id=?""",
                          (ch["module_key"],title,point["title"],chunk,point["source_url"],
                           point["content_hash"],import_id,sid))
                        continue

                    candidates=db.execute("""SELECT id,canonical_name FROM knowledge_points
                      WHERE course_id=? AND chapter_id=? AND archived_at IS NULL""",
                      (course_id,chapter_id)).fetchall()
                    match=next((r for r in candidates if _norm(r["canonical_name"])==_norm(point["title"])),None)
                    if match: kp=match["id"]; reused+=1
                    else:
                        kp=_id(); stable="hfutcs:"+sha256((source_id+":"+sid).encode()).hexdigest()[:32]
                        db.execute("""INSERT INTO knowledge_points
                          (id,course_id,chapter_id,stable_code,canonical_name,summary,review_status)
                          VALUES (?,?,?,?,?,?,'pending')""",
                          (kp,course_id,chapter_id,stable,point["title"],point["summary"]))
                        created+=1
                    db.execute("""INSERT OR IGNORE INTO knowledge_point_sources
                      (knowledge_point_id,chunk_id,evidence_note) VALUES (?,?,?)""",(kp,chunk,note))
                    db.execute("""INSERT INTO external_source_items
                      (id,import_id,source_item_id,source_chapter_id,source_chapter_title,source_title,
                       knowledge_point_id,chunk_id,source_url,content_hash,status)
                      VALUES (?,?,?,?,?,?,?,?,?,?,'active')""",
                      (_id(),import_id,sid,ch["module_key"],title,point["title"],kp,chunk,
                       point["source_url"],point["content_hash"]))

            active=db.execute("SELECT source_item_id FROM external_source_items WHERE import_id=? AND status='active'",
                              (import_id,)).fetchall()
            missing=[r["source_item_id"] for r in active if r["source_item_id"] not in imported]
            for sid in missing:
                db.execute("""UPDATE external_source_items SET status='missing_upstream',
                  updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE import_id=? AND source_item_id=?""",
                  (import_id,sid))
            db.execute("""UPDATE external_source_imports SET source_course_name=?,source_semester=?,
              source_url=?,source_license=?,source_revision=?,last_synced_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'),
              updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?""",
              (source["name"],source["semester"],source["source_url"],LICENSE,source["revision"],import_id))
        return {"source_course_id":source_id,"source_course_name":source["name"],
          "created_points":created,"reused_points":reused,"refreshed_sources":refreshed,
          "created_chapters":created_chapters,"missing_upstream_points":len(missing),
          "source_revision":source["revision"],"preserved_local_edits":True,
          "message":"已导入上游课程知识；已有知识点、审核状态和学习记录均予以保留。"}
