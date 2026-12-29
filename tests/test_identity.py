import json
import time
from contextlib import closing

from ember.core import connect
from ember.demo import authenticate

PASSWORD = "Test-pass-1234"
MEMBERS = "/api/projects/lab/members"


def test_login_lifecycle(client, headers, root):
    assert client.get("/api/me", headers={"X-User": "mentor"}).status_code == 401
    assert client.post("/api/login", json={"username": "alice", "password": "wrong"}).status_code == 401
    assert (
        client.post(
            "/api/login", json={"username": "alice", "password": PASSWORD, "id": "mentor"}
        ).status_code
        == 422
    )
    current = headers("alice")
    second = authenticate(client, "ALICE", PASSWORD)
    assert current != second
    assert client.get("/api/me", headers=second).json()["id"] == "alice"
    assert client.post("/api/logout", headers=current).is_success
    assert client.get("/api/me", headers=current).status_code == 401
    assert client.get("/api/me", headers=second).is_success
    with closing(connect(root)) as db:
        assert current["Authorization"].split()[1] not in str(
            [tuple(r) for r in db.execute("SELECT * FROM sessions")]
        )
        db.execute("UPDATE sessions SET expires=?", (int(time.time()) - 1,))
    assert client.get("/api/me", headers=second).status_code == 401


def test_memberships_and_audit(client, headers):
    for person in ("alice", "bob", "other", "admin", "ops", "keeper"):
        res = client.put(MEMBERS + "/" + person, headers=headers(person), json={"roles": ["reviewer"]})
        assert res.status_code == 403
    for person in ("admin", "ops", "other"):
        assert client.get(MEMBERS, headers=headers(person)).status_code == 403
    admin = headers("admin")
    owner = headers("mentor")
    assert client.get("/api/me", headers=admin).json()["projects"] == []
    for person in ("admin", "ops", "keeper", "mentor"):
        assert (
            client.put(MEMBERS + "/" + person, headers=owner, json={"roles": ["reviewer"]}).status_code
            == 403
        )
    for role, status in (("owner", 422), ("maintainer", 403), ("reviewer", 200)):
        assert (
            client.put(MEMBERS + "/alice", headers=owner, json={"roles": [role]}).status_code == status
        )
    alice = headers("alice")
    assert "reviewer" in client.get("/api/me", headers=alice).json()["projects"][0]["roles"]
    client.put(MEMBERS + "/alice", headers=owner, json={"roles": []}).raise_for_status()
    assert client.get(MEMBERS, headers=alice).status_code == 403
    assert client.get("/api/ops/audit", headers=admin).status_code == 403
    events = client.get("/api/ops/audit", headers=headers("ops")).json()
    mutations = [
        json.loads(r["change"])
        for r in events
        if r["action"] == "member.assign" and r["actor"] == "mentor"
    ]
    assert mutations == [
        {"before": ["member"], "after": ["member", "reviewer"]},
        {"before": ["member", "reviewer"], "after": []},
    ]
    assert any(row["result"] == "403" and row["actor"] == "other" for row in events)
    for secret in ("wrong", PASSWORD, alice["Authorization"].split()[1]):
        assert secret not in json.dumps(events)


def test_departure_personal_sessions_and_external_confirmations(client, headers):
    path = "/api/admin/members/bob"
    one, two = headers("bob"), authenticate(client, "bob", PASSWORD)
    assert client.post(path + "/disable", headers=headers("mentor")).status_code == 403
    admin = headers("admin")
    assert client.post(path + "/disable", headers=admin).json()["complete"] is False
    for auth in (one, two):
        assert client.get(MEMBERS, headers=auth).status_code == 401
    assert client.post("/api/login", json={"username": "bob", "password": PASSWORD}).status_code == 401
    checks = {
        "teamwork_disabled": True,
        "teamwork_retested": False,
        "local_retested": True,
        "overleaf_reviewed": True,
        "copies_reviewed": True,
        "chat_reviewed": False,
        "skills_reviewed": True,
    }
    assert not client.put(path + "/departure", headers=admin, json=checks).json()["complete"]
    checks["teamwork_retested"] = True
    assert not client.put(path + "/departure", headers=admin, json=checks).json()["complete"]
    checks["chat_reviewed"] = True
    assert client.put(path + "/departure", headers=admin, json=checks).json()["complete"]


def test_denial_only_uses_real_object_ids(client, headers):
    from ember.demo import USERS, sample

    dataset = sample(client, dict.fromkeys(USERS, PASSWORD))
    fid = dataset["files"][0]["id"]
    marker = "ab" * 16
    for file in (fid, marker):
        response = client.get(
            "/api/projects/lab/files/" + file + "?q=private-query", headers=headers("bob")
        )
        assert response.status_code == 403
    events = client.get("/api/ops/audit", headers=headers("ops")).json()
    assert any(
        e["actor"] == "bob" and e["object_id"] == fid and e["version"] == "v3" and e["result"] == "403"
        for e in events
    )
    assert marker not in str(events) and "private-query" not in str(events)
