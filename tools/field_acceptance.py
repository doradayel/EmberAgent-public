"""Windows to Linux acceptance drill. No external URL option or existing service login."""

import argparse
import base64
import hashlib
import json
import os
import re
import runpy
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import httpx2 as httpx
from fastapi.testclient import TestClient

from ember.app import create_app
from ember.core import connect
from ember.demo import SAMPLE, authenticate
from ember.recovery import restore
from examples.install_skill import install_package

from .field_probe import ROOT, fixture
from .verify_dsh import verify

API = "/api/projects/lab"
EXAMPLE = ROOT / "examples/rainfall-clean"
PAPER = {
    "title": "PRIVATE_TEST_TITLE",
    "mentor": "mentor",
    "url": "https://www.overleaf.com/project/" + "0" * 24,
    "question": "PRIVATE_TEST_QUESTION",
}


def receive(path, data):
    path.mkdir()
    for name, encoded in data.items():
        if not re.fullmatch(
            r"(?:\.backup|manifest\.json|ember\.sqlite3|(?:datasets|snapshots)/[0-9a-f]{32}/[0-9a-f]{32})",
            name,
        ):
            raise ValueError("Unexpected file")
        target = path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as f:
            f.write(base64.b64decode(encoded, validate=True))


def discover(directory):
    exe = Path(os.environ["LOCALAPPDATA"]) / "Programs/DeepSeek Harness/DeepSeek Harness.exe"
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "PATH", "TEMP", "TMP") if k in os.environ}
    env.update(
        ELECTRON_RUN_AS_NODE="1",
        DSH_HOME=str(directory / "home"),
        DSH_AGENTS_HOME=str(directory / "agents"),
        DSH_TELEMETRY_MODE="DISABLED",
    )
    p = subprocess.run(
        [exe, "--expose-internals", ROOT / "tests/field-provider.mjs"],
        check=False,
        cwd=directory,
        env=env,
        capture_output=True,
        timeout=25,
    )
    if p.returncode or b"PASS DSH" not in p.stdout:
        lines = re.findall(rb"(?:\w+Error|field-provider.mjs:\d+|ERR_[A-Z_]+)", p.stderr)
        raise RuntimeError(f"Provider failed {lines[:5]}")


def methods(req, directory, origin, evidence):
    for name in ("lab", "control"):
        (directory / name / ".git").mkdir(parents=True)
    (directory / "lab/sub").mkdir()
    files = {
        k: (EXAMPLE / k).read_text(encoding="utf-8") for k in ("clean.py", "sample.csv", "SKILL.md")
    }
    ids = {}
    for kind in ("knowledge", "skill"):
        for version in (1, 2):
            entry = {
                "id": ids.get(kind),
                "kind": kind,
                "title": "清洗方法",
                "body": "旧阈值误删有效行。仅限公开合成表，按教学示例过滤空值并固定种子复算。",
                "evidence": [evidence],
            }
            if kind == "skill":
                entry.update(
                    body=files["SKILL.md"],
                    files=files if version == 1 else {**files, "revision.md": "v2"},
                )
            proposed = req("alice", "POST", "/methods", entry).json()
            key = ids[kind] = proposed["id"]
            path = f"/methods/{key}/{version}"
            assert proposed["version"] == version
            req("alice", "POST", path + "/approve", {"checked": True}, 403)
            req("bob", "GET", path, status=404)
            assert all(
                r["version"] < version for r in req("bob", "GET", "/methods").json() if r["id"] == key
            )
            if kind == "skill":
                assert req("mentor", "GET", path).json()["files"] == entry["files"]
            req("mentor", "POST", path + "/approve", {"checked": True})
            for outsider in ("other", "admin", "ops"):
                req(outsider, "GET", path, status=403)
    reference = runpy.run_path(str(EXAMPLE / "clean.py"))["calculate"]()
    for version in (1, 2, 1):
        key = ids["skill"]
        content = req("bob", "GET", f"/methods/{key}/{version}/download").content
        target = install_package(directory / "lab", origin, "lab", key, version, content)
        # Do not run untrusted downloads. Only run the byte-identical checked-in example.
        if any((target / k).read_bytes() != v.encode() for k, v in files.items()):
            raise ValueError("Unexpected example content")
        assert (target / "revision.md").exists() == (version == 2)
        actual = runpy.run_path(str(target / "clean.py"))["calculate"]()
        assert actual == reference and actual["rows"] == 4 and actual["seed"] == 42
        assert (
            abs(actual["mean_mm"] - 8.125) <= 1e-9
            and abs(actual["bootstrap_se_mm"] - 3.7489827699403087) <= 1e-9
        )
        discover(directory)
    print("PASS approved revisions and project Skill 1/2/1", actual, flush=True)
    return ids


def reviews(req):
    def submit(which, n, key=None):
        data = dict(PAPER, request_id=f"send-{which}-{n}", label=f"student-v{n}", paper_id=key)
        row = req("alice", "POST", "/reviews", data).json()
        assert row == req("alice", "POST", "/reviews", data).json() and row["round"] == n
        return row["paper_id"]

    first = None
    for n in (1, 2, 3):
        first = submit(1, n, first)
        action = "close" if n == 3 else "return"
        answer = {
            "comment": "PRIVATE_FEEDBACK",
            "result_label": f"review-v{n}",
            "request_id": f"return-{n}",
        }
        path = f"/reviews/{first}/{n}/{action}"
        row = req("mentor", "POST", path, answer).json()
        assert row == req("mentor", "POST", path, answer).json()
        assert row["status"] == ("closed" if n == 3 else "returned")
    req("alice", "POST", "/reviews", dict(PAPER, request_id="extra", label="v4", paper_id=first), 409)
    for user in ("bob", "admin", "other", "ops"):
        result = req(user, "GET", "/reviews?q=PRIVATE", status=200 if user == "bob" else 403)
        assert "PRIVATE" not in result.text
        req(user, "GET", f"/reviews/{first}/1", status=404 if user == "bob" else 403)
    second = submit(2, 1)
    req(
        "mentor",
        "POST",
        f"/reviews/{second}/1/correct",
        {"request_id": "missing", "comment": "合成邀请缺失"},
    )
    submit(2, 2, second)
    req("alice", "POST", f"/reviews/{second}/2/withdraw", {"request_id": "cancel"})
    req("mentor", "GET", f"/reviews/{second}/2", status=404)
    submit(2, 3, second)
    third = submit(3, 1)
    barrier = threading.Barrier(2, timeout=10)

    def race(user, action, data):
        barrier.wait()
        return req(user, "POST", f"/reviews/{third}/1/{action}", data, (200, 409)).status_code

    with ThreadPoolExecutor(2) as pool:
        a = pool.submit(race, "alice", "withdraw", {"request_id": "race-a"})
        b = pool.submit(race, "mentor", "return", dict(answer, request_id="race-b"))
        assert sorted((a.result(), b.result())) == [200, 409]
    print("PASS 2 returns, final, correction, withdrawal, retry, concurrent 200/409", flush=True)
    return second


def run(c, info, control, directory):
    accounts = info["accounts"]
    auth = {k: authenticate(c, k, v) for k, v in accounts.items()}

    def req(user, method, path, data=None, status=200, **kw):
        res = c.request(method, API + path, headers=auth[user], json=data, **kw)
        if res.status_code not in (status if isinstance(status, tuple) else (status,)):
            raise RuntimeError(f"Unexpected {res.status_code} at {method} {path.split('/')[1]}")
        if res.status_code >= 400:
            assert all(marker not in res.text for marker in ("PRIVATE", "overleaf.com", "rain.csv"))
        return res

    version = info["dataset"]
    oid = version["id"]
    fid = version["files"][0]["id"]
    for user in ("bob", "other", "admin", "ops"):
        req(user, "GET", "/files/" + fid, status=403)
        req(user, "GET", "/datasets?q=rain", status=200 if user == "bob" else 403)
    req("admin", "PUT", "/members/admin", {"roles": ["member"]}, 403)
    for user in ("alice", "mentor"):
        req(user, "POST", "/datasets", {}, 403)
        req(user, "GET", "/files/..%2Foutside", status=403)
    corrected = SAMPLE.replace(b"-999", b"0.7")
    release = {
        "dataset": version["dataset"],
        "version": "v4",
        "password": accounts["keeper"],
        "files": [{"name": "rain.csv", "size": len(corrected)}],
    }
    uid = req("keeper", "POST", "/datasets", release).json()["id"]
    path = "/uploads/" + uid
    req("keeper", "PUT", path + "/0", content=corrected)
    diff = req("keeper", "GET", path).json()["changes"]
    assert len(diff) == 1 and all(
        diff[0][k] == {"sha256": hashlib.sha256(v).hexdigest(), "size": len(v)}
        for k, v in (("before", SAMPLE), ("after", corrected))
    )
    req(
        "keeper",
        "POST",
        path + "/publish",
        {"password": accounts["keeper"], "reason": "合成修订", "confirmed": True},
    )
    assert req("alice", "GET", "/datasets").json() == [version]
    assert req("alice", "GET", "/files/" + fid).content == SAMPLE
    grant = f"/datasets/{oid}/grants/bob"
    req("mentor", "PUT", grant, {"read": True})
    snap = req("bob", "GET", "/snapshots").json()[0]
    assert len(snap["files"]) == 2
    code = snap["evidence"]
    assert req("bob", "GET", "/evidence/" + code).json()["object"]["id"] == snap["id"]
    big = {
        "sources": [oid],
        "code": "x",
        "parameters": "x",
        "notes": "x",
        "skills": "无",
        "confirmed": True,
        "recipients": ["bob"],
        "files": [{"name": "large.csv", "size": 50 * 1024**2 + 1}],
    }
    req("alice", "POST", "/snapshots", big, 413)
    print("PASS v4 manual API, v3 unchanged, isolated identities, quota and snapshot", flush=True)
    ids = methods(req, directory, str(c.base_url), code)
    task = req(
        "alice", "POST", "/tasks", {"title": "复算", "body": "请按已审清洗方法复核", "assignee": "bob"}
    ).json()["id"]
    req("bob", "POST", f"/tasks/{task}/reply", {"body": "已收到"})
    req("bob", "POST", f"/tasks/{task}/transfer", {"assignee": "mentor"})
    req("mentor", "POST", f"/tasks/{task}/complete", {"body": "复核一致"})
    second = reviews(req)
    token = req("alice", "POST", "/mcp-token", {}).json()["token"]
    receive(directory / "backup", control("backup"))
    req("mentor", "PUT", grant, {"read": False})
    req("bob", "GET", "/evidence/" + code, status=403)
    assert req("bob", "GET", "/methods?q=rain.csv").json() == []
    assert len(req("bob", "GET", "/methods").json()) == 4
    req("mentor", "PUT", grant, {"read": True})
    req("alice", "POST", "/snapshots/" + snap["id"] + "/withdraw", {})
    req("mentor", "PUT", f"/datasets/{oid}/grants/alice", {"read": False})
    req("alice", "POST", f"/reviews/{second}/3/withdraw", {"request_id": "after"})
    req("mentor", "POST", f"/methods/{ids['skill']}/1/retire", {})
    req("bob", "GET", f"/methods/{ids['skill']}/1/download", status=404)
    c.post("/api/admin/members/alice/disable", headers=auth["admin"]).raise_for_status()
    req("alice", "GET", "/datasets", status=401)
    assert (
        c.post("/api/login", json={"username": "alice", "password": accounts["alice"]}).status_code
        == 401
    )
    assert c.post("/mcp/lab", headers={"Authorization": "Bearer " + token}, json={}).status_code == 401
    assert req("bob", "GET", "/tasks").json()[0]["status"] == "done"
    assert [v["version"] for v in req("bob", "GET", "/methods").json() if v["kind"] == "knowledge"] == [
        2,
        1,
    ]
    checks = {
        "local_retested": True,
        "teamwork_disabled": False,
        "teamwork_retested": False,
        "overleaf_reviewed": False,
        "copies_reviewed": False,
    }
    assert (
        not c.put("/api/admin/members/alice/departure", headers=auth["admin"], json=checks)
        .raise_for_status()
        .json()["complete"]
    )
    events = c.get("/api/ops/audit", headers=auth["ops"]).raise_for_status()
    assert len(events.json()) < 500 and any(e["result"] == "403" for e in events.json())
    assert all(
        x not in events.text for x in ("PRIVATE", "overleaf.com", "rain.csv", token, *accounts.values())
    )
    for name, header in auth.items():
        if name != "alice":
            c.post("/api/logout", headers=header).raise_for_status()
    c.close()
    print("PASS backup, author departure, deauthorization and redacted audit", flush=True)
    receive(directory / "reference", control("reference"))
    report = restore(directory / "backup", directory / "restore", directory / "reference")
    counts = report["counts"]
    assert (
        report["files"],
        counts["methods"],
        counts["tasks"],
        counts["review_rounds"],
        counts["sessions"],
        counts["mcp_tokens"],
    ) == (4, 4, 1, 7, 0, 0)
    with closing(connect(directory / "restore")) as db:
        assert db.execute("select count(*) from grants where member='alice'").fetchone()[0] == 0
        assert db.execute("select count(*) from review_rounds where status='closed'").fetchone()[0] == 1
    with TestClient(create_app(directory / "restore")) as after:
        assert after.get("/api/me", headers=auth["bob"]).status_code == 401
        assert (
            after.post(
                "/api/login", json={"username": "alice", "password": accounts["alice"]}
            ).status_code
            == 401
        )
        bob = authenticate(after, "bob", accounts["bob"])
        mentor = authenticate(after, "mentor", accounts["mentor"])
        assert after.get(API + "/datasets", headers=bob).json() == [version]
        assert after.get(API + "/snapshots", headers=bob).json() == []
        assert after.get(API + "/files/" + snap["files"][0]["id"], headers=bob).status_code == 403
        assert after.get(API + f"/reviews/{second}/3", headers=mentor).status_code == 404
        assert after.get(API + f"/methods/{ids['skill']}/1/download", headers=bob).status_code == 404
        for h in (bob, mentor):
            after.post("/api/logout", headers=h).raise_for_status()
    print("PASS post-backup revocations, departures and local restore", report, flush=True)
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--parent", required=True)
    parser.add_argument("--source")
    options = parser.parse_args()
    if not __debug__:
        raise RuntimeError("Assertions required")
    directory = Path(tempfile.mkdtemp(dir=ROOT / ".tmp", prefix="acceptance-"))
    sid = (
        subprocess.check_output(
            ["whoami", "/user", "/fo", "csv", "/nh"], text=True, encoding="utf8", errors="replace"
        )
        .strip()
        .split(",")[-1]
        .strip('"')
    )
    if not re.fullmatch(r"S-[0-9-]+", sid):
        raise RuntimeError("Missing Windows owner")
    subprocess.run(
        ["icacls", directory, "/inheritance:r", "/grant:r", "*" + sid + ":(OI)(CI)F"],
        check=True,
        capture_output=True,
    )
    print(directory.name, flush=True)
    with fixture(options.parent, directory, False, options.source) as (info, up, control, stats):
        verify(up, directory / "work", {k: info["accounts"][k] for k in ("alice", "bob", "mentor")})
        with httpx.Client(
            base_url=f"https://127.0.0.1:{up.port}", verify=up.context, trust_env=False, timeout=25
        ) as client:
            report = run(client, info, control, directory)
    assert (
        stats["integrity"] == "ok"
        and not stats["counts"]["sessions"]
        and not stats["counts"]["mcp_tokens"]
    )
    assert stats["audit"]["mcp.read"] and stats["audit"]["snapshot.publish"] == 1
    (directory / "report.json").write_text(json.dumps({"server": stats, "restored": report}, indent=2))
    print("PASS clean shutdown", stats["counts"])


if __name__ == "__main__":
    main()
