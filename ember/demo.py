"""Explicitly provision synthetic accounts and sample data. Never run on an existing instance."""

import secrets
from contextlib import closing

from .core import audit, connect, write
from .identity import register

USERS = {
    "alice": ("学生甲", "research", "lab", ["member"]),
    "bob": ("学生乙", "research", "lab", ["member"]),
    "mentor": ("指导老师", "research", "lab", ["member", "owner", "mentor", "reviewer"]),
    "keeper": ("数据维护人", "maintenance", "lab", ["maintainer"]),
    "other": ("对照成员", "research", "control", ["member"]),
    "admin": ("团队管理员", "admin", None, []),
    "ops": ("运维人员", "ops", None, []),
}


def provision(root, *, password=None):
    passwords = {}
    with closing(connect(root)) as db, write(db):
        if db.execute("SELECT 1 FROM members UNION ALL SELECT 1 FROM projects").fetchone():
            raise ValueError("仅允许在空实例上初始化演示账号")
        db.executemany(
            "INSERT INTO projects VALUES(?,?)", [("lab", "降雨估计实验"), ("control", "对照课题")]
        )
        for user, (name, kind, project, roles) in USERS.items():
            passwords[user] = password or secrets.token_urlsafe(16)
            register(db, "bootstrap", user, name, kind, passwords[user])
            db.executemany("INSERT INTO memberships VALUES(?,?,?)", [(project, user, r) for r in roles])
            if roles:
                audit(
                    db,
                    "bootstrap",
                    project,
                    "member.assign",
                    user,
                    change={"before": [], "after": roles},
                )
    return passwords


SAMPLE = b"station,rain_mm\nA,2.3\nB,0.1\nC,-999\nD,1.4\nE,4.2\n"


def authenticate(client, name, password):
    response = client.post("/api/login", json={"username": name, "password": password})
    return {"Authorization": "Bearer " + response.raise_for_status().json()["token"]}


def sample(client, passwords):
    """Exercise the normal publication and grant workflow, using only synthetic data."""
    project = "/api/projects/lab"
    password = passwords["keeper"]
    keeper = authenticate(client, "keeper", password)
    owner = authenticate(client, "mentor", passwords["mentor"])
    try:
        result = (
            client.post(
                project + "/datasets",
                headers=keeper,
                json={
                    "dataset": "测站降雨样例",
                    "version": "v3",
                    "password": password,
                    "files": [{"name": "rain.csv", "size": len(SAMPLE)}],
                },
            )
            .raise_for_status()
            .json()
        )
        upload = f"{project}/uploads/{result['id']}"
        client.put(upload + "/0", headers=keeper, content=SAMPLE).raise_for_status()
        client.get(upload, headers=keeper).raise_for_status()
        published = (
            client.post(
                upload + "/publish",
                headers=keeper,
                json={
                    "password": password,
                    "confirmed": True,
                    "reason": "本机生成的合成试验样例，-999 表示缺测",
                },
            )
            .raise_for_status()
            .json()
        )
        client.put(
            f"{project}/datasets/{published['id']}/grants/alice", headers=owner, json={"read": True}
        ).raise_for_status()
        return published
    finally:
        for headers in (keeper, owner):
            client.post("/api/logout", headers=headers)
