"""One-time example records for a fresh synthetic instance. Run on the server."""

import io
import json
import sys
import zipfile
from contextlib import ExitStack
from pathlib import Path

import httpx2

BASE = "/api/projects/lab"
HERE = Path(__file__).resolve().parent


def populate(client, accounts):
    with ExitStack() as sessions:
        headers = {}
        for name in ("alice", "mentor", "bob"):
            user = (
                client.post("/api/login", json={"username": name, "password": accounts[name]})
                .raise_for_status()
                .json()
            )
            headers[name] = {"Authorization": "Bearer " + user["token"]}
            sessions.callback(client.post, "/api/logout", headers=headers[name])

        def get(name, path):
            return client.get(BASE + path, headers=headers[name]).raise_for_status().json()

        def post(name, path, **fields):
            return client.post(BASE + path, headers=headers[name], json=fields).raise_for_status().json()

        (dataset,) = get("alice", "/datasets")
        if (
            dataset["version"] != "v3"
            or get("bob", "/datasets")
            or get("mentor", "/datasets")
            or get("alice", "/methods")
            or get("alice", "/tasks")
        ):
            raise RuntimeError("Expected a fresh synthetic pilot")
        files = {
            name: (HERE / "rainfall-clean" / name).read_text(encoding="utf-8")
            for name in ("SKILL.md", "clean.py", "sample.csv")
        }
        knowledge = post(
            "alice",
            "/methods",
            kind="knowledge",
            title="缺测站为什么不能按零降雨处理？",
            body="零降雨表示观测到没有降雨。缺测表示没有有效观测。将缺测填成零会增加分母，压低平均值。"
            "计算测站平均降雨量前，先依据数据字典排除缺测编码，保留真实零值，同时报告有效站数和缺测站数。"
            "如果所有站都缺测，标记结果不可用。此规则用于本课题的模拟测站数据，其他来源需单独核对编码。",
            evidence=[dataset["evidence"]],
        )
        skill = post(
            "alice",
            "/methods",
            kind="skill",
            title="日降雨量清洗与重抽样复算",
            body=files["SKILL.md"],
            files=files,
        )
        if get("bob", "/methods"):
            raise RuntimeError("Draft leaked")
        for method in (knowledge, skill):
            path = f"/methods/{method['id']}/1"
            if get("mentor", path).get("files") != method.get("files"):
                raise RuntimeError("Unexpected package contents")
            post("mentor", path + "/approve", checked=True, comment="合成课题演示，审核流程模拟")
        if len(get("bob", "/methods")) != 2:
            raise RuntimeError("Incomplete publication")
        access = client.get(BASE + "/evidence/" + dataset["evidence"], headers=headers["bob"])
        if access.status_code not in (403, 404):
            raise RuntimeError("Unexpected evidence access")
        data = (
            client.get(BASE + f"/methods/{skill['id']}/1/download", headers=headers["bob"])
            .raise_for_status()
            .content
        )
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            if {fn: package.read(fn).decode() for fn in package.namelist()} != files:
                raise RuntimeError("Unexpected skill archive")
        post(
            "alice",
            "/tasks",
            assignee="bob",
            title="用示例表复核降雨清洗方法",
            body="在科研 Skill 中查看日降雨量清洗与重抽样复算。使用包内的合成日降雨表，"
            "核对有效行数、均值和固定种子的标准误。该表与数据目录中的测站样本相互独立。",
        )
        if len(get("bob", "/tasks")) != 1:
            raise RuntimeError("Missing task")
        print(
            "Knowledge and Skill approved. Private evidence blocked. Skill ZIP verified. Task assigned."
        )


if __name__ == "__main__":
    with httpx2.Client(base_url="http://127.0.0.1:8766", trust_env=False, timeout=20) as service:
        populate(service, json.load(sys.stdin))
