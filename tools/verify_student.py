"""Run the extracted Windows kit on a synthetic fixture or check the campus login without credentials."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZipFile

from .build_student import FOLDER, ROOT

# The test runner (including Node and Playwright) stays outside the ZIP. Only
# the runtime in the extracted folder may import the client or run stations.py.
PROBE = r"""
import json, os, sys, shutil, threading
from contextlib import closing
from pathlib import Path
from http.client import HTTPConnection
from urllib.parse import urlsplit
sys.path.insert(0, str(Path("app").resolve()))
from tools import student_start as client
from tools.campus_bridge import ASSETS
from tools.dsh_client import session
assert all(not shutil.which(k) for k in ("pwsh", "node", "pnpm", "uv", "python"))
assert Path(sys.executable).resolve().is_relative_to(client.ROOT)
assert client.ROOT == Path("app").resolve()
port = int(sys.argv[1])
class Local:
    def connect(self):
        return HTTPConnection("127.0.0.1", port, timeout=10)
if port:
    client.campus = Local
up = client.campus()
with client.Bridge(0, up) as server:
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        for path in ("/", "/web", *("/static/" + name for name in ASSETS)):
            with closing(HTTPConnection(server.authority,timeout=20)) as conn:
                conn.request("GET", path)
                response = conn.getresponse()
                assert response.status == 200
                body = response.read()
                if path in ("/", "/web"):
                    assert b"/static/app.js" in body
                    assert f'<meta name="ember-local" content="{server.nonce}">'.encode() in body
                    if not port:
                        assert "校内模拟环境" in body.decode()
                else:
                    assert body.replace(b"\r\n", b"\n") == (
                        client.ROOT / "ember" / path[1:]
                    ).read_bytes().replace(b"\r\n", b"\n")
        if port:
            # Only the disposable fixture receives credentials. Never pass them on the command line.
            def post(path, payload, headers=None, expected=200):
                auth = {"Content-Type": "application/json", "Origin": "http://" + server.authority}
                with closing(HTTPConnection(server.authority, timeout=20)) as conn:
                    conn.request("POST", path, json.dumps(payload).encode(), auth | (headers or {}))
                    response = conn.getresponse()
                    assert response.status == expected
                    return json.loads(response.read())
            result = post("/api/login", {"username": "alice", "password": json.loads(sys.stdin.readline())})
            auth = {"Authorization": "Bearer " + result["token"]}
            local = auth | {"X-Ember-Local": server.nonce}
            catalog = post("/_local/lab", {"action": "list"}, local)
            assert isinstance(catalog["plugins"], list) and not catalog["jobs"]
            post("/api/logout", {}, auth)
            post("/_local/lab", {"action": "list"}, local, expected=401)
    finally:
        server.shutdown()
workspace = client.ROOT / "local/dsh-work"
with session(up, workspace, prepare_profile=client.prepare_student) as (address, origin, _):
    assert urlsplit(address).hostname == "127.0.0.1"
    print(json.dumps(dict(address=address,origin=origin,workspace=str(workspace))), flush=True)
    sys.stdin.readline()
"""


def check(folder, port=0, passwords=None):
    if bool(port) != bool(passwords):
        raise ValueError("Only synthetic sessions may supply credentials")
    env = dict(os.environ, TEMP=str(folder), TMP=str(folder), TMPDIR=str(folder))
    clean = {
        k: os.environ[k]
        for k in (
            "SystemRoot",
            "WINDIR",
            "COMSPEC",
            "LOCALAPPDATA",
            "APPDATA",
            "USERPROFILE",
            "TEMP",
            "TMP",
            "ProgramFiles",
            "ProgramFiles(x86)",
            "SystemDrive",
            "PROCESSOR_ARCHITECTURE",
            "PATHEXT",
        )
        if k in os.environ
    }
    clean.update(TEMP=str(folder), TMP=str(folder))
    clean["PATH"] = str(Path(os.environ["WINDIR"]) / "System32")
    kit = folder / FOLDER
    python = kit / "app/runtime/python.exe"
    with subprocess.Popen(
        [python, "-I", "-B", "-S", "-X", "utf8", "-c", PROBE, str(port)],
        cwd=kit,
        env=clean,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as proc:
        try:
            if port:
                proc.stdin.write(json.dumps(passwords["alice"]).encode() + b"\n")
                proc.stdin.flush()
            line = proc.stdout.readline()
            if not line:
                raise RuntimeError("Extracted client failed to start")
            data = json.loads(line)
            print("PASS extracted panel, embedded Python, no development tools on PATH", flush=True)
            subprocess.run(
                [shutil.which("node"), "tests/dsh-personal.mjs"],
                cwd=ROOT,
                env=env,
                input=json.dumps(dict(data, password=passwords)).encode(),
                check=True,
                timeout=300,
            )
        finally:
            proc.stdin.close()
            proc.wait(timeout=20)
        if proc.returncode:
            raise RuntimeError("Extracted client failed to stop")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kit", type=Path)
    parser.add_argument("--campus", action="store_true")
    args = parser.parse_args()
    digest = hashlib.sha256(args.kit.read_bytes()).hexdigest()
    if args.kit.name != f"{FOLDER}-win-x64-{digest[:12]}.zip":
        parser.error("Use the original ZIP produced by tools.build_student")
    folder = Path(tempfile.mkdtemp(dir=ROOT / ".tmp", prefix="学生 试用-"))
    with ZipFile(args.kit) as archive:
        archive.extractall(folder)
    if args.campus:
        check(folder)
    else:
        from .demo_fixture import fixture

        with fixture(folder / "service") as (port, passwords):
            check(folder, port, passwords)


if __name__ == "__main__":
    main()
