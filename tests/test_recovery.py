import stat
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from ember.app import create_app
from ember.core import connect
from ember.demo import USERS, authenticate, sample
from ember.recovery import backup, restore

API = "/api/projects/lab"
PASSWORD = "Test-pass-1234"


def test_restore_rechecks_authorizations_and_revocations(root, client, headers, monkeypatch):
    monkeypatch.delenv("EMBER_OVERLEAF_HOST", raising=False)
    copy = root.parent / (root.name + "-backup")
    restored = root.parent / (root.name + "-restored")
    version = sample(client, dict.fromkeys(USERS, PASSWORD))
    alice, bob, mentor = headers("alice"), headers("bob"), headers("mentor")
    client.put(
        f"{API}/datasets/{version['id']}/grants/bob", json={"read": True}, headers=mentor
    ).raise_for_status()
    token = client.post(API + "/mcp-token", headers=bob).json()["token"]
    share = {
        "sources": [version["id"]],
        "recipients": ["bob"],
        "notes": "测量说明",
        "code": "v1",
        "parameters": "seed=42",
        "skills": "无",
        "confirmed": True,
        "files": [{"name": "table.csv", "size": 3}],
    }
    uid = client.post(API + "/snapshots", headers=alice, json=share).raise_for_status().json()["id"]
    client.put(API + "/uploads/" + uid + "/0", headers=alice, content=b"abc").raise_for_status()
    snapshot = (
        client.post(API + "/uploads/" + uid + "/publish", headers=alice, json={})
        .raise_for_status()
        .json()
    )
    paper = (
        client.post(
            API + "/reviews",
            headers=alice,
            json={
                "mentor": "mentor",
                "request_id": "paper-one",
                "label": "R1",
                "question": "请检查格式",
                "title": "测试稿",
                "url": "https://www.overleaf.com/project/" + "a" * 24,
            },
        )
        .raise_for_status()
        .json()
    )
    report = backup(root, copy)
    assert report["counts"]["sessions"] == report["counts"]["mcp_tokens"] == 0
    assert report["counts"]["review_rounds"] == 1 and report["files"] == 2
    with pytest.raises(ValueError):
        create_app(copy)
    client.post(API + "/snapshots/" + uid + "/withdraw", headers=alice).raise_for_status()
    client.post(
        f"{API}/reviews/{paper['paper_id']}/1/withdraw", headers=alice, json={"request_id": "withdraw"}
    ).raise_for_status()
    client.put(
        f"{API}/datasets/{version['id']}/grants/alice", headers=mentor, json={"read": False}
    ).raise_for_status()
    client.post("/api/admin/members/other/disable", headers=headers("admin")).raise_for_status()

    status = restore(copy, restored, root)
    assert status["active_accounts"] == len(USERS) - 1
    with TestClient(create_app(restored)) as after:
        assert after.get("/api/me", headers=bob).status_code == 401
        assert (
            after.post("/mcp/lab", headers={"Authorization": "Bearer " + token}, json={}).status_code
            == 401
        )
        assert (
            after.post("/api/login", json={"username": "other", "password": PASSWORD}).status_code == 401
        )
        student = authenticate(after, "bob", PASSWORD)
        assert after.get(API + "/datasets", headers=student).json() == [version]
        assert after.get(API + "/snapshots", headers=student).json() == []
        assert (
            after.get(API + "/files/" + snapshot["files"][0]["id"], headers=student).status_code == 403
        )
        assert after.get(API + "/reviews", headers=authenticate(after, "mentor", PASSWORD)).json() == []
        assert after.get(API + "/datasets", headers=authenticate(after, "alice", PASSWORD)).json() == []
    restricted = root.parent / (root.name + "-closed")
    assert restore(copy, restricted)["active_accounts"] == 0
    with closing(connect(restricted)) as db:
        assert db.execute("SELECT COUNT(*) FROM review_rounds").fetchone()[0] == 1


def test_restore_rejects_inconsistent_files_and_partial_target(root, client):
    version = sample(client, dict.fromkeys(USERS, PASSWORD))
    copy = root.parent / (root.name + "-backup")
    result = root.parent / (root.name + "-result")
    backup(root, copy)
    file = copy / "datasets" / version["id"] / version["files"][0]["id"]
    file.chmod(stat.S_IRUSR | stat.S_IWUSR)
    file.write_bytes(b"X" * file.stat().st_size)
    with pytest.raises(ValueError, match="文件校验失败"):
        restore(copy, result)
    with pytest.raises(ValueError, match="未完成"):
        create_app(result)
    with pytest.raises(FileExistsError):
        backup(root, copy)
