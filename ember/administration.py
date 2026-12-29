"""Explicit registration and project ownership, executed from the service host only."""

import re
from contextlib import closing
from pathlib import Path

from .core import audit, connect, verify_password, write
from .identity import register


def identifier(value):
    if not re.fullmatch("[a-zA-Z0-9_-]{1,64}", value):
        raise ValueError("编号须为 1 至 64 位字母、数字、短横线或下划线")
    return value


def bootstrap(root, member, name, password):
    with closing(connect(root)) as db, write(db):
        if db.execute("SELECT 1 FROM members").fetchone():
            raise ValueError("已初始化，不能重复创建首个运维账号")
        register(db, "bootstrap", identifier(member), name, "ops", password)


def owner(db, operator, project, title, member, mentor=False, reviewer=False):
    user = db.execute(
        "SELECT 1 FROM members WHERE id=? AND active=1 AND kind='research'", (member,)
    ).fetchone()
    if not user:
        raise ValueError("负责人必须是已登记、启用中的研究账号")
    identifier(project)
    db.execute("INSERT OR IGNORE INTO projects(id,name) VALUES(?,?)", (project, title))
    if db.execute("SELECT name FROM projects WHERE id=?", (project,)).fetchone()[0] != title:
        raise ValueError("课题编号与名称不一致")
    prior = [
        r[0]
        for r in db.execute(
            "SELECT member FROM memberships WHERE project=? AND role='owner'", (project,)
        )
    ]
    roles = {"member", "owner"}
    if mentor:
        roles.add("mentor")
    if reviewer:
        roles.add("reviewer")
    previous_roles = sorted(
        row[0]
        for row in db.execute(
            "SELECT role FROM memberships WHERE member=? AND project=?", (member, project)
        )
    )
    db.execute("DELETE FROM memberships WHERE project=? AND role='owner'", (project,))
    for role in roles:
        db.execute("INSERT OR IGNORE INTO memberships VALUES(?,?,?)", (project, member, role))
    audit(db, operator, project, "project.owner", member, change={"before": prior, "after": [member]})
    audit(
        db,
        operator,
        project,
        "member.assign",
        member,
        change={"before": previous_roles, "after": sorted(set(previous_roles) | roles)},
    )


def administer(root, operator, password, operation, *args):
    with closing(connect(root)) as db:
        user = db.execute(
            "SELECT id FROM members WHERE id=? AND kind='ops' AND active=1", (operator,)
        ).fetchone()
        if not user or not verify_password(db, operator, password):
            audit(db, operator if user else None, None, "admin.local", result="403")
            raise ValueError("请使用已登记的运维账号")
        with write(db):
            operation(db, operator, *args)


def add_options(commands):
    for action in ("init", "register", "owner"):
        sub = commands.add_parser(action)
        sub.add_argument("--root", required=True, type=Path)
        sub.add_argument("--id", required=True, type=identifier, help="成员稳定编号")
        sub.add_argument("--name", required=True, help="成员姓名，owner 命令下填写课题名称")
        if action != "init":
            sub.add_argument("--operator", required=True, type=identifier)
        if action == "register":
            sub.add_argument(
                "--kind", choices=("admin", "ops", "research", "maintenance"), default="research"
            )
            sub.add_argument("--login", type=identifier, help="个人登录名，默认与稳定编号相同")
        if action == "owner":
            sub.add_argument("--project", required=True, type=identifier)
            sub.add_argument("--mentor", action="store_true")
            sub.add_argument("--reviewer", action="store_true")


def run(args):
    from tools.publish_dataset import password

    from .app import initialize

    if not args.name.strip():
        raise ValueError("名称不能为空")
    if args.command != "init" and not (args.root / "ember.sqlite3").is_file():
        raise ValueError("实例不存在")
    initialize(args.root)
    if args.command != "init":
        operator_password = password("运维人员密码 ")
    if args.command == "owner":
        if input("已核对课题组确认的项目和负责人，输入负责人编号继续 ") != args.id:
            raise ValueError("已取消")
        administer(
            args.root,
            args.operator,
            operator_password,
            owner,
            args.project,
            args.name,
            args.id,
            args.mentor,
            args.reviewer,
        )
    else:
        secret = password(f"为 {args.id} 设置个人密码（至少 12 位） ")
        if secret != password("请再次输入 "):
            raise ValueError("两次输入不一致")
        if args.command == "init":
            bootstrap(args.root, args.id, args.name, secret)
        else:
            administer(
                args.root,
                args.operator,
                operator_password,
                register,
                args.id,
                args.name,
                args.kind,
                secret,
                args.login,
            )
    print("已登记并记录审计。")
