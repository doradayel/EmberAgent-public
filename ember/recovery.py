"""Consistent copies of SQLite and immutable published files, always into a new directory."""

import hashlib
import json
import shutil
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from .core import audit, connect, write
from .storage import directory, file_path

DB = "ember.sqlite3"


def _sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _new_target(source: Path, target: Path):
    if not (source / DB).is_file() or (source / ".incomplete").exists():
        raise ValueError("源数据库缺失或不完整")
    if target.resolve().is_relative_to(source.resolve()):
        raise ValueError("副本须位于实例目录外")
    target.mkdir(mode=0o700, parents=True, exist_ok=False)
    (target / ".incomplete").touch()


def _verify(db):
    if (
        db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
        or db.execute("PRAGMA foreign_key_check").fetchone()
    ):
        raise ValueError("数据库完整性校验失败")
    rows = db.execute("SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'")
    counts = {}
    for (table,) in rows:
        if not table.isidentifier():
            raise ValueError("数据库表名无效")
        counts[table] = db.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
    return counts


def _copy_files(db, source, target):
    total = 0
    for oid, kind, expected in db.execute("SELECT id,kind,size FROM objects"):
        folder = directory(target, kind + "s", oid)
        folder.mkdir(mode=0o700, parents=True)
        size = 0
        files = db.execute("SELECT id,size,sha256 FROM files WHERE object_id=?", (oid,)).fetchall()
        if not files:
            raise ValueError("缺少已发布文件清单")
        for fid, length, checksum in files:
            src = file_path(directory(source, kind + "s", oid), fid)
            dst = file_path(folder, fid)
            if not src.is_file() or src.stat().st_size != length:
                raise ValueError(f"文件大小不符 {fid}")
            shutil.copyfile(src, dst)
            if _sha(dst) != checksum:
                raise ValueError(f"文件校验失败 {fid}")
            dst.chmod(0o440)
            total += 1
            size += length
        if size != expected:
            raise ValueError("对象大小不符")
        folder.chmod(0o550)
    return total


def backup(root: Path, target: Path):
    _new_target(root, target)
    (target / ".backup").touch()
    with closing(connect(root)) as source, closing(connect(target)) as copy:
        audit(source, "operator", None, "backup.start")
        source.backup(copy)
        # Online copy fixes the set of object IDs. Published directories never change in place.
        copy.execute("PRAGMA journal_mode=DELETE")
        with write(copy):
            copy.execute("DELETE FROM sessions")
            copy.execute("DELETE FROM uploads")
        copy.execute("VACUUM")
        counts = _verify(copy)
        files = _copy_files(copy, root, target)
        audit(source, "operator", None, "backup.finish")
    manifest = {
        "utc": datetime.now(UTC).isoformat(),
        "counts": counts,
        "files": files,
        "sha256": _sha(target / DB),
    }
    (target / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (target / ".incomplete").unlink()
    return manifest


def _restrict(db):
    # Require a common lineage and a trusted, current reference. Never copy broader grants from it.
    instance = db.execute("SELECT id FROM instance").fetchone()[0]
    if not db.execute("SELECT 1 FROM live.instance WHERE id=?", (instance,)).fetchone():
        raise ValueError("实例不匹配")
    if db.execute("SELECT * FROM audit EXCEPT SELECT * FROM live.audit LIMIT 1").fetchone():
        raise ValueError("撤权依据早于备份或不属于同一历史")
    db.execute("""UPDATE members SET active=0 WHERE NOT EXISTS(
        SELECT 1 FROM live.members u WHERE u.id=members.id AND u.active=1
        AND u.login=members.login AND u.kind=members.kind AND u.password_hash=members.password_hash)""")
    for table, fields in (
        ("memberships", "project,member,role"),
        ("grants", "project,member,object_id"),
    ):
        db.execute(f"""DELETE FROM {table} WHERE ({fields}) NOT IN (SELECT {fields} FROM live.{table})
            OR member NOT IN (SELECT id FROM members WHERE active=1)""")
    db.execute("""UPDATE objects SET withdrawn=1 WHERE kind='snapshot' AND NOT EXISTS(
        SELECT 1 FROM live.objects x WHERE x.id=objects.id AND x.withdrawn=0)""")
    db.execute("""UPDATE methods SET status='retired' WHERE status='published' AND NOT EXISTS(
        SELECT 1 FROM live.methods m WHERE m.id=methods.id AND m.version=methods.version
        AND m.project=methods.project AND m.status='published')""")
    db.execute("""INSERT OR REPLACE INTO departures SELECT * FROM live.departures
                  WHERE member IN (SELECT id FROM members)""")
    # Any pending decision taken after the recovery point, or a missing round, closes access
    # until the author and operator reconcile it. Do not reissue a later round number.
    db.execute("""UPDATE review_rounds SET status='withdrawn' WHERE NOT EXISTS(
        SELECT 1 FROM live.review_rounds r WHERE r.paper_id=review_rounds.paper_id
        AND r.round=review_rounds.round AND r.status=review_rounds.status)""")
    db.execute("""UPDATE papers SET closed=1 WHERE NOT EXISTS(
        SELECT 1 FROM live.papers p WHERE p.id=papers.id AND p.closed=0)
        OR EXISTS(SELECT 1 FROM live.review_rounds r WHERE r.paper_id=papers.id
          AND r.round>(SELECT max(round) FROM review_rounds WHERE paper_id=papers.id))""")


def restore(source: Path, target: Path, current: Path | None = None):
    if (source / ".incomplete").exists() or not (source / ".backup").is_file():
        raise ValueError("请使用已完成的备份目录")
    if current and ((current / ".incomplete").exists() or (current / "manifest.json").exists()):
        raise ValueError("不能用未完成的实例或备份作为撤权依据")
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    _new_target(source, target)
    shutil.copyfile(source / DB, target / DB)
    if _sha(target / DB) != manifest["sha256"]:
        raise ValueError("数据库校验失败")
    with closing(sqlite3.connect(target / DB, isolation_level=None, uri=True)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        if _verify(db) != manifest["counts"] or _copy_files(db, source, target) != manifest["files"]:
            raise ValueError("还原清单不匹配")
        if current:
            if current.resolve() == source.resolve() or (current / ".backup").exists():
                raise ValueError("不可用备份自身作为最新撤权依据")
            db.execute(
                "ATTACH DATABASE ? AS live", ((current / DB).resolve(strict=True).as_uri() + "?mode=ro",)
            )
            if (
                db.execute("PRAGMA live.integrity_check").fetchone()[0] != "ok"
                or db.execute("PRAGMA live.foreign_key_check").fetchone()
            ):
                raise ValueError("撤权依据完整性校验失败")
        with write(db):
            db.execute("DELETE FROM sessions")
            db.execute("DELETE FROM uploads")
            if current:
                _restrict(db)
            else:
                db.execute("UPDATE members SET active=0")
            audit(db, "operator", None, "restore.reconciled" if current else "restore.locked")
        counts = _verify(db)
        active = db.execute("SELECT COUNT(*) FROM members WHERE active=1").fetchone()[0]
    (target / ".incomplete").unlink()
    return {"active_accounts": active, "counts": counts, "files": manifest["files"]}
