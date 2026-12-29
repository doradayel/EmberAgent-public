"""Storage for the pilot. Only server-generated IDs ever become path components."""

import hashlib
import logging
import os
import re
import shutil
import stat
import time
from contextlib import contextmanager
from pathlib import Path

from anyio import from_thread
from fastapi import HTTPException, Request
from starlette.requests import ClientDisconnect

from .core import Actor

MIB = 1024 * 1024
QUOTA = {"dataset": 2048 * MIB, "snapshot": 1024 * MIB}
SNAPSHOT_LIMIT = 50 * MIB
TTL = 3600


def vault_socket():
    # An explicitly configured but invalid socket must never fall back to local writes.
    return os.environ.get("EMBER_VAULT_SOCKET")


def directory(root: Path, area: str, uid: str) -> Path:
    if area not in ("datasets", "snapshots", "candidates") or not re.fullmatch("[0-9a-f]{32}", uid):
        raise HTTPException(403, "文件不可用")
    path = root / area / uid
    for entry in (path.parent, path):
        if entry.is_symlink() or entry.is_junction():
            raise HTTPException(403, "文件不可用")
    return path


def file_path(folder: Path, fid: str) -> Path:
    if not re.fullmatch("[0-9a-f]{32}", fid) or (folder / fid).is_symlink():
        raise HTTPException(403, "文件不可用")
    return folder / fid


def discard(root: Path, uid: str) -> None:
    """Never follows links, and only touches a single, server-assigned staging directory."""
    folder = directory(root, "candidates", uid)
    if folder.exists():
        try:
            shutil.rmtree(folder)
        except OSError:
            logging.getLogger(__name__).warning("清理候选目录失败 %s", uid)


def prune(a: Actor) -> None:
    # Commit retirement before touching disk. A failed new reservation must not resurrect old slots.
    with a.transaction():
        expired = a.db.execute(
            "DELETE FROM uploads WHERE expires<=? RETURNING id", (time.time(),)
        ).fetchall()
    for row in expired:
        discard(a.root, row["id"])


def check_capacity(a: Actor, kind: str, size: int) -> None:
    """Must run inside the same BEGIN IMMEDIATE as the upload reservation."""
    if kind == "snapshot" and size > SNAPSHOT_LIMIT:
        raise HTTPException(413, "单次快照上限为 50 MiB")
    used = a.db.execute(
        """SELECT coalesce(sum(size),0) FROM (
            SELECT size FROM objects WHERE project=? AND kind=?
            UNION ALL SELECT size FROM uploads WHERE project=? AND kind=?
        )""",
        (a.project, kind, a.project, kind),
    ).fetchone()[0]
    if used + size > QUOTA[kind]:
        raise HTTPException(413, "课题存储配额不足")
    check_disk(a, size, dataset_size=size if kind == "dataset" else 0)


def check_disk(a: Actor, size: int, *, dataset_size: int = 0) -> None:
    """Include outstanding reservations on this volume, across all projects."""
    pending = a.db.execute("SELECT coalesce(sum(size-received),0) FROM uploads").fetchone()[0]
    if vault_socket() is not None:
        extra = a.db.execute(
            "SELECT coalesce(sum(size),0) FROM uploads WHERE kind='dataset'"
        ).fetchone()[0]
        datasets = a.root / "datasets"
        if datasets.stat().st_dev == a.root.stat().st_dev:
            pending += extra + dataset_size
        elif dataset_size:
            check_headroom(datasets, extra + dataset_size)
    check_headroom(a.root, pending + size)


def check_headroom(folder, required):
    disk = shutil.disk_usage(folder)
    if (disk.total - disk.free + required) * 5 >= disk.total * 4:
        logging.getLogger(__name__).warning("预计磁盘占用达到 80%，拒绝上传")
        raise HTTPException(507, "预计磁盘占用达到 80%，已暂停上传")


def stream_file(request: Request, path: Path, expected: int) -> str:
    """A sync FastAPI worker reads one ASGI chunk at a time. No multipart spool or DB lock."""
    if request.headers.get("content-length", str(expected)) != str(expected):
        raise HTTPException(400, "文件大小不符")
    try:
        stream = path.open("xb")
    except FileExistsError:
        raise HTTPException(409, "该文件已上传或正在上传")
    chunks = request.stream()
    sha = hashlib.sha256()
    remaining = expected
    try:
        with stream:
            while (chunk := from_thread.run(anext, chunks, None)) is not None:
                remaining -= len(chunk)
                if remaining < 0:
                    raise HTTPException(413, "超过已预留的文件大小")
                stream.write(chunk)
                sha.update(chunk)
            if remaining:
                raise HTTPException(400, "文件大小不符")
        return sha.hexdigest()
    except ClientDisconnect:
        path.unlink(missing_ok=True)
        raise HTTPException(400, "上传中断，文件未保存")
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def verify_candidate(folder: Path, files: list[dict]) -> None:
    if any(not f["sha256"] for f in files):
        raise HTTPException(409, "文件尚未全部上传")
    if not folder.is_dir() or {p.name for p in folder.iterdir()} != {f["id"] for f in files}:
        raise HTTPException(409, "文件清单不符")
    for entry in files:
        path = file_path(folder, entry["id"])
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != entry["size"]:
            raise HTTPException(409, "文件校验失败")
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != entry["sha256"]:
                raise HTTPException(409, "文件校验失败")


@contextmanager
def publication(a: Actor, source: Path, target: Path):
    """Commit only after sealing. On a normal rollback, make the same reservation retryable."""
    address = vault_socket()
    if address is not None and target.parent == a.root / "datasets":
        from . import vault

        with vault.publication(a, target.name, address):
            yield
        discard(a.root, target.name)
        return
    moved = False
    try:
        with a.transaction():
            yield
            if target.exists():
                raise HTTPException(409, "不可覆盖已发布对象")
            source.rename(target)
            moved = True
            for path in target.iterdir():
                path.chmod(0o440)
            target.chmod(0o550)
    except BaseException:
        if moved:
            target.chmod(0o700)
            for path in target.iterdir():
                path.chmod(0o600)
            target.rename(source)
        raise
