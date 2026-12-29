"""Local password resets for the marked simulation and its approved trial group."""

import getpass
import json
import os
import re
import sqlite3
import sys
import warnings
from contextlib import closing
from pathlib import Path

from argon2.exceptions import Argon2Error, VerifyMismatchError

from ember.core import audit, hasher, write
from ember.demo import USERS

ROOT = Path("/srv/ember-demo")
MARKER = Path("/etc/ember-demo/synthetic")
USAGE = "python -B -m tools.pilot_password ACCOUNT [--stdin]"
IDENTIFIER = re.compile(r"[a-z][a-z0-9_-]{0,63}")


class Refused(Exception):
    """Only fixed messages go to the terminal."""


class UnknownAccount(Refused):
    pass


def _marker():
    if not MARKER.is_file() or MARKER.resolve(strict=True) != MARKER:
        raise Refused("未找到有效的模拟实例标记。")
    with MARKER.open("rb") as stream:
        value = stream.read(35)
    if not re.fullmatch(rb"[0-9a-f]{32}(?:\r?\n)?", value):
        raise Refused("模拟实例标记格式无效。")
    return value.strip().decode("ascii")


def _trial_group(instance):
    # Installed alongside the root-managed instance marker, outside the writable database.
    path = MARKER.with_name("trial-group.json")
    if path.is_symlink():
        raise Refused("试用组清单无效。")
    if not path.exists():
        return set(), set(), set()
    if not path.is_file() or path.resolve(strict=True) != path or path.stat().st_size > 65536:
        raise Refused("试用组清单无效。")
    group = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(group, dict) or set(group) != {"instance", "project", "owner", "members"}:
        raise Refused("试用组清单无效。")
    project, owner, members = group["project"], group["owner"], group["members"]
    if (
        group["instance"] != instance
        or not isinstance(members, list)
        or not all(isinstance(v, str) and IDENTIFIER.fullmatch(v) for v in [project, *members])
        or project in ("lab", "control")
        or owner not in members
        or len(set(members)) != len(members)
        or set(members).intersection(USERS)
    ):
        raise Refused("试用组与模拟实例不匹配。")
    accounts = {(uid, uid, "research") for uid in members}
    roles = {(project, uid, "member") for uid in members}
    roles.add((project, owner, "owner"))
    return accounts, {(project,)}, roles


def _check(connection, member):
    db = connection.cursor()
    db.row_factory = None
    instance = _marker()
    if db.execute("SELECT id FROM instance").fetchall() != [(instance,)]:
        raise Refused("模拟实例或账号不匹配。")
    extra_accounts, extra_projects, extra_roles = _trial_group(instance)
    if member not in USERS and (member, member, "research") not in extra_accounts:
        raise UnknownAccount("账号未登记。")
    accounts = {(uid, uid, kind) for uid, (_, kind, _, _) in USERS.items()}
    roles = {(project, uid, role) for uid, (_, _, project, items) in USERS.items() for role in items}
    if (
        len(accounts) != 7
        or set(db.execute("SELECT id,login,kind FROM members")) != accounts | extra_accounts
        or set(db.execute("SELECT id FROM projects")) != {("lab",), ("control",)} | extra_projects
        or set(db.execute("SELECT project,member,role FROM memberships")) != roles | extra_roles
    ):
        raise Refused("账号或课题角色与模拟配置不一致。")
    if not db.execute("SELECT 1 FROM members WHERE id=? AND active=1", (member,)).fetchone():
        raise Refused("账号已停用，未更改。")


def _password(piped):
    if piped:
        if sys.stdin.isatty():
            raise Refused("请通过管道提供 JSON 字符串，或使用默认的隐藏输入。")
        raw = sys.stdin.buffer.readline(4097)
        # sudo -S consumes CR from a Windows CRLF admin line and can leave the LF behind.
        if raw == b"\n":
            raw = sys.stdin.buffer.readline(4097)
        if len(raw) > 4096:
            raise Refused("输入过长。")
        value = json.loads(raw.decode("utf-8"))
    else:
        if not sys.stdin.isatty():
            raise Refused("请使用交互终端，或指定 --stdin 通过管道提供 JSON 字符串。")
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            value = getpass.getpass("新密码 ")
            if value != getpass.getpass("再次输入新密码 "):
                raise Refused("两次输入不一致。")
    if not isinstance(value, str) or not 12 <= len(value) <= 256:
        raise Refused("新密码长度应为 12 至 256 个字符。")
    value.encode("utf-8", "strict")
    return value


def _change(member, piped):
    database = ROOT / "ember.sqlite3"
    _marker()
    if (
        not database.is_file()
        or database.resolve(strict=True) != database
        or (ROOT / ".backup").exists()
        or (ROOT / ".incomplete").exists()
    ):
        raise Refused("未找到有效的模拟实例。")
    # mode=rw cannot initialize a database. Never hold the writer lock during human input.
    with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True, isolation_level=None)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        _check(db, member)
        value = _password(piped)
        with write(db):
            _check(db, member)
            # Check other accounts including disabled ones. Never request the target's old hash.
            for (encoded,) in db.execute("SELECT password_hash FROM members WHERE id<>?", (member,)):
                try:
                    if hasher.verify(encoded, value):
                        raise Refused("新密码不能与其他模拟账号重复。")
                except VerifyMismatchError:
                    continue
            db.execute(
                "UPDATE members SET password_hash=? WHERE id=? AND active=1",
                (hasher.hash(value), member),
            )
            tokens = db.execute(
                "DELETE FROM mcp_tokens WHERE session IN (SELECT digest FROM sessions WHERE member=?)",
                (member,),
            ).rowcount
            sessions = db.execute("DELETE FROM sessions WHERE member=?", (member,)).rowcount
            actor = f"local-uid-{os.getuid()}" if hasattr(os, "getuid") else "local-operator"
            audit(
                db,
                actor,
                None,
                "account.password_reset",
                member,
                change={"sessions_revoked": sessions, "mcp_tokens_revoked": tokens},
            )


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args in (["-h"], ["--help"]):
        print(USAGE)
        return 0
    piped = "--stdin" in args
    if piped:
        args.remove("--stdin")
    if len(args) != 1 or not IDENTIFIER.fullmatch(args[0]):
        print(USAGE, file=sys.stderr)
        return 2
    try:
        _change(args[0], piped)
    except UnknownAccount as error:
        print(str(error), file=sys.stderr)
        return 2
    except Refused as error:
        print(error, file=sys.stderr)
        return 1
    except (
        EOFError,
        KeyboardInterrupt,
        getpass.GetPassWarning,
        OSError,
        ValueError,
        sqlite3.Error,
        Argon2Error,
        RecursionError,
    ):
        print("操作未完成，请核对输入、权限与模拟实例状态。", file=sys.stderr)
        return 1
    print(f"{args[0]} 已更新密码，旧登录会话及 MCP 凭据已吊销。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
