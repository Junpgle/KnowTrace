"""Local learning profiles share materials. This is not an authentication layer."""

from pathlib import Path
from typing import Annotated
from unicodedata import category, normalize
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .db import transaction

LOCAL = "local"
DEFAULT_NAME = "默认学习者"
PREFIX = "profile:"


class NewProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=60)


def current_profile(
    request: Request, profile: str = Header(default=LOCAL, alias="X-KnowTrace-Profile")
) -> str:
    """Resolve the caller's choice for this request, never a process-wide selection."""
    if profile == LOCAL:
        return LOCAL
    with transaction(request.app.state.profile_db) as db:
        exists = db.execute(
            "SELECT 1 FROM users WHERE id=? AND username GLOB 'profile:*'", (profile,)
        ).fetchone()
    if not exists:
        raise HTTPException(404, "学习档案不存在，请切换到其他档案。")
    return profile


ProfileId = Annotated[str, Depends(current_profile)]


def register_profiles(app: FastAPI, database: Path):
    app.state.profile_db = database

    @app.get("/api/profiles")
    def list_profiles():
        with transaction(database) as db:
            rows = db.execute(
                """SELECT id, display_name AS name FROM users
                WHERE username GLOB 'profile:*' AND id<>?
                ORDER BY created_at, rowid""",
                (LOCAL,),
            ).fetchall()
        # New databases create the original user lazily on first course creation.
        return [{"id": LOCAL, "name": DEFAULT_NAME}, *map(dict, rows)]

    @app.post("/api/profiles", status_code=201)
    def create_profile(payload: NewProfile):
        name = normalize("NFKC", payload.name).strip()
        if not 1 <= len(name) <= 24 or any(category(c).startswith("C") for c in name):
            raise HTTPException(422, "请使用 1 到 24 个可见字符作为档案名称。")
        username = PREFIX + name.casefold()
        key = "learner-" + uuid4().hex
        with transaction(database) as db:
            added = db.execute(
                """INSERT INTO users (id,username,display_name) VALUES (?,?,?)
                ON CONFLICT(username) DO NOTHING""",
                (key, username, name),
            )
            if name == DEFAULT_NAME or not added.rowcount:
                raise HTTPException(409, "该档案名称已存在，请直接切换或换一个名称。")
        return {"id": key, "name": name}
