"""Versioned data releases and explicitly selected, source-gated result snapshots."""

import json
import re
import secrets
import sqlite3
import time
import unicodedata
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, field_validator

from . import storage
from .core import Actor, access, audit, require_member, verify_password

router = APIRouter(prefix="/projects/{project}", tags=["数据与成果"])
Current = Annotated[Actor, Depends(access)]
SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(
    id TEXT PRIMARY KEY, project TEXT NOT NULL, author TEXT NOT NULL,
    metadata TEXT NOT NULL, UNIQUE(project,author,metadata)
);
CREATE TABLE IF NOT EXISTS objects(
    id TEXT PRIMARY KEY, project TEXT NOT NULL, author TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('dataset','snapshot')), size INTEGER NOT NULL,
    evidence TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL,
    dataset TEXT, version TEXT, reason TEXT, run_id TEXT REFERENCES runs(id),
    withdrawn INTEGER NOT NULL DEFAULT 0,
    UNIQUE(project,dataset,version)
);
CREATE TABLE IF NOT EXISTS files(
    id TEXT PRIMARY KEY, object_id TEXT NOT NULL REFERENCES objects(id),
    name TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL,
    UNIQUE(object_id,name)
);
CREATE TABLE IF NOT EXISTS grants(
    project TEXT NOT NULL, member TEXT NOT NULL, object_id TEXT NOT NULL REFERENCES objects(id),
    PRIMARY KEY(project,member,object_id)
);
CREATE TABLE IF NOT EXISTS recipients(
    object_id TEXT NOT NULL REFERENCES objects(id), member TEXT NOT NULL,
    PRIMARY KEY(object_id,member)
);
CREATE TABLE IF NOT EXISTS uploads(
    id TEXT PRIMARY KEY, project TEXT NOT NULL, author TEXT NOT NULL,
    kind TEXT NOT NULL, metadata TEXT NOT NULL, manifest TEXT NOT NULL,
    size INTEGER NOT NULL, received INTEGER NOT NULL DEFAULT 0,
    base_id TEXT, reviewed INTEGER NOT NULL DEFAULT 0, expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS pending_requests(
    project TEXT NOT NULL, author TEXT NOT NULL, request_id TEXT NOT NULL,
    upload TEXT NOT NULL UNIQUE REFERENCES uploads(id) ON DELETE CASCADE,
    PRIMARY KEY(project,author,request_id)
);
"""


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class FileSpec(Input):
    name: str = Field(min_length=1, max_length=120)
    size: int = Field(ge=0, le=2048 * storage.MIB)

    @field_validator("name")
    @classmethod
    def validate_name(cls, name: str) -> str:
        name = unicodedata.normalize("NFKC", name)
        if (
            name != name.strip()
            or name.endswith(".")
            or len(name) > 120
            or re.search(r'[\\/:*?"<>|]', name)
            or any(unicodedata.category(c).startswith("C") for c in name)
            or re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", name.split(".")[0].rstrip())
        ):
            raise ValueError("文件名无效")
        if re.search(
            r"(?i)\.(mp4|m4v|mkv|webm|mov|avi|flv|mpg|mpeg|wmv|m2ts|mts|mxf|yuv|3gp|"
            r"pt|pth|onnx|safetensors|ckpt|gguf|ggml|pkl|joblib|keras|tflite)$",
            name,
        ):
            raise ValueError("试点不接收视频和模型权重")
        return name


class Upload(Input):
    files: list[FileSpec] = Field(min_length=1, max_length=64)

    @field_validator("files")
    @classmethod
    def distinct_names(cls, files: list[FileSpec]) -> list[FileSpec]:
        if len({f.name.casefold() for f in files}) != len(files):
            raise ValueError("文件名重复")
        return files


Password = Annotated[SecretStr, Field(min_length=1, max_length=256)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class Dataset(Upload):
    dataset: ShortText
    version: str = Field(pattern=r"^v[1-9][0-9]{0,8}$")
    password: Password


class Snapshot(Upload):
    notes: str = Field(min_length=1, max_length=4000, pattern=r"\S")
    code: ShortText
    parameters: Text
    skills: Text
    sources: list[ShortText] = Field(min_length=1, max_length=32)
    recipients: list[ShortText] = Field(min_length=1, max_length=32)
    confirmed: bool

    @field_validator("confirmed")
    @classmethod
    def author_confirmed(cls, value: bool) -> bool:
        if not value:
            raise ValueError("须由作者确认分享")
        return value

    @field_validator("sources", "recipients")
    @classmethod
    def distinct_ids(cls, ids: list[str]) -> list[str]:
        if len(set(ids)) != len(ids):
            raise ValueError("不能重复选择")
        return ids


class Publication(Input):
    password: Password | None = None
    reason: Text | None = None
    confirmed: bool = False


class Grant(Input):
    read: bool


def _manifest(db: sqlite3.Connection, oid: str) -> list[dict]:
    return [
        dict(r)
        for r in db.execute(
            "SELECT id,name,size,sha256 FROM files WHERE object_id=? ORDER BY rowid", (oid,)
        )
    ]


def _granted(a: Actor, member: str, oid: str) -> bool:
    return (
        a.db.execute(
            """SELECT 1 FROM grants g JOIN objects o ON o.id=g.object_id AND o.project=g.project
           WHERE g.project=? AND g.member=? AND o.kind='dataset' AND o.id=?""",
            (a.project, member, oid),
        ).fetchone()
        is not None
    )


def _run(a: Actor, row: sqlite3.Row) -> dict:
    data = a.db.execute(
        "SELECT metadata FROM runs WHERE id=? AND project=? AND author=?",
        (row["run_id"], a.project, row["author"]),
    ).fetchone()
    if not data:
        raise HTTPException(403, "成果不可用")
    return json.loads(data[0])


def _readable(a: Actor, row: sqlite3.Row | None) -> bool:
    if not row or row["project"] != a.project or row["withdrawn"]:
        return False
    if row["kind"] == "dataset":
        return _granted(a, a.id, row["id"])
    if (
        row["author"] != a.id
        and not a.db.execute(
            "SELECT 1 FROM recipients WHERE object_id=? AND member=?", (row["id"], a.id)
        ).fetchone()
    ):
        return False
    sources = _run(a, row)["sources"]
    return bool(sources) and all(_granted(a, a.id, src) for src in sources)


def _describe(a: Actor, row: sqlite3.Row, *, available: bool = True) -> dict:
    obj = {k: row[k] for k in ("id", "author", "created_at")}
    obj["evidence"] = row["evidence"] if available else ""
    obj["files"] = _manifest(a.db, row["id"]) if available else []
    if row["kind"] == "dataset":
        obj.update({k: row[k] for k in ("dataset", "version", "reason")})
    else:
        obj.update(available=available, withdrawn=bool(row["withdrawn"]))
        obj["recipients"] = [
            r[0]
            for r in a.db.execute(
                "SELECT member FROM recipients WHERE object_id=? ORDER BY rowid", (row["id"],)
            )
        ]
        if available:
            obj.update(_run(a, row), run_id=row["run_id"])
            obj["source_versions"] = [
                dict(
                    a.db.execute(
                        "SELECT id,dataset,version FROM objects WHERE project=? AND id=?",
                        (a.project, src),
                    ).fetchone()
                )
                for src in obj["sources"]
            ]
        else:
            obj.update(notes="", code="", parameters="", skills="", sources=[], source_versions=[])
    return obj


def _by_evidence(a: Actor, evidence: str) -> sqlite3.Row | None:
    return a.db.execute(
        "SELECT * FROM objects WHERE project=? AND evidence=?", (a.project, evidence)
    ).fetchone()


def evidence_available(a: Actor, evidence: str) -> bool:
    return _readable(a, _by_evidence(a, evidence))


@router.get("/evidence/{evidence}")
def open_evidence(a: Current, evidence: str):
    with a.transaction():
        row = _by_evidence(a, evidence)
        if not _readable(a, row):
            raise HTTPException(403, "证据不可用")
        audit(a.db, a.id, a.project, "evidence.open", row["id"], row["version"])
        return {"kind": row["kind"], "object": _describe(a, row)}


@router.get("/datasets")
def datasets(a: Current, q: str = ""):
    with a.transaction():
        rows = a.db.execute(
            """SELECT o.* FROM objects o JOIN grants g ON g.object_id=o.id AND g.project=o.project
               WHERE g.member=? AND o.project=? AND o.kind='dataset' ORDER BY o.created_at DESC""",
            (a.id, a.project),
        )
        found = []
        for row in rows:
            item = _describe(a, row)
            names = [item["dataset"], item["version"], *(f["name"] for f in item["files"])]
            if any(q.casefold() in name.casefold() for name in names):
                found.append(item)
        audit(a.db, a.id, a.project, "dataset.search" if q else "dataset.list")
        return found


@router.get("/grants")
def grants(a: Current):
    with a.transaction():
        a.require("owner")
        result = []
        for row in a.db.execute(
            "SELECT id,dataset,version FROM objects WHERE project=? AND kind='dataset'", (a.project,)
        ):
            members = [
                r[0]
                for r in a.db.execute(
                    "SELECT member FROM grants WHERE project=? AND object_id=?", (a.project, row["id"])
                )
            ]
            item = dict(row, members=members)
            if a.id not in members:
                item["dataset"] = "版本编号 " + row["id"][:12]
            result.append(item)
        audit(a.db, a.id, a.project, "grant.list")
        return result


@router.put("/datasets/{oid}/grants/{member}")
def grant(a: Current, oid: str, member: str, body: Grant):
    with a.transaction():
        a.require("owner")
        require_member(a.db, a.project, member, "member")
        row = a.db.execute(
            "SELECT version FROM objects WHERE id=? AND kind='dataset' AND project=?", (oid, a.project)
        ).fetchone()
        if not row:
            raise HTTPException(403, "版本不可用")
        before = _granted(a, member, oid)
        if body.read:
            a.db.execute("INSERT OR IGNORE INTO grants VALUES (?,?,?)", (a.project, member, oid))
        else:
            a.db.execute(
                "DELETE FROM grants WHERE project=? AND member=? AND object_id=?",
                (a.project, member, oid),
            )
        audit(
            a.db,
            a.id,
            a.project,
            "grant.read",
            oid,
            row["version"],
            change={"member": member, "before": before, "after": body.read},
        )
        return {"read": body.read}


@router.get("/snapshots")
def snapshots(a: Current):
    with a.transaction():
        rows = a.db.execute(
            """SELECT * FROM objects WHERE project=? AND kind='snapshot'
               AND (author=? OR id IN (SELECT object_id FROM recipients WHERE member=?))
               ORDER BY created_at DESC""",
            (a.project, a.id, a.id),
        )
        result = []
        for row in rows:
            available = _readable(a, row)
            if available or row["author"] == a.id:
                result.append(_describe(a, row, available=available))
        audit(a.db, a.id, a.project, "snapshot.list")
        return result


@router.post("/snapshots/{oid}/withdraw")
def withdraw(a: Current, oid: str):
    with a.transaction():
        if not a.db.execute(
            """UPDATE objects SET withdrawn=1 WHERE kind='snapshot' AND project=? AND author=? AND id=?""",
            (a.project, a.id, oid),
        ).rowcount:
            raise HTTPException(403, "成果不可用")
        audit(a.db, a.id, a.project, "snapshot.withdraw", oid)
        return {"id": oid, "withdrawn": True}


def readable_file(a: Actor, fid: str):
    """Resolve a file only after checking its project, version and grants in the caller's transaction."""
    row = a.db.execute(
        """SELECT o.*,f.name AS filename,f.size AS length,f.sha256 FROM files f JOIN objects o ON f.object_id=o.id
           WHERE o.project=? AND f.id=?""",
        (a.project, fid),
    ).fetchone()
    if not _readable(a, row):
        raise HTTPException(403, "文件不可用")
    folder = storage.directory(a.root, row["kind"] + "s", row["id"])
    path = storage.file_path(folder, fid)
    if not path.is_file() or path.stat().st_size != row["length"]:
        raise HTTPException(404, "文件不可用")
    return row, path


@router.get("/files/{fid:path}")
def download(a: Current, fid: str, preview: bool = False):
    with a.transaction():
        row, path = readable_file(a, fid)
        audit(a.db, a.id, a.project, "file.preview" if preview else "file.download", fid, row["version"])
        if preview:
            with path.open("rb") as stream:
                return Response(stream.read(4096), media_type="application/octet-stream")
        return FileResponse(path, media_type="application/octet-stream", filename=row["filename"])


def _maintenance_actor(a: Current) -> Actor:
    a.require("maintainer")
    if a.kind != "maintenance":
        raise HTTPException(403, "请使用独立维护身份")
    return a


def _reauthenticate(a: Actor, password: SecretStr | None) -> None:
    if not password or not verify_password(a.db, a.id, password.get_secret_value()):
        raise HTTPException(403, "请使用独立维护身份重新认证")


def _base_version(a: Actor, metadata: dict) -> str | None:
    base = a.db.execute(
        """SELECT id, version FROM objects WHERE project=? AND kind='dataset' AND dataset=?
           ORDER BY CAST(substr(version,2) AS INTEGER) DESC LIMIT 1""",
        (a.project, metadata["dataset"]),
    ).fetchone()
    if base and int(base["version"][1:]) >= int(metadata["version"][1:]):
        raise HTTPException(409, "版本号必须大于最近发布版本")
    return base["id"] if base else None


def _check_sharing(a: Actor, metadata: dict) -> None:
    if a.id in metadata["recipients"]:
        raise HTTPException(400, "不能发给自己")
    for member in [a.id, *metadata["recipients"]]:
        require_member(a.db, a.project, member, "member")
        if not all(_granted(a, member, src) for src in metadata["sources"]):
            raise HTTPException(403, "来源不明或有成员缺少来源读取权限")


def _reserve(a: Actor, body: Dataset | Snapshot, request_id: str | None = None) -> dict:
    metadata = body.model_dump(exclude={"files", "password", "confirmed"})
    kind = "dataset" if isinstance(body, Dataset) else "snapshot"
    uid = secrets.token_hex(16)
    files = [dict(f.model_dump(), id=secrets.token_hex(16), sha256=None) for f in body.files]
    size = sum(f["size"] for f in files)
    storage.prune(a)
    with a.transaction():
        base = None
        if kind == "dataset":
            _maintenance_actor(a)
            base = _base_version(a, metadata)
        else:
            _check_sharing(a, metadata)
        storage.check_capacity(a, kind, size)
        a.db.execute(
            """INSERT INTO uploads(id,project,author,kind,metadata,manifest,size,base_id,expires)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                uid,
                a.project,
                a.id,
                kind,
                json.dumps(metadata),
                json.dumps(files),
                size,
                base,
                time.time() + storage.TTL,
            ),
        )
        if request_id:
            inserted = a.db.execute(
                "INSERT OR IGNORE INTO pending_requests VALUES(?,?,?,?)",
                (a.project, a.id, request_id, uid),
            )
            if not inserted.rowcount:
                raise HTTPException(409, "已有同编号暂存，请先核对状态")
        audit(a.db, a.id, a.project, f"{kind}.reserve", uid, metadata.get("version"))
        folder = storage.directory(a.root, "candidates", uid)
        folder.mkdir(parents=True, mode=0o700)
        if kind == "dataset" and storage.vault_socket() is not None:
            folder.chmod(0o750)
    return {"id": uid}


@router.post("/datasets")
def reserve_dataset(a: Annotated[Actor, Depends(_maintenance_actor)], body: Dataset):
    _reauthenticate(a, body.password)
    return _reserve(a, body)


@router.post("/snapshots")
def reserve_snapshot(
    a: Current,
    body: Snapshot,
    request_id: Annotated[str | None, Header(alias="X-Ember-Request", pattern="^[a-f0-9]{32}$")] = None,
):
    return _reserve(a, body, request_id)


@router.get("/pending-snapshots/{request_id}")
def pending_snapshot(a: Current, request_id: str):
    with a.transaction():
        a.require("member")
        pending = a.db.execute(
            "SELECT upload FROM pending_requests WHERE project=? AND author=? AND request_id=?",
            (a.project, a.id, request_id),
        ).fetchone()
        if not pending:
            raise HTTPException(404, "未找到本次暂存，请先核对快照记录")
        uid = _slot(a, pending[0])["id"]
        audit(a.db, a.id, a.project, "snapshot.pending", uid)
        return {"id": uid}


def _slot(a: Actor, uid: str) -> sqlite3.Row:
    row = a.db.execute(
        "SELECT * FROM uploads WHERE id=? AND project=? AND author=? AND expires>?",
        (uid, a.project, a.id, time.time()),
    ).fetchone()
    if not row:
        raise HTTPException(403, "上传不可用")
    metadata = json.loads(row["metadata"])
    if row["kind"] == "dataset":
        _maintenance_actor(a)
        if row["base_id"] != _base_version(a, metadata):
            raise HTTPException(409, "已发布其他更正，请重新提交并核对差异")
    else:
        _check_sharing(a, metadata)
    return row


@router.put("/uploads/{uid}/{index}")
def upload_file(a: Current, uid: str, index: int, request: Request):
    with a.transaction():
        row = _slot(a, uid)
        files = json.loads(row["manifest"])
        if not 0 <= index < len(files):
            raise HTTPException(400, "文件序号无效")
        entry = files[index]
        if entry["sha256"]:
            raise HTTPException(409, "该文件已上传")
        storage.check_capacity(a, row["kind"], 0)
    path = storage.file_path(storage.directory(a.root, "candidates", uid), entry["id"])
    try:
        sha = storage.stream_file(request, path, entry["size"])
    except FileNotFoundError:
        raise HTTPException(409, "上传已失效")
    except OSError:
        raise HTTPException(507, "无法写入候选文件，请联系运维")
    try:
        with a.transaction():
            files = json.loads(_slot(a, uid)["manifest"])
            if row["kind"] == "dataset" and storage.vault_socket() is not None:
                path.chmod(0o640)
            files[index]["sha256"] = sha
            a.db.execute(
                "UPDATE uploads SET manifest=?,received=received+?,expires=? WHERE id=?",
                (json.dumps(files), entry["size"], time.time() + storage.TTL, uid),
            )
            audit(a.db, a.id, a.project, "upload.file", entry["id"])
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return {"sha256": sha}


def _diff(previous: list[dict], current: list[dict]) -> list[dict]:
    def signatures(files):
        return {f["name"]: {"size": f["size"], "sha256": f["sha256"]} for f in files}

    old, new = signatures(previous), signatures(current)
    return [
        {"name": name, "before": old.get(name), "after": new.get(name)}
        for name in sorted(old.keys() | new.keys())
        if old.get(name) != new.get(name)
    ]


@router.get("/uploads/{uid}")
def inspect_upload(a: Current, uid: str):
    with a.transaction():
        row = _slot(a, uid)
        files = json.loads(row["manifest"])
        changes = []
        if row["kind"] == "dataset" and all(f["sha256"] for f in files):
            changes = _diff(_manifest(a.db, row["base_id"]), files)
            a.db.execute("UPDATE uploads SET reviewed=1 WHERE id=?", (uid,))
        audit(a.db, a.id, a.project, "upload.inspect", uid)
        return {"id": uid, "files": files, "changes": changes}


@router.delete("/uploads/{uid}")
def cancel_upload(a: Current, uid: str):
    # The author can free a reservation even after a source grant has been removed.
    with a.transaction():
        if not a.db.execute(
            "DELETE FROM uploads WHERE id=? AND project=? AND author=?", (uid, a.project, a.id)
        ).rowcount:
            raise HTTPException(403, "上传不可用")
        audit(a.db, a.id, a.project, "upload.cancel", uid)
    storage.discard(a.root, uid)
    return {"id": uid}


def _register(a: Actor, row: sqlite3.Row, files: list[dict], reason: str | None) -> dict:
    uid, kind = row["id"], row["kind"]
    metadata = json.loads(row["metadata"])
    recipients = metadata.pop("recipients", [])
    run_id = None
    if kind == "snapshot":
        content = json.dumps(metadata, sort_keys=True)
        a.db.execute(
            "INSERT OR IGNORE INTO runs VALUES(?,?,?,?)",
            (secrets.token_hex(16), a.project, a.id, content),
        )
        run_id = a.db.execute(
            "SELECT id FROM runs WHERE project=? AND author=? AND metadata=?", (a.project, a.id, content)
        ).fetchone()[0]
    published = a.db.execute(
        """INSERT INTO objects(id,project,author,kind,size,evidence,created_at,dataset,version,reason,run_id)
           VALUES(?,?,?,?,?,?,?,?,?,?,?) RETURNING *""",
        (
            uid,
            a.project,
            a.id,
            kind,
            row["size"],
            "EV-" + secrets.token_hex(8).upper(),
            datetime.now(UTC).isoformat(),
            metadata.get("dataset"),
            metadata.get("version"),
            reason if kind == "dataset" else None,
            run_id,
        ),
    ).fetchone()
    a.db.executemany(
        "INSERT INTO files VALUES(?,?,?,?,?)",
        [(f["id"], uid, f["name"], f["size"], f["sha256"]) for f in files],
    )
    a.db.executemany("INSERT INTO recipients VALUES(?,?)", [(uid, member) for member in recipients])
    a.db.execute("DELETE FROM uploads WHERE id=?", (uid,))
    audit(a.db, a.id, a.project, f"{kind}.publish", uid, metadata.get("version"))
    return _describe(a, published)


@router.post("/uploads/{uid}/publish")
def publish(a: Current, uid: str, body: Publication):
    row = _slot(a, uid)
    if row["kind"] == "dataset":
        _reauthenticate(a, body.password)
        if not body.reason or not body.confirmed or not row["reviewed"]:
            raise HTTPException(409, "请先核对全部差异、填写更正理由并确认")
    files = json.loads(row["manifest"])
    source = storage.directory(a.root, "candidates", uid)
    target = storage.directory(a.root, row["kind"] + "s", uid)
    try:
        # Hash outside the write transaction. A complete manifest is immutable through the API.
        storage.verify_candidate(source, files)
        with storage.publication(a, source, target):
            row = _slot(a, uid)
            if json.loads(row["manifest"]) != files:
                raise HTTPException(409, "候选清单已变更")
            return _register(a, row, files, body.reason)
    except FileNotFoundError:
        raise HTTPException(409, "候选文件已失效")
    except OSError:
        raise HTTPException(507, "无法固化文件，请联系运维")
