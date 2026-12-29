"""Private, per-round Overleaf review records. No access to Overleaf itself."""

import hashlib
import json
import os
import re
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .core import Actor, access, audit, require_member

router = APIRouter(prefix="/projects/{project}/reviews", tags=["送审"])
Current = Annotated[Actor, Depends(access)]
SCHEMA = """
CREATE TABLE IF NOT EXISTS papers (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL REFERENCES projects(id),
    author TEXT NOT NULL REFERENCES members(id),
    closed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS review_rounds (
    paper_id TEXT NOT NULL REFERENCES papers(id),
    round INTEGER NOT NULL,
    mentor TEXT NOT NULL REFERENCES members(id),
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    label TEXT NOT NULL,
    question TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending','returned','correction','withdrawn','closed')),
    result_label TEXT,
    comment TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    decided_at TEXT,
    PRIMARY KEY (paper_id, round)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_pending_round
    ON review_rounds(paper_id) WHERE status='pending';
CREATE TABLE IF NOT EXISTS review_requests (
    project TEXT NOT NULL,
    actor TEXT NOT NULL,
    request_id TEXT NOT NULL,
    paper_id TEXT NOT NULL,
    round INTEGER NOT NULL,
    initial INTEGER NOT NULL,
    fingerprint TEXT NOT NULL,
    FOREIGN KEY (paper_id, round) REFERENCES review_rounds(paper_id, round),
    PRIMARY KEY (paper_id, actor, request_id)
);
-- The first submit has no server-assigned manuscript ID on the client yet.
CREATE UNIQUE INDEX IF NOT EXISTS first_submission
    ON review_requests(project,actor,request_id) WHERE initial=1;
"""

Label = Annotated[str, Field(min_length=1, max_length=120)]
Message = Annotated[str, Field(min_length=1, max_length=4000)]
RoundNumber = Annotated[int, Path(ge=1, le=2**31 - 1)]
Action = Literal["return", "correct", "withdraw", "close"]
STATES = {"return": "returned", "correct": "correction", "withdraw": "withdrawn", "close": "closed"}


class Request(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    request_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")


class Submission(Request):
    paper_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    mentor: Label
    title: str = Field(min_length=1, max_length=180)
    url: str = Field(max_length=512)
    label: Label
    question: Message

    @field_validator("url")
    @classmethod
    def ordinary_project(cls, value: str) -> str:
        host = os.getenv("EMBER_OVERLEAF_HOST", "www.overleaf.com")
        if not re.fullmatch(r"[a-zA-Z0-9.-]+(?::[0-9]{1,5})?", host) or not re.fullmatch(
            rf"https://{re.escape(host)}/project/[0-9a-fA-F]{{24}}/?", value
        ):
            raise ValueError("请使用已配置站点的普通 Overleaf 项目地址")
        return value


class Decision(Request):
    result_label: Label | None = None
    comment: Message | None = None


def _visible(a: Actor, *, paper_id=None, number=None, query="") -> list[dict]:
    # Filter before returning search results. Never include other rounds by association.
    rows = a.db.execute(
        """
        SELECT p.author, r.*,
               (SELECT json_group_array(request_id) FROM review_requests req
                WHERE req.paper_id=p.id AND req.round=r.round AND req.actor=:actor) AS request_ids
        FROM review_rounds r JOIN papers p ON p.id=r.paper_id
        WHERE p.project=:project
          AND (p.author=:actor OR (:mentor AND r.mentor=:actor AND r.status!='withdrawn'))
          AND (:paper IS NULL OR (p.id=:paper AND r.round=:number))
          AND (instr(lower(r.title),lower(:q)) OR instr(lower(r.label),lower(:q)))
        ORDER BY r.rowid DESC
        """,
        {
            "actor": a.id,
            "project": a.project,
            "mentor": "mentor" in a.roles,
            "paper": paper_id,
            "number": number,
            "q": query,
        },
    )
    return [dict(dict(row), request_ids=json.loads(row["request_ids"])) for row in rows]


def _one(a: Actor, paper_id: str, number: int) -> dict:
    rows = _visible(a, paper_id=paper_id, number=number)
    if not rows:
        raise HTTPException(404, "该轮次不可用")
    return rows[0]


@router.get("")
def reviews(a: Current, q: str = Query("", max_length=180)):
    result = _visible(a, query=q)
    audit(a.db, a.id, a.project, "review.list")
    return result


@router.get("/{paper_id}/{number}")
def review(paper_id: str, number: RoundNumber, a: Current):
    row = _one(a, paper_id, number)
    audit(a.db, a.id, a.project, "review.read", paper_id, number)
    return row


def _fingerprint(request: Request, action: str, number: int | None) -> str:
    payload = json.dumps([action, number, request.model_dump()], sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def _replay(a: Actor, paper_id: str | None, request_id: str, fingerprint: str) -> dict | None:
    row = a.db.execute(
        """SELECT paper_id, round, fingerprint FROM review_requests
           WHERE project=? AND actor=? AND request_id=?
             AND ((? IS NULL AND initial=1) OR paper_id=?)""",
        (a.project, a.id, request_id, paper_id, paper_id),
    ).fetchone()
    if not row:
        return None
    if row["fingerprint"] != fingerprint:
        raise HTTPException(409, "请求编号已用于其他操作")
    result = _one(a, row["paper_id"], row["round"])
    audit(a.db, a.id, a.project, "review.replay", row["paper_id"], row["round"])
    return result


def _finish(
    a: Actor, paper_id: str, number: int, action: str, request_id: str, fingerprint: str
) -> dict:
    a.db.execute(
        """INSERT INTO review_requests(project,actor,request_id,paper_id,round,initial,fingerprint)
           VALUES (?,?,?,?,?,?,?)""",
        (a.project, a.id, request_id, paper_id, number, action == "submit" and number == 1, fingerprint),
    )
    audit(a.db, a.id, a.project, f"review.{action}", paper_id, number)
    return _one(a, paper_id, number)


@router.post("")
def submit(data: Submission, a: Current):
    with a.transaction():
        a.require("member")
        if data.mentor == a.id:
            raise HTTPException(403, "作者不能审阅自己的稿件")
        require_member(a.db, a.project, data.mentor, "mentor")
        paper = None
        if data.paper_id:
            paper = a.db.execute(
                """SELECT p.closed, r.round, r.status FROM papers p
                   JOIN review_rounds r ON p.id=r.paper_id
                   WHERE p.id=? AND p.project=? AND p.author=? ORDER BY r.round DESC LIMIT 1""",
                (data.paper_id, a.project, a.id),
            ).fetchone()
            if not paper:
                raise HTTPException(404, "稿件不可用")
        fingerprint = _fingerprint(data, "submit", None)
        if prior := _replay(a, data.paper_id, data.request_id, fingerprint):
            return prior
        if paper:
            if paper["closed"] or paper["status"] not in ("withdrawn", "returned", "correction"):
                raise HTTPException(409, "当前不能新增轮次，请刷新")
            paper_id, number = data.paper_id, paper["round"] + 1
        else:
            paper_id, number = uuid4().hex, 1
            a.db.execute(
                "INSERT INTO papers(id,project,author) VALUES (?,?,?)", (paper_id, a.project, a.id)
            )
        a.db.execute(
            """INSERT INTO review_rounds(paper_id,round,mentor,title,url,label,question)
               VALUES (?,?,?,?,?,?,?)""",
            (paper_id, number, data.mentor, data.title, data.url, data.label, data.question),
        )
        return _finish(a, paper_id, number, "submit", data.request_id, fingerprint)


@router.post("/{paper_id}/{number}/{action}")
def decide(paper_id: str, number: RoundNumber, action: Action, data: Decision, a: Current):
    with a.transaction():
        # A concurrent withdrawal still yields a content-free 409 to the designated mentor.
        row = a.db.execute(
            """SELECT p.author,r.mentor,r.status FROM papers p
               JOIN review_rounds r ON p.id=r.paper_id
               WHERE p.project=? AND p.id=? AND r.round=?""",
            (a.project, paper_id, number),
        ).fetchone()
        if not row or a.id != row["author" if action == "withdraw" else "mentor"]:
            raise HTTPException(404, "该轮次不可用")
        if action != "withdraw":
            a.require("mentor")
        if (action != "withdraw") != bool(data.comment) or (action in ("return", "close")) != bool(
            data.result_label
        ):
            raise HTTPException(422, "请核对本操作要求的标签和意见")
        fingerprint = _fingerprint(data, action, number)
        if prior := _replay(a, paper_id, data.request_id, fingerprint):
            return prior
        if row["status"] != "pending":
            raise HTTPException(409, "轮次状态已更新，请刷新")
        a.db.execute(
            """UPDATE review_rounds SET status=?, result_label=?, comment=?, decided_at=(strftime('%Y-%m-%dT%H:%M:%fZ','now'))
               WHERE paper_id=? AND round=?""",
            (STATES[action], data.result_label, data.comment, paper_id, number),
        )
        if action == "close":
            a.db.execute("UPDATE papers SET closed=1 WHERE id=?", (paper_id,))
        return _finish(a, paper_id, number, action, data.request_id, fingerprint)
