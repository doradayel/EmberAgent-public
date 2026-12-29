"""Shared authorization, storage connection and append-only application audit."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import BoundedSemaphore

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import HTTPException, Request

SCHEMA = """
CREATE TABLE IF NOT EXISTS instance(id TEXT PRIMARY KEY);
INSERT INTO instance SELECT lower(hex(randomblob(16))) WHERE NOT EXISTS (SELECT 1 FROM instance);
CREATE TABLE IF NOT EXISTS members(
    id TEXT PRIMARY KEY, login TEXT UNIQUE NOT NULL COLLATE NOCASE,
    name TEXT NOT NULL, password_hash TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
    kind TEXT NOT NULL CHECK(kind IN ('research','maintenance','admin','ops'))
);
CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS memberships(
    project TEXT REFERENCES projects(id), member TEXT REFERENCES members(id),
    role TEXT NOT NULL CHECK(role IN ('member','mentor','owner','reviewer','maintainer')),
    PRIMARY KEY(project,member,role)
);
CREATE TABLE IF NOT EXISTS sessions(
    digest TEXT PRIMARY KEY, member TEXT NOT NULL REFERENCES members(id), expires INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_member ON sessions(member);
CREATE TABLE IF NOT EXISTS audit(
    id INTEGER PRIMARY KEY, at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    actor TEXT, project TEXT, action TEXT NOT NULL, object_id TEXT, version TEXT,
    result TEXT NOT NULL, change TEXT
);
CREATE TABLE IF NOT EXISTS departures(
    member TEXT PRIMARY KEY REFERENCES members(id), teamwork_disabled INTEGER NOT NULL DEFAULT 0,
    teamwork_retested INTEGER NOT NULL DEFAULT 0, local_retested INTEGER NOT NULL DEFAULT 0,
    overleaf_reviewed INTEGER NOT NULL DEFAULT 0, copies_reviewed INTEGER NOT NULL DEFAULT 0
);
"""

hasher = PasswordHasher()
# Bound simultaneous password hashes on the small pilot host.
_password_workers = BoundedSemaphore(2)
_dummy_hash = hasher.hash("unbound")


def connect(root: Path) -> sqlite3.Connection:
    db = sqlite3.connect(
        root / "ember.sqlite3", isolation_level=None, check_same_thread=False, timeout=10
    )
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


@contextmanager
def write(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def audit(db, actor_id, project, action, object_id=None, version=None, result="ok", change=None):
    db.execute(
        "INSERT INTO audit(actor,project,action,object_id,version,result,change) VALUES(?,?,?,?,?,?,?)",
        (
            actor_id,
            project,
            action,
            object_id,
            version,
            result,
            json.dumps(change, ensure_ascii=False, sort_keys=True) if change is not None else None,
        ),
    )


def verify_password(db, member, password):
    row = db.execute("SELECT password_hash FROM members WHERE id=? AND active=1", (member,)).fetchone()
    try:
        with _password_workers:
            return hasher.verify(row[0] if row else _dummy_hash, password) and row is not None
    except (VerificationError, ValueError):
        return False


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def require_member(db, project, member, role=None):
    rows = db.execute(
        """SELECT role FROM memberships m JOIN members u ON u.id=m.member
        WHERE m.project=? AND m.member=? AND u.active=1""",
        (project, member),
    )
    roles = {r[0] for r in rows}
    if not roles or (role and role not in roles):
        raise HTTPException(403, "无权执行该操作")
    return roles


@dataclass
class Actor:
    root: Path
    db: sqlite3.Connection
    session: str
    project: str | None
    id: str = ""
    kind: str = ""
    roles: frozenset[str] = frozenset()

    def refresh(self):
        row = self.db.execute(
            """SELECT m.id,m.kind FROM sessions s JOIN members m ON m.id=s.member
            WHERE s.digest=? AND s.expires>? AND m.active=1""",
            (self.session, int(time.time())),
        ).fetchone()
        if not row:
            raise HTTPException(401, "请重新登录")
        self.id, self.kind = row
        if self.project is not None:
            self.roles = frozenset(require_member(self.db, self.project, self.id))

    def require(self, role):
        if role not in self.roles:
            raise HTTPException(403, "无权执行该操作")

    @contextmanager
    def transaction(self):
        with write(self.db):
            self.refresh()
            yield self.db


def access(request: Request):
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token or len(token) > 128:
        raise HTTPException(401, "请重新登录")
    root = request.app.state.root
    db = connect(root)
    a = Actor(root, db, digest(token), request.path_params.get("project"))
    try:
        try:
            a.refresh()
        finally:
            request.state.actor = a.id or None
        yield a
    finally:
        db.close()
