"""Run the locked community server on loopback with throwaway local accounts only."""

import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path

import httpx2 as httpx

TMP = Path(__file__).resolve().parents[1] / ".tmp"
BIN = TMP / "tw-pilot/node_modules/@dsh-teamwork/server-win32-x64/bin/dsh-teamwork.exe"
PLUGIN = TMP / "tw-pilot/node_modules/@dsh-teamwork/dsh-teamwork"


def knowledge(admin, actors, path):
    base = path + "/knowledge"
    space = admin.post(base + "/spaces", json={"name": "Synthetic"}).raise_for_status().json()
    entry = {"title": "Synthetic only", "text": "public-test-marker", "spaceId": space["id"]}
    pending = (
        actors["alice"]
        .post(base + "/proposals", json={**entry, "reviewOnly": True})
        .raise_for_status()
        .json()
    )
    item = base + "/proposals/" + pending["id"]
    result = {
        "scope": space["reading"],
        "state": pending["state"],
        "pending": {k: v.get(item).status_code for k, v in {**actors, "admin": admin}.items()},
        "self_accept": actors["alice"].post(item + "/accept", json={}).status_code,
    }
    accepted = admin.post(item + "/accept", json={}) if result["self_accept"] != 200 else admin.get(item)
    doc = base + "/documents/" + accepted.raise_for_status().json()["documentId"]
    admin.post(doc + "/versions", json={"text": "public-second", "baseVersion": 1}).raise_for_status()
    result["history"] = {
        k: "public-test-marker" in v.get(doc + "?version=1").text
        for k, v in {**actors, "admin": admin}.items()
    }
    result["direct_write"] = actors["alice"].post(base + "/documents", json=entry).status_code
    return result


def run():
    if not BIN.is_file() or not (PLUGIN / "package.json").is_file():
        raise RuntimeError("Prepare both pinned packages in .tmp/tw-pilot as described in docs/pilot.md")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = str(sock.getsockname()[1])
    origin = "http://127.0.0.1:" + port
    home = Path(tempfile.mkdtemp(dir=TMP, prefix="teamwork-"))
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "PATH") if k in os.environ}
    env.update(HOST="127.0.0.1", PORT=port, APP_URL=origin, TEMP=str(home), TMP=str(home))
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    version = (
        subprocess.check_output([BIN, "--version"], env=env, cwd=home, creationflags=flags)
        .decode()
        .strip()
    )
    if version != "dsh-teamwork 0.2.0":
        raise RuntimeError("Expected server 0.2.0")
    proc = subprocess.Popen(
        [BIN, "--data", home / "data"],
        env=env,
        cwd=home,
        creationflags=flags,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        with ExitStack() as stack:

            def session():
                return stack.enter_context(
                    httpx.Client(base_url=origin, trust_env=False, headers={"Origin": origin})
                )

            admin = session()
            for _ in range(100):
                if proc.poll() is not None:
                    raise RuntimeError("server stopped before setup")
                try:
                    if admin.get("/").is_success:
                        break
                except httpx.ConnectError:
                    time.sleep(0.1)
            admin.post(
                "/api/auth/setup",
                json={"email": "pilot@example.test", "password": secrets.token_urlsafe()},
            ).raise_for_status()
            team = (
                admin.post("/api/teams", json={"name": "Local sample"}).raise_for_status().json()["id"]
            )
            path = "/api/teams/" + team
            results = {"version": version}
            actors = {}
            for name in ("alice", "mentor", "bob"):
                member = session()
                email = name + "@example.test"
                created = admin.post(path + "/members", json={"email": email}).raise_for_status().json()
                signin = "/api/auth/password/sign-in"
                first = member.post(
                    signin, json={"email": email, "password": created["password"]}
                ).raise_for_status()
                assert first.json()["mustChangePassword"]
                password = secrets.token_urlsafe()
                member.post(
                    "/api/auth/password/change", json={"current": created["password"], "next": password}
                ).raise_for_status()
                actors[name] = member
                if name == "alice":
                    second = (
                        admin.post("/api/teams", json={"name": "Control"})
                        .raise_for_status()
                        .json()["id"]
                    )
                    admin.post(
                        "/api/teams/" + second + "/members", json={"email": email}
                    ).raise_for_status()
                results[name] = member.get(path).raise_for_status().status_code
                if PLUGIN.is_dir():
                    check = subprocess.run(
                        [
                            shutil.which("node"),
                            Path(__file__).resolve().with_name("probe_teamwork_client.mjs"),
                            PLUGIN,
                        ],
                        check=False,
                        env=env,
                        cwd=home,
                        creationflags=flags,
                        capture_output=True,
                        text=True,
                        timeout=25,
                        input=json.dumps(
                            {
                                "origin": origin,
                                "email": email,
                                "password": password,
                                "userId": created["userId"],
                            }
                        ),
                    )
                    if check.returncode:
                        location = re.findall(
                            r"probe_teamwork_client.mjs:\d+|ERR_[A-Z_]+|\w+Error", check.stderr
                        )
                        raise RuntimeError(f"Teamwork client probe failed {location[:5]}")
                    results[name + "_client"] = json.loads(check.stdout)

            results["knowledge"] = knowledge(admin, actors, path)
            results["control"] = {
                k: v.get("/api/teams/" + second).status_code for k, v in actors.items()
            }
            results["remove_from_team"] = (
                admin.delete(path + "/members/" + created["userId"]).raise_for_status().status_code
            )
            results["old_team_request"] = member.get(path).status_code
            results["old_session_still_signed_in"] = bool(
                member.get("/api/auth/session").json().get("user")
            )
            fresh = session()
            results["new_login_after_removal"] = fresh.post(
                signin, json={"email": email, "password": password}
            ).status_code
            results["new_team_request"] = fresh.get(path).status_code
            results["sign_out"] = fresh.post("/api/auth/sign-out", json={}).status_code
            results["session_after_logout"] = bool(fresh.get("/api/auth/session").json().get("user"))
            return results
    finally:
        proc.terminate()
        proc.wait(timeout=10)


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
