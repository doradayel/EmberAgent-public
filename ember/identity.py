"""Independent pilot accounts. No client-supplied identity or role headers."""

import secrets
import time
from contextlib import closing
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from .core import Actor, access, audit, connect, digest, hasher, verify_password, write

router = APIRouter()
Current = Annotated[Actor, Depends(access)]
SESSION_SECONDS = 8 * 3600


def register(db, operator, member, name, kind, password, login=None):
    if len(password) < 12 or len(password) > 256:
        raise ValueError("密码长度应为 12 至 256 个字符")
    login = login or member
    if db.execute(
        "SELECT 1 FROM members WHERE id COLLATE NOCASE IN (?,?) OR login IN (?,?)",
        (member, login, member, login),
    ).fetchone():
        raise ValueError("成员编号或登录名与现有绑定冲突")
    db.execute(
        "INSERT INTO members(id,login,name,kind,password_hash) VALUES(?,?,?,?,?)",
        (member, login, name, kind, hasher.hash(password)),
    )
    audit(
        db,
        operator,
        None,
        "account.register",
        member,
        change={"before": None, "after": {"kind": kind, "login": login}},
    )


def projects(db, member):
    result = {}
    for pid, name, role in db.execute(
        """SELECT p.id,p.name,m.role FROM projects p JOIN memberships m ON m.project=p.id
        WHERE m.member=? ORDER BY p.id,m.role""",
        (member,),
    ):
        result.setdefault(pid, {"id": pid, "name": name, "roles": []})["roles"].append(role)
    return list(result.values())


def identity(db, member):
    name = db.execute("SELECT name FROM members WHERE id=?", (member,)).fetchone()[0]
    return {"id": member, "name": name, "projects": projects(db, member)}


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=96)
    password: SecretStr = Field(min_length=1, max_length=256)


@router.post("/login")
def login(body: Credentials, request: Request):
    with closing(connect(request.app.state.root)) as db:
        user = db.execute(
            "SELECT id,password_hash FROM members WHERE login=?", (body.username,)
        ).fetchone()
        member = user["id"] if user else None
        request.state.actor = member
        if not verify_password(db, member, body.password.get_secret_value()):
            raise HTTPException(401, "账号或密码无效")
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        with write(db):
            if not db.execute(
                "SELECT 1 FROM members WHERE active=1 AND id=? AND password_hash=?",
                (member, user["password_hash"]),
            ).fetchone():
                raise HTTPException(401, "账号或密码无效")
            db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
            db.execute(
                "INSERT INTO sessions VALUES(?,?,?)", (digest(token), member, now + SESSION_SECONDS)
            )
            audit(db, member, None, "login")
            return {**identity(db, member), "token": token}


@router.post("/logout")
def logout(a: Current):
    with a.transaction():
        a.db.execute("DELETE FROM sessions WHERE digest=?", (a.session,))
        audit(a.db, a.id, None, "logout")
    return {"ok": True}


@router.get("/me")
def me(a: Current):
    audit(a.db, a.id, None, "identity.read")
    return identity(a.db, a.id)


@router.get("/projects/{project}/members")
def members(a: Current):
    result = {}
    for member, name, role in a.db.execute(
        """SELECT u.id,u.name,m.role FROM memberships m JOIN members u ON u.id=m.member
        WHERE m.project=? AND u.active=1 ORDER BY u.id,m.role""",
        (a.project,),
    ):
        result.setdefault(member, {"id": member, "name": name, "roles": []})["roles"].append(role)
    audit(a.db, a.id, a.project, "member.list")
    return list(result.values())


class Assignment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    roles: set[Literal["mentor", "member", "reviewer", "maintainer"]]


def revoke_grants(db, operator, member, project=None):
    for p, obj, version in db.execute(
        "SELECT g.project,g.object_id,o.version FROM grants g JOIN objects o ON o.id=g.object_id WHERE g.member=? AND (? IS NULL OR g.project=?)",
        (member, project, project),
    ).fetchall():
        db.execute("DELETE FROM grants WHERE member=? AND project=? AND object_id=?", (member, p, obj))
        audit(
            db,
            operator,
            p,
            "grant.revoke",
            obj,
            version,
            change={"member": member, "before": True, "after": False},
        )


@router.put("/projects/{project}/members/{member}")
def assign(member: str, body: Assignment, a: Current):
    with a.transaction():
        a.require("owner")
        row = a.db.execute("SELECT kind FROM members WHERE id=? AND active=1", (member,)).fetchone()
        before = {
            r[0]
            for r in a.db.execute(
                "SELECT role FROM memberships WHERE member=? AND project=?", (member, a.project)
            )
        }
        if not row or row[0] in ("ops", "admin") or "owner" in before or member == a.id:
            raise HTTPException(403, "无法变更该成员")
        if body.roles:
            if row[0] == "maintenance":
                if body.roles != {"maintainer"}:
                    raise HTTPException(403, "维护账号需独立使用")
            elif "maintainer" in body.roles:
                raise HTTPException(403, "请使用独立维护账号")
            else:
                body.roles.add("member")
        else:
            revoke_grants(a.db, a.id, member, a.project)
            for table in ("mcp_reads", "mcp_tokens"):
                a.db.execute(
                    f"""DELETE FROM {table} WHERE project=? AND
                             session IN (SELECT digest FROM sessions WHERE member=?)""",
                    (a.project, member),
                )
            a.db.execute(
                "UPDATE uploads SET expires=0 WHERE project=? AND author=?", (a.project, member)
            )
        a.db.execute("DELETE FROM memberships WHERE member=? AND project=?", (member, a.project))
        a.db.executemany(
            "INSERT INTO memberships(project,member,role) VALUES(?,?,?)",
            [(a.project, member, r) for r in body.roles],
        )
        audit(
            a.db,
            a.id,
            a.project,
            "member.assign",
            member,
            change={"before": sorted(before), "after": sorted(body.roles)},
        )
    return {"roles": sorted(body.roles)}


@router.post("/admin/members/{member}/disable")
def disable(member: str, a: Current):
    with a.transaction():
        if a.kind != "admin" or member == a.id:
            raise HTTPException(403, "无权停用该账号")
        changed = a.db.execute(
            "UPDATE members SET active=0 WHERE id=? AND kind IN ('research','maintenance') AND active=1",
            (member,),
        )
        if not changed.rowcount:
            raise HTTPException(403, "无权停用该账号")
        a.db.execute("DELETE FROM sessions WHERE member=?", (member,))
        a.db.execute("UPDATE uploads SET expires=0 WHERE author=?", (member,))
        revoke_grants(a.db, a.id, member)
        a.db.execute("INSERT INTO departures(member) VALUES(?)", (member,))
        audit(a.db, a.id, None, "account.disable", member, change={"before": True, "after": False})
    return {"ok": True, "complete": False}


class Checks(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    teamwork_disabled: bool
    teamwork_retested: bool
    local_retested: bool
    overleaf_reviewed: bool
    copies_reviewed: bool
    chat_reviewed: bool = False
    skills_reviewed: bool = False


@router.put("/admin/members/{member}/departure")
def record_checks(member: str, body: Checks, a: Current):
    with a.transaction():
        before = a.db.execute("SELECT * FROM departures WHERE member=?", (member,)).fetchone()
        if a.kind != "admin" or not before:
            raise HTTPException(403, "无法记录核验")
        checks = body.model_dump()
        # Preserve the old aggregate column for restored v0.1 databases.
        local_files = all(checks[k] for k in ("copies_reviewed", "chat_reviewed", "skills_reviewed"))
        a.db.execute(
            """UPDATE departures SET teamwork_disabled=?, teamwork_retested=?, local_retested=?,
                   overleaf_reviewed=?, copies_reviewed=? WHERE member=?""",
            (
                body.teamwork_disabled,
                body.teamwork_retested,
                body.local_retested,
                body.overleaf_reviewed,
                local_files,
                member,
            ),
        )
        audit(
            a.db,
            a.id,
            None,
            "account.departure",
            member,
            change={"before": dict(before), "after": checks},
        )
    return {"complete": all(checks.values()), "checks": checks}


@router.get("/ops/audit")
def events(a: Current, after: int = 0):
    if a.kind != "ops":
        raise HTTPException(403, "仅运维可查审计")
    result = [
        dict(row)
        for row in a.db.execute("SELECT * FROM audit WHERE id>? ORDER BY id LIMIT 500", (after,))
    ]
    audit(a.db, a.id, None, "audit.read")
    return result
