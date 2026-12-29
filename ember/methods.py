"""Project-only, moderated knowledge and Skill catalog, and ordinary handovers."""

import io
import json
import re
import zipfile
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from . import storage
from .core import Actor, access, audit, require_member
from .data import evidence_available

router = APIRouter(prefix="/projects/{project}", tags=["方法与交接"])


def _participant(a: Annotated[Actor, Depends(access)]) -> Actor:
    a.require("member")
    return a


Current = Annotated[Actor, Depends(_participant)]
SCHEMA = """
CREATE TABLE IF NOT EXISTS methods (
    project TEXT NOT NULL REFERENCES projects(id),
    id TEXT NOT NULL,
    version INTEGER NOT NULL,
    author TEXT NOT NULL REFERENCES members(id),
    kind TEXT NOT NULL CHECK(kind IN ('knowledge','skill')),
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    evidence TEXT NOT NULL,
    files TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending','published','rejected','retired')),
    reviewer TEXT REFERENCES members(id) CHECK(reviewer != author),
    comment TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    reviewed_at TEXT,
    PRIMARY KEY (project,id,version)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_pending_version
    ON methods(project,id) WHERE status='pending';
CREATE TABLE IF NOT EXISTS tasks (
    project TEXT NOT NULL REFERENCES projects(id),
    id TEXT PRIMARY KEY,
    author TEXT NOT NULL REFERENCES members(id),
    assignee TEXT NOT NULL REFERENCES members(id),
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','done')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE IF NOT EXISTS task_replies (
    task TEXT NOT NULL REFERENCES tasks(id),
    author TEXT NOT NULL REFERENCES members(id),
    action TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
"""

Version = Annotated[int, Path(ge=1, le=2**31 - 1)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180)]
Body = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12000)]
Evidence = Annotated[str, Field(pattern=r"^EV-[0-9A-F]{16}$")]


class Method(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    kind: Literal["knowledge", "skill"]
    title: Title
    body: Body
    evidence: list[Evidence] = Field(default_factory=list, max_length=50)
    files: dict[str, str] = Field(default_factory=dict, max_length=16)


class Moderation(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    checked: bool = Field(default=False, strict=True)
    comment: str | None = Field(default=None, min_length=1, max_length=4000)


def _check_files(data: Method) -> None:
    if data.kind == "knowledge" and data.files:
        raise HTTPException(422, "知识请仅引用证据编号")
    if data.kind == "skill" and not data.files.get("SKILL.md", "").strip():
        raise HTTPException(422, "缺少 SKILL.md")
    names = set()
    for name, text in data.files.items():
        if (
            not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,75}\.(md|txt|py|csv|json|toml)", name)
            or re.match(r"(?i)^(con|aux|prn|nul|com[0-9]|lpt[0-9])\.", name)
            or name.lower() in names
            or "\0" in text
        ):
            raise HTTPException(422, "Skill 仅接受单层、不重名的文本文件")
        names.add(name.lower())
    if sum(len(value.encode()) for value in data.files.values()) > 256 * 1024:
        raise HTTPException(413, "Skill 文件合计不得超过 256 KiB")


def _catalog(a: Actor, *, q="", key=None, version=None) -> list[dict]:
    # Keep unpublished text out of both search hits and ordinary version history.
    # Reviewer notes may themselves mention sensitive material and stay private.
    rows = a.db.execute(
        """
        SELECT id,version,author,kind,title,body,evidence,status,reviewer,created_at,reviewed_at,
               CASE WHEN :reviewer OR author=:actor THEN comment END AS comment,
               CASE WHEN :key IS NOT NULL AND status!='retired' THEN files END AS files
        FROM methods WHERE project=:project
          AND (status='published' OR author=:actor OR :reviewer)
          AND (:key IS NULL OR (id=:key AND version=:version))
          AND (instr(lower(title),lower(:q)) OR instr(lower(body),lower(:q)))
        ORDER BY rowid DESC
        """,
        {
            "project": a.project,
            "actor": a.id,
            "reviewer": "reviewer" in a.roles,
            "key": key,
            "version": version,
            "q": q,
        },
    )
    results = []
    for row in rows:
        record = dict(row)
        record["evidence"] = json.loads(record["evidence"])
        files = record.pop("files")
        if files:
            record["files"] = json.loads(files)
        results.append(record)
    return results


def _one(a: Actor, key: str, version: int) -> dict:
    result = _catalog(a, key=key, version=version)
    if not result:
        raise HTTPException(404, "条目不可用")
    return result[0]


@router.get("/methods")
def catalog(a: Current, q: str = Query("", max_length=180)):
    results = _catalog(a, q=q)
    audit(a.db, a.id, a.project, "method.list")
    return results


@router.get("/methods/{key}/{version}")
def inspect_method(key: str, version: Version, a: Current):
    result = _one(a, key, version)
    audit(a.db, a.id, a.project, "method.read", key, version)
    return result


@router.post("/methods")
def propose(data: Method, a: Current):
    _check_files(data)
    with a.transaction():
        storage.check_disk(a, len(data.model_dump_json().encode()))
        if not all(evidence_available(a, code) for code in data.evidence):
            raise HTTPException(403, "证据不可用")
        key, version = uuid4().hex, 1
        if data.id:
            prior = a.db.execute(
                """SELECT status,version FROM methods WHERE project=? AND id=? AND author=? AND kind=?
                   ORDER BY version DESC LIMIT 1""",
                (a.project, data.id, a.id, data.kind),
            ).fetchone()
            if not prior:
                raise HTTPException(404, "条目不可用")
            if prior["status"] == "pending":
                raise HTTPException(409, "已有待审版本")
            key, version = data.id, prior["version"] + 1
        a.db.execute(
            """INSERT INTO methods(project,id,version,author,kind,title,body,evidence,files)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                a.project,
                key,
                version,
                a.id,
                data.kind,
                data.title,
                data.body,
                json.dumps(data.evidence),
                json.dumps(data.files, ensure_ascii=False),
            ),
        )
        audit(a.db, a.id, a.project, "method.submit", key, version)
        return _one(a, key, version)


@router.post("/methods/{key}/{version}/{action}")
def moderate(
    key: str,
    version: Version,
    action: Literal["approve", "reject", "retire"],
    data: Moderation,
    a: Current,
):
    with a.transaction():
        a.require("reviewer")
        item = _one(a, key, version)
        if item["author"] == a.id:
            raise HTTPException(403, "不能审核自己提交的条目")
        if action == "retire":
            if item["kind"] != "skill" or item["status"] != "published":
                raise HTTPException(409, "此版本无法下架")
            a.db.execute(
                "UPDATE methods SET status='retired' WHERE project=? AND id=? AND version=?",
                (a.project, key, version),
            )
        else:
            if item["status"] != "pending":
                raise HTTPException(409, "版本状态已更新，请刷新")
            if action == "approve" and not data.checked:
                raise HTTPException(422, "请确认已检查读者范围、脱敏、脚本、依赖、网络、文件和样例")
            if action == "reject" and not data.comment:
                raise HTTPException(422, "请填写退回理由")
            a.db.execute(
                """UPDATE methods SET status=?,reviewer=?,comment=?,reviewed_at=(strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                   WHERE project=? AND id=? AND version=?""",
                (
                    "published" if action == "approve" else "rejected",
                    a.id,
                    data.comment,
                    a.project,
                    key,
                    version,
                ),
            )
        audit(a.db, a.id, a.project, f"method.{action}", key, version)
        return _one(a, key, version)


@router.get("/methods/{key}/{version}/download")
def download(key: str, version: Version, a: Current):
    item = _one(a, key, version)
    if item["kind"] != "skill" or item["status"] != "published":
        raise HTTPException(404, "该版本不可下载")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for filename, text in item["files"].items():
            archive.writestr(filename, text.encode())
        archive.comment = json.dumps({"project": a.project, "id": key, "version": version}).encode()
    audit(a.db, a.id, a.project, "skill.download", key, version)
    return Response(
        buffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="ember-{key}-v{version}.zip"'},
    )


class Task(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Title
    body: Body
    assignee: Title


class TaskUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: Body | None = None
    assignee: Title | None = None


def _tasks(a: Actor, key: str | None = None) -> list[dict]:
    rows = a.db.execute(
        """SELECT t.*,r.action,r.author AS reply_author,r.body AS reply_body,r.created_at AS reply_time
           FROM tasks t LEFT JOIN task_replies r ON r.task=t.id
           WHERE t.project=? AND (? IS NULL OR t.id=?) ORDER BY t.rowid DESC,r.rowid""",
        (a.project, key, key),
    )
    tasks = {}
    for row in rows:
        if row["id"] not in tasks:
            tasks[row["id"]] = {
                field: row[field]
                for field in ("id", "author", "assignee", "title", "body", "status", "created_at")
            }
            tasks[row["id"]]["replies"] = []
        if row["action"]:
            tasks[row["id"]]["replies"].append(
                {
                    "action": row["action"],
                    "author": row["reply_author"],
                    "body": row["reply_body"],
                    "created_at": row["reply_time"],
                }
            )
    return list(tasks.values())


@router.get("/tasks")
def tasks(a: Current):
    result = _tasks(a)
    audit(a.db, a.id, a.project, "task.list")
    return result


@router.post("/tasks")
def assign(data: Task, a: Current):
    with a.transaction():
        require_member(a.db, a.project, data.assignee, "member")
        key = uuid4().hex
        a.db.execute(
            "INSERT INTO tasks(project,id,author,assignee,title,body) VALUES (?,?,?,?,?,?)",
            (a.project, key, a.id, data.assignee, data.title, data.body),
        )
        audit(a.db, a.id, a.project, "task.assign", key)
        return _tasks(a, key)[0]


@router.post("/tasks/{key}/{action}")
def update(
    key: str,
    action: Literal["reply", "transfer", "complete"],
    data: TaskUpdate,
    a: Current,
):
    with a.transaction():
        task = a.db.execute(
            "SELECT status,assignee FROM tasks WHERE project=? AND id=?", (a.project, key)
        ).fetchone()
        if not task:
            raise HTTPException(404, "事项不可用")
        if task["status"] != "open":
            raise HTTPException(409, "事项已完成")
        if action != "reply" and task["assignee"] != a.id:
            raise HTTPException(403, "仅当前接手人可转交或完成")
        body = data.body
        if action == "transfer":
            if not data.assignee or data.assignee == a.id:
                raise HTTPException(422, "请选择另一位接手人")
            require_member(a.db, a.project, data.assignee, "member")
            a.db.execute("UPDATE tasks SET assignee=? WHERE id=?", (data.assignee, key))
            body = f"转交给 {data.assignee}。{body or ''}"
        elif not body:
            raise HTTPException(422, "请填写回复或结论")
        elif action == "complete":
            a.db.execute("UPDATE tasks SET status='done' WHERE id=?", (key,))
        a.db.execute(
            "INSERT INTO task_replies(task,author,action,body) VALUES (?,?,?,?)",
            (key, a.id, action, body),
        )
        audit(a.db, a.id, a.project, f"task.{action}", key)
        return _tasks(a, key)[0]
