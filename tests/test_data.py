"""T1–T4 and storage gates, using separate real login sessions and files."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from ember import storage

API = "/api/projects/lab"
PASSWORD = "Test-pass-1234"
CONFIRM = {"password": PASSWORD, "reason": "更正传感器量程", "confirmed": True}
SAMPLE = {"温度.csv": b"temp\n20\n", "obsolete.txt": b"remove", "keep.dat": b"\x00\xfc"}
RESULT = {"plot.png": b"fig", "result.csv": b"avg\n20\n"}


@pytest.fixture
def call(client, headers):
    def send(user, method, path, status=200, **kwargs):
        response = client.request(method, API + path, headers=headers(user), **kwargs)
        assert response.status_code == status, response.text
        return response

    return send


def manifest(files):
    return [{"name": name, "size": len(data)} for name, data in files.items()]


def candidate(version="v3", files=SAMPLE):
    return {"dataset": "温度标定", "version": version, "files": manifest(files), "password": PASSWORD}


def upload(call, owner, uid, files):
    for index, content in enumerate(files.values()):
        response = call(owner, "PUT", f"/uploads/{uid}/{index}", content=content)
        assert response.json() == {"sha256": hashlib.sha256(content).hexdigest()}


def dataset(call, version="v3"):
    uid = call("keeper", "POST", "/datasets", json=candidate(version)).json()["id"]
    upload(call, "keeper", uid, SAMPLE)
    call("keeper", "GET", f"/uploads/{uid}")
    return call("keeper", "POST", f"/uploads/{uid}/publish", json=CONFIRM).json()


def grant(call, version_id, member, read=True):
    call("mentor", "PUT", f"/datasets/{version_id}/grants/{member}", json={"read": read})


def share(sources, **override):
    return {
        "notes": "先剔除缺失值",
        "code": "a80e4",
        "parameters": "seed=42",
        "skills": "clean@1",
        "sources": sources,
        "recipients": ["bob"],
        "files": manifest(RESULT),
        "confirmed": True,
        **override,
    }


def test_maintenance_reauthentication_version_diff_and_isolation(call, root):
    for actor in ("alice", "mentor", "admin", "other"):
        call(actor, "POST", "/datasets", 403, json=candidate())
        call(actor, "POST", "/datasets", 403, json={})
    call("keeper", "POST", "/datasets", 403, json={**candidate(), "password": "wrong"})
    v3 = dataset(call)
    original = v3["files"][0]
    old_path = root / "datasets" / v3["id"] / original["id"]
    assert old_path.stat().st_mode & 0o222 == 0
    assert old_path.read_bytes() == SAMPLE[original["name"]]
    assert call("alice", "GET", "/datasets?q=温度").json() == []
    assert "温度" not in call("mentor", "GET", "/grants").text
    file_url = "/files/" + original["id"]
    for actor in ("alice", "mentor", "keeper", "other", "admin"):
        assert "温度" not in call(actor, "GET", file_url, 403).text
    call("keeper", "POST", "/datasets", 409, json=candidate())
    call("alice", "PUT", f"/datasets/{v3['id']}/grants/alice", 403, json={"read": True})
    call("mentor", "PUT", f"/datasets/{v3['id']}/grants/keeper", 403, json={"read": True})
    grant(call, v3["id"], "alice")
    assert call("alice", "GET", "/datasets?q=标定").json() == [v3]
    assert call("alice", "GET", file_url).content == old_path.read_bytes()
    assert call("alice", "GET", file_url + "?preview=true").content == old_path.read_bytes()
    call("alice", "GET", "/files/%2E%2E%2Fsecret", 403)
    updated = {"温度.csv": b"temp\n21\n", "new.txt": b"new", "keep.dat": SAMPLE["keep.dat"]}
    uid = call("keeper", "POST", "/datasets", json=candidate("v4", updated)).json()["id"]
    upload(call, "keeper", uid, updated)
    publish = f"/uploads/{uid}/publish"
    call("keeper", "POST", publish, 409, json=CONFIRM)
    call("mentor", "GET", f"/uploads/{uid}", 403)
    diff = {row["name"]: row for row in call("keeper", "GET", f"/uploads/{uid}").json()["changes"]}
    assert set(diff) == {"温度.csv", "new.txt", "obsolete.txt"}
    assert diff["obsolete.txt"]["after"] is None
    assert diff["new.txt"]["before"] is None
    assert diff["温度.csv"]["before"]["sha256"] == original["sha256"]
    assert diff["温度.csv"]["after"]["sha256"] == hashlib.sha256(updated["温度.csv"]).hexdigest()
    call("keeper", "POST", publish, 403, json={**CONFIRM, "password": "incorrect"})
    v4 = call("keeper", "POST", publish, json=CONFIRM).json()
    assert v4["reason"] == CONFIRM["reason"]
    assert call("alice", "GET", "/datasets").json() == [v3]
    call("alice", "GET", "/files/" + v4["files"][0]["id"], 403)
    assert hashlib.sha256(old_path.read_bytes()).hexdigest() == original["sha256"]


def test_sharing_source_recheck_evidence_and_retraction(call, client, headers):
    first, second = dataset(call), dataset(call, "v4")
    sources = [first["id"], second["id"]]
    for uid in sources:
        grant(call, uid, "alice")
    grant(call, sources[0], "bob")
    call("alice", "POST", "/snapshots", 422, json=share([]))
    call("alice", "POST", "/snapshots", 422, json=share(sources, confirmed=False))
    call("alice", "POST", "/snapshots", 422, json=share(sources, confirmed=1))
    call("alice", "POST", "/snapshots", 403, json=share(["nonexistent"]))
    call("alice", "POST", "/snapshots", 403, json=share(sources))
    grant(call, sources[1], "bob")
    call("alice", "POST", "/snapshots", 403, json=share(sources, recipients=["bob", "other"]))
    uid = call("alice", "POST", "/snapshots", json=share(sources)).json()["id"]
    upload(call, "alice", uid, RESULT)
    assert call("bob", "GET", "/snapshots").json() == []
    grant(call, sources[1], "bob", False)
    publish = f"/uploads/{uid}/publish"
    call("alice", "POST", publish, 403, json={})
    grant(call, sources[1], "bob")
    grant(call, sources[0], "alice", False)
    call("alice", "POST", publish, 403, json={})
    grant(call, sources[0], "alice")
    result = call("alice", "POST", publish, json={}).json()
    assert [s["version"] for s in result["source_versions"]] == ["v3", "v4"]
    assert call("bob", "GET", "/snapshots").json() == [result]
    assert call("bob", "GET", "/evidence/" + first["evidence"]).json()["object"] == first
    evidence = "/evidence/" + result["evidence"]
    url = "/files/" + result["files"][0]["id"]
    assert call("bob", "GET", evidence).json()["object"] == result
    assert call("bob", "GET", url).content == RESULT[result["files"][0]["name"]]
    for src in sources:
        grant(call, src, "mentor")
    assert call("mentor", "GET", "/snapshots").json() == []
    for actor in ("mentor", "other", "admin"):
        call(actor, "GET", url, 403)
    assert (
        call("mentor", "GET", evidence, 403).json()
        == call("mentor", "GET", "/evidence/unknown", 403).json()
    )
    call("bob", "POST", f"/snapshots/{uid}/withdraw", 403)
    grant(call, sources[0], "bob", False)
    assert call("bob", "GET", "/snapshots").json() == []
    for path in (url, url + "?preview=true", evidence):
        call("bob", "GET", path, 403)
    grant(call, sources[0], "bob")
    assert call("bob", "GET", url).content == RESULT[result["files"][0]["name"]]
    grant(call, sources[0], "alice", False)
    status = call("alice", "GET", "/snapshots").json()[0]
    assert not status["available"] and not status["files"] and not status["notes"]
    call("alice", "POST", f"/snapshots/{uid}/withdraw")
    assert call("bob", "GET", "/snapshots").json() == []
    for path in (url, evidence):
        call("bob", "GET", path, 403)
    events = client.get("/api/ops/audit", headers=headers("ops")).json()
    text = json.dumps(events, ensure_ascii=False)
    assert any(e["action"] == "snapshot.withdraw" for e in events)
    assert not any(
        item in text for item in ("温度", PASSWORD, CONFIRM["reason"], "剔除缺失值", "plot.png")
    )


def test_integrity_stale_candidate_and_cleanup(call, root):
    v3 = candidate()
    first = call("keeper", "POST", "/datasets", json=v3).json()["id"]
    for index in (-1, len(SAMPLE)):
        call("keeper", "PUT", f"/uploads/{first}/{index}", 400, content=b"")
    call("keeper", "PUT", f"/uploads/{first}/0", 400, content=b"wrong size")
    upload(call, "keeper", first, SAMPLE)
    call("keeper", "PUT", f"/uploads/{first}/0", 409, content=SAMPLE["温度.csv"])
    inspected = call("keeper", "GET", f"/uploads/{first}").json()
    path = root / "candidates" / first / inspected["files"][0]["id"]
    path.write_bytes(b"x" * path.stat().st_size)
    call("keeper", "POST", f"/uploads/{first}/publish", 409, json=CONFIRM)
    assert call("mentor", "GET", "/grants").json() == []
    dataset(call)
    call("keeper", "GET", f"/uploads/{first}", 409)
    call("keeper", "DELETE", f"/uploads/{first}")
    assert not path.parent.exists()


def test_quota_includes_pending_concurrent_uploads(call, client, headers, monkeypatch):
    vid = dataset(call)["id"]
    for actor in ("alice", "bob"):
        grant(call, vid, actor)
    for name in ("../secret.csv", "D:\\video", "x.mp4", "name.safetensors", "NUL.txt"):
        call("alice", "POST", "/snapshots", 422, json=share([vid], files=[{"name": name, "size": 1}]))
    big = [{"name": "large.dat", "size": storage.SNAPSHOT_LIMIT + 1}]
    call("alice", "POST", "/snapshots", 413, json=share([vid], files=big))
    monkeypatch.setitem(storage.QUOTA, "snapshot", sum(map(len, RESULT.values())))
    with ThreadPoolExecutor(2) as pool:
        futures = {
            u: pool.submit(
                client.post, API + "/snapshots", headers=headers(u), json=share([vid], recipients=[v])
            )
            for u, v in (("alice", "bob"), ("bob", "alice"))
        }
    responses = {u: job.result() for u, job in futures.items()}
    assert sorted(res.status_code for res in responses.values()) == [200, 413]
    owner = next(u for u, res in responses.items() if res.is_success)
    uid = responses[owner].json()["id"]
    call(owner, "DELETE", f"/uploads/{uid}")
    monkeypatch.setattr(storage.shutil, "disk_usage", lambda _: SimpleNamespace(total=100, free=21))
    call("alice", "POST", "/snapshots", 507, json=share([vid]))
    assert call("bob", "GET", "/datasets").json()[0]["id"] == vid
    grant(call, vid, "bob", False)
    assert call("bob", "GET", "/datasets").json() == []


def test_upload_restart_revocation_and_run_reuse(call, client, headers, root):
    vid = dataset(call)["id"]
    for member in ("alice", "bob"):
        grant(call, vid, member)
    raw = b"x" * 9000
    uid = call(
        "alice", "POST", "/snapshots", json=share([vid], files=manifest({"result.txt": raw}))
    ).json()["id"]
    slot = f"/uploads/{uid}"
    call("bob", "GET", slot, 403)
    call("alice", "POST", slot + "/publish", 409, json={})
    call("alice", "PUT", slot + "/0", 413, content=iter([raw, b"beyond reservation"]))
    assert not list((root / "candidates" / uid).iterdir())
    assert call("alice", "GET", slot).json()["files"][0]["sha256"] is None
    call("alice", "PUT", slot + "/0", content=iter([raw[:5000], raw[5000:]]))
    snapshot = call("alice", "POST", slot + "/publish", json={}).json()
    call("alice", "POST", slot + "/publish", 403, json={})
    url = "/files/" + snapshot["files"][0]["id"]
    assert call("bob", "GET", url + "?preview=true").content == raw[:4096]
    assert call("bob", "GET", url).content == raw
    other = call("alice", "POST", "/snapshots", json=share([vid])).json()["id"]
    upload(call, "alice", other, RESULT)
    replay = call("alice", "POST", f"/uploads/{other}/publish", json={}).json()
    assert snapshot["run_id"] == replay["run_id"]
    assert snapshot["id"] != replay["id"]
    call("mentor", "PUT", "/members/bob", json={"roles": []})
    call("bob", "GET", url, 403)
    call("mentor", "PUT", "/members/bob", json={"roles": ["member"]})
    call("bob", "GET", url, 403)
    grant(call, vid, "bob")
    assert call("bob", "GET", url).content == raw
    assert client.post("/api/admin/members/bob/disable", headers=headers("admin")).is_success
    call("bob", "GET", url, 401)
    call("bob", "GET", "/snapshots", 401)


def test_failed_seal_rolls_back_before_visibility(call, root, monkeypatch):
    uid = call("keeper", "POST", "/datasets", json=candidate()).json()["id"]
    upload(call, "keeper", uid, SAMPLE)
    slot = f"/uploads/{uid}"
    call("keeper", "GET", slot)
    chmod = Path.chmod

    def reject_seal(path, mode, **kwargs):
        if mode == 0o550:
            raise PermissionError("failed to seal")
        return chmod(path, mode, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(Path, "chmod", reject_seal)
        call("keeper", "POST", slot + "/publish", 507, json=CONFIRM)
    assert call("mentor", "GET", "/grants").json() == []
    assert not (root / "datasets" / uid).exists()
    assert (root / "candidates" / uid).exists()
    call("keeper", "POST", slot + "/publish", json=CONFIRM)
    assert not (root / "candidates" / uid).exists()
    assert (root / "datasets" / uid).exists()


def test_lost_reservation_receipt_is_personal_and_rechecks_grants(call, client, headers):
    key = dataset(call)["id"]
    for person in ("alice", "bob"):
        grant(call, key, person)
    rid = "ca" * 16
    url = "/pending-snapshots/" + rid
    auth = {**headers("alice"), "X-Ember-Request": rid}

    def reserve():
        return client.post(API + "/snapshots", headers=auth, json=share([key]))

    first = reserve().raise_for_status().json()
    assert reserve().status_code == 409
    assert call("alice", "GET", url).json() == first
    call("bob", "GET", url, 404)
    grant(call, key, "bob", False)
    call("alice", "GET", url, 403)
    call("alice", "DELETE", "/uploads/" + first["id"])
    call("alice", "GET", url, 404)
