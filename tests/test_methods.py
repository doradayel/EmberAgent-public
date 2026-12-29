"""T5 and T6. Only the bundled, byte-checked sample is run in tests."""

import json
import runpy
from pathlib import Path
from types import SimpleNamespace

import pytest

from ember import storage
from examples.install_skill import install_package

API = "/api/projects/lab"
EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "rainfall-clean"
KNOWLEDGE = {
    "kind": "knowledge",
    "title": "为何弃用旧参数？",
    "body": "旧阈值对缺失值不稳。仅适用于演示。先去空值再复算。",
}


@pytest.fixture
def call(client, headers):
    def send(user, method, path, status=200, **kwargs):
        response = client.request(method, API + path, headers=headers(user), **kwargs)
        assert response.status_code == status, response.text
        return response

    return send


def test_approval_revision_and_departure(call, client, headers):
    draft = call("mentor", "POST", "/methods", json=KNOWLEDGE).json()
    own = f"/methods/{draft['id']}/1"
    call("mentor", "POST", own + "/approve", 403, json={"checked": True})
    call("alice", "POST", own + "/approve", 403, json={"checked": True})
    first = call("alice", "POST", "/methods", json=KNOWLEDGE).json()
    key = first["id"]
    base = f"/methods/{key}"
    call("bob", "GET", base + "/1", 404)
    assert call("bob", "GET", "/methods?q=旧参数").json() == []
    call("mentor", "POST", base + "/1/approve", 422, json={})
    call("mentor", "POST", base + "/1/reject", json={"comment": "请写明复现步骤"})
    call("bob", "GET", base + "/1", 404)
    revision = {**KNOWLEDGE, "id": key}
    call("bob", "POST", "/methods", 404, json=revision)
    for version in [2, 3]:
        result = call("alice", "POST", "/methods", json={**revision, "title": f"新版{version}"}).json()
        assert result["version"] == version
        call("alice", "POST", "/methods", 409, json=revision)
        assert call("bob", "GET", f"/methods?q=新版{version}").json() == []
        call(
            "mentor",
            "POST",
            f"{base}/{version}/approve",
            json={"checked": True, "comment": "仅审核人和作者可读"},
        )
    for user in ["admin", "other", "keeper"]:
        call(user, "GET", base + "/3", 403)
    assert client.get("/api/projects/control/methods", headers=headers("other")).json() == []
    assert client.post("/api/admin/members/alice/disable", headers=headers("admin")).is_success
    history = call("bob", "GET", "/methods")
    assert [entry["version"] for entry in history.json()] == [3, 2]
    assert "仅审核人" not in history.text
    assert call("bob", "GET", base + "/2").json()["body"] == KNOWLEDGE["body"]


def test_evidence_checks_author_and_reader_independently(call):
    password = "Test-pass-1234"
    secret = "未公开样本"
    entry = {
        "dataset": secret,
        "version": "v3",
        "files": [{"name": "raw.csv", "size": 2}],
        "password": password,
    }
    key = call("keeper", "POST", "/datasets", json=entry).json()["id"]
    call("keeper", "PUT", f"/uploads/{key}/0", content=b"42")
    call("keeper", "GET", f"/uploads/{key}")
    code = call(
        "keeper",
        "POST",
        f"/uploads/{key}/publish",
        json={"password": password, "confirmed": True, "reason": "测试"},
    ).json()["evidence"]
    data = {**KNOWLEDGE, "evidence": [code]}
    call("alice", "POST", "/methods", 403, json=data)
    call("mentor", "PUT", f"/datasets/{key}/grants/alice", json={"read": True})
    method = call("alice", "POST", "/methods", json=data).json()
    call("mentor", "POST", f"/methods/{method['id']}/1/approve", json={"checked": True})
    for read in [True, False]:
        call("mentor", "PUT", f"/datasets/{key}/grants/bob", json={"read": read})
        result = call("bob", "GET", f"/evidence/{code}", 200 if read else 403)
        assert (secret in result.text) == read
        assert call("bob", "GET", "/methods", params={"q": secret}).json() == []
        history = call("bob", "GET", f"/methods/{method['id']}/1")
        assert history.json()["evidence"] == [code]
        assert secret not in history.text and "raw.csv" not in history.text


def test_skill_versions_install_rollback_and_retirement(call, tmp_path, monkeypatch):
    files = {
        name: (EXAMPLE / name).read_text(encoding="utf-8")
        for name in ("SKILL.md", "clean.py", "sample.csv")
    }
    data = {"kind": "skill", "title": "降雨量复算", "body": files["SKILL.md"], "files": files}
    for bad in ["../clean.py", "C:bad.txt", "COM1.py", "skill.md", "secret.env"]:
        call("alice", "POST", "/methods", 422, json={**data, "files": {**files, bad: "reject"}})
    call("alice", "POST", "/methods", 413, json={**data, "files": {"SKILL.md": "x" * 262145}})
    with monkeypatch.context() as patch:
        patch.setattr(storage.shutil, "disk_usage", lambda _: SimpleNamespace(total=100000, free=20000))
        call("alice", "POST", "/methods", 507, json=data)
    workspace = tmp_path / "bob-work"
    workspace.mkdir()
    (workspace / ".git").mkdir()
    key = call("alice", "POST", "/methods", json=data).json()["id"]
    base = f"/methods/{key}"
    origin = "http://127.0.0.1"
    for version in [1, 2, 1]:
        path = f"{base}/{version}"
        if version == 2:
            data["files"] = {**files, "notes.md": "第二版"}
            call("alice", "POST", "/methods", json={**data, "id": key})
        if not (workspace / ".ember").exists() or version == 2:
            call("mentor", "GET", path + "/download", 404)
            assert call("mentor", "GET", path).json()["files"] == data["files"]
            call("mentor", "POST", path + "/approve", json={"checked": True})
        package = call("bob", "GET", path + "/download").content
        target = install_package(workspace, origin, "lab", key, version, package)
        assert target.parent == workspace / ".dsh" / "skills"
        assert json.loads((target / ".ember-version.json").read_bytes())["version"] == version
        assert (target / "notes.md").exists() == (version == 2)
        assert (target / "clean.py").read_bytes() == files["clean.py"].encode()
        student = runpy.run_path(str(target / "clean.py"))["calculate"]()
        reference = runpy.run_path(str(EXAMPLE / "clean.py"))["calculate"]()
        assert student == reference
        assert student["rows"] == 4 and student["seed"] == 42
        assert student["mean_mm"] == pytest.approx(8.125, abs=1e-9)
        assert student["bootstrap_se_mm"] == pytest.approx(3.7489827699403087, abs=1e-9)
        with pytest.raises(ValueError):
            install_package(workspace, origin, "control", key, version, package)
    call("other", "GET", base + "/1/download", 403)
    call("mentor", "POST", base + "/1/retire", json={})
    call("bob", "GET", base + "/1/download", 404)
    assert "files" not in call("mentor", "GET", base + "/1").json()
    assert (target / "SKILL.md").exists()
    assert call("bob", "GET", base + "/2/download").is_success


def test_ordinary_handover(call):
    task = {"title": "交接", "body": "请复核步骤", "assignee": "bob"}
    call("alice", "POST", "/tasks", 403, json={**task, "assignee": "other"})
    key = call("alice", "POST", "/tasks", json=task).json()["id"]
    base = f"/tasks/{key}"
    call("alice", "POST", base + "/reply", json={"body": "补充说明"})
    call("alice", "POST", base + "/complete", 403, json={"body": "抢先结案"})
    call("bob", "POST", base + "/transfer", json={"assignee": "mentor"})
    call("bob", "POST", base + "/complete", 403, json={"body": "抢先结案"})
    call("mentor", "POST", base + "/complete", json={"body": "已复现"})
    call("alice", "POST", base + "/reply", 409, json={"body": "逾期"})
    call("other", "GET", "/tasks", 403)
    result = call("bob", "GET", "/tasks").json()[0]
    assert result["status"] == "done"
    assert [reply["author"] for reply in result["replies"]] == ["alice", "bob", "mentor"]
