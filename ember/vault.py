"""Optional Linux dataset sealer. The socket carries one object ID, never a path or manifest."""

import argparse
import hashlib
import json
import logging
import os
import re
import shutil
import socket
import sqlite3
import stat
import struct
import sys
import time
from contextlib import closing, contextmanager
from pathlib import Path

from fastapi import HTTPException

from .storage import QUOTA, check_headroom, directory, file_path


def _peer(conn):
    return struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]


def _private(folder, owner):
    info = folder.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != owner or info.st_mode & 0o022:
        raise PermissionError("固化目录必须由固化账号持有，其他账号不得拥有写权限")


def _connect(root: Path, address: str):
    if sys.platform != "linux" or not Path(address).is_absolute():
        raise PermissionError("固化服务需要 Linux 和绝对路径")
    datasets = root / "datasets"
    if os.access(datasets, os.W_OK):
        raise PermissionError("主服务不得持有原库写权限")
    owner = datasets.stat().st_uid
    _private(datasets, owner)
    _private(Path(address).parent, owner)
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        conn.settimeout(120)
        conn.connect(address)
        if _peer(conn) != owner or owner in (0, os.geteuid()):
            raise PermissionError("固化服务账号不匹配")
        return conn
    except BaseException:
        conn.close()
        raise


@contextmanager
def publication(a, uid, address):
    """Do not hold the application's SQLite writer lock during the copy."""
    try:
        with _connect(a.root, address) as conn:
            conn.sendall(uid.encode("ascii") + b"\n")
            if conn.recv(1) != b"R":
                raise HTTPException(409, "固化端未接受候选文件")
            conn.settimeout(5)
            with a.transaction():
                yield  # Recheck author, role, session, base version and slot before finalization.
                conn.sendall(b"C")
                if conn.recv(1) != b"S":
                    raise HTTPException(503, "固化未确认，请按候选编号核实")
    except OSError:
        raise HTTPException(503, "固化服务不可用，请核对候选状态")


def _manifest(root, uid):
    database = root / "ember.sqlite3"
    if database.is_symlink() or not database.is_file():
        raise PermissionError
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        row = db.execute(
            """SELECT u.manifest,u.size FROM uploads u
               JOIN members m ON m.id=u.author AND m.active=1 AND m.kind='maintenance'
               JOIN memberships r ON r.member=u.author AND r.project=u.project AND r.role='maintainer'
               WHERE u.id=? AND u.kind='dataset' AND u.reviewed=1 AND u.expires>?
                 AND u.size=u.received AND NOT EXISTS(SELECT 1 FROM objects WHERE id=u.id)""",
            (uid, time.time()),
        ).fetchone()
    if not row or not 0 <= row[1] <= QUOTA["dataset"]:
        raise PermissionError
    files = json.loads(row[0])
    if not 1 <= len(files) <= 64 or sum(f["size"] for f in files) != row[1]:
        raise ValueError
    for item in files:
        if (
            not re.fullmatch("[a-f0-9]{32}", item["id"])
            or item["size"] < 0
            or not re.fullmatch("[a-f0-9]{64}", item["sha256"])
        ):
            raise ValueError
    return files


@contextmanager
def _readers(source):
    # Pin both directories. A replaced pathname cannot redirect an in-progress copy.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open(source.parent, flags)
    try:
        folder = os.open(source.name, flags, dir_fd=parent)
        try:

            def read(fid):
                fd = os.open(fid, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
                return os.fdopen(fd, "rb")

            yield read
        finally:
            os.close(folder)
    finally:
        os.close(parent)


def _copy(read, target, item):
    digest = hashlib.sha256()
    remaining = item["size"]
    with read(item["id"]) as src, file_path(target, item["id"]).open("xb") as out:
        info = os.fstat(src.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != remaining:
            raise ValueError
        while chunk := src.read(1024 * 1024):
            remaining -= len(chunk)
            if remaining < 0:
                raise ValueError
            out.write(chunk)
            digest.update(chunk)
        if remaining or digest.hexdigest() != item["sha256"]:
            raise ValueError
        out.flush()
        os.fsync(out.fileno())


def _exchange(root: Path, conn):
    conn.settimeout(10)
    with conn.makefile("rb", buffering=0) as wire:
        request = wire.readline(34)
    if not re.fullmatch(rb"[a-f0-9]{32}\n", request):
        raise ValueError
    uid = request[:-1].decode("ascii")
    source = directory(root, "candidates", uid)
    target = directory(root, "datasets", uid)
    files = _manifest(root, uid)
    check_headroom(target.parent, sum(item["size"] for item in files))
    # Exclusive mkdir. Never rename onto an existing version, even an empty one.
    target.mkdir(mode=0o700)
    try:
        with _readers(source) as read:
            for item in files:
                _copy(read, target, item)
        if files != _manifest(root, uid):
            raise ValueError
        conn.sendall(b"R")
        if conn.recv(1) != b"C":
            raise ValueError
        for item in files:
            file_path(target, item["id"]).chmod(0o440)
        target.chmod(0o550)
    except BaseException:
        # Only the fresh, unsealed directory created above is eligible for cleanup.
        shutil.rmtree(target)
        raise
    conn.sendall(b"S")


def main():
    parser = argparse.ArgumentParser(description="Linux 独立数据固化服务")
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--socket", required=True, type=Path)
    parser.add_argument("--api-uid", required=True, type=int)
    args = parser.parse_args()
    if sys.platform != "linux" or not args.socket.is_absolute():
        parser.error("只支持 Linux 本机 Unix socket 绝对路径")
    if not os.geteuid() or args.api_uid <= 0 or os.geteuid() == args.api_uid:
        parser.error("请分别使用两个独立的非 root 账号")
    root = args.root.resolve(strict=True)
    if any(os.access(p, os.W_OK) for p in (root, root / "candidates", root / "ember.sqlite3")):
        parser.error("固化账号不可写实例根目录、候选区或数据库")
    _private(root / "datasets", os.geteuid())
    _private(args.socket.parent, os.geteuid())
    os.umask(0o027)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        server.bind(str(args.socket))
        try:
            args.socket.chmod(0o660)
            server.listen(8)
            while True:
                conn, _ = server.accept()
                with conn:
                    try:
                        if _peer(conn) != args.api_uid:
                            raise PermissionError
                        _exchange(root, conn)
                    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, HTTPException):
                        logging.getLogger(__name__).warning("固化请求未完成，请核对权限、清单和目录状态")
        finally:
            args.socket.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
