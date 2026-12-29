"""Run the student launcher with disposable data, or a login-free campus smoke test."""

import argparse
import json
import os
import shutil
import subprocess
import tempfile
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path

from .campus_bridge import Upstream, destination
from .dsh_client import ROOT, session


def verify(upstream, workspace, password=None):
    observation = workspace.parent / "transport-counts.txt"
    observation.touch(exist_ok=False)
    with session(upstream, workspace, observation=observation) as (address, origin, _):
        payload = {
            "address": address,
            "origin": origin,
            "workspace": str(workspace),
            "password": password,
        }
        tmp = str(workspace.parent)
        subprocess.run(
            [shutil.which("node"), "tests/dsh-personal.mjs"],
            cwd=ROOT,
            check=True,
            env=dict(os.environ, TEMP=tmp, TMP=tmp, TMPDIR=tmp),
            input=json.dumps(payload).encode(),
            timeout=300,
        )
    events = observation.read_text().splitlines()
    if "started" not in events or "blocked" in events or (password and "bridge" not in events):
        raise RuntimeError("Check host network policy and MCP transport")
    print(
        "DSH host socket observations", {k: events.count(k) for k in ("bridge", "loopback", "blocked")}
    )


def check_campus(workspace):
    config = ROOT / "local/campus"
    server = (config / "server.txt").read_text(encoding="utf-8-sig").strip()
    upstream = Upstream(*destination(server), config / "pilot.pem")
    upstream.check()
    verify(upstream, workspace)
    # Independent script checks. No account login or MCP token on the deployed service.
    for method, route in [("GET", "/api/me"), ("POST", "/mcp/lab")]:
        with closing(upstream.connect()) as conn:
            conn.request(
                method, route, b"{}" if method == "POST" else None, {"Content-Type": "application/json"}
            )
            if conn.getresponse().status != 401:
                raise RuntimeError("Unexpected anonymous response")
    print("PASS pinned HTTPS, anonymous /api/me and MCP denied (401)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--campus", action="store_true", help="Only check the deployed login and denials"
    )
    args = parser.parse_args()
    tmp = ROOT / ".tmp"
    tmp.mkdir(exist_ok=True)
    workspace = Path(tempfile.mkdtemp(dir=tmp, prefix="personal-")) / "work"
    if args.campus:
        check_campus(workspace)
    else:
        from ember.core import connect, write

        from .verify_ui import fixture

        root = workspace.parent / "service"
        with fixture(root) as (port, password):
            # Extra empty project only on our fresh local fixture, never on campus.
            with closing(connect(root)) as db, write(db):
                db.execute("INSERT INTO projects VALUES ('second','切换验证')")
                db.execute("INSERT INTO memberships VALUES ('second','alice','member')")

            class Local:
                def connect(self):
                    return HTTPConnection("127.0.0.1", port, timeout=10)

            verify(Local(), workspace, password)
            with closing(connect(root)) as db:
                actions = {
                    (actor, project, action)
                    for actor, project, action in db.execute(
                        "SELECT actor,project,action FROM audit WHERE result='ok'"
                    )
                }
                for member, project in (("alice", "lab"), ("alice", "second"), ("bob", "lab")):
                    for action in ("mcp.initialize", "mcp.tools.list"):
                        if (member, project, action) not in actions:
                            raise RuntimeError("Missing DSH discovery audit")
                if ("alice", "lab", "mcp.read") not in actions or ("bob", "lab", "mcp.read") in actions:
                    raise RuntimeError("Unexpected DSH read audit")
                if db.execute("SELECT 1 FROM sessions UNION ALL SELECT 1 FROM mcp_tokens").fetchone():
                    raise RuntimeError("Unexpected active credentials")
            print("PASS local discovery and file-read audit, zero sessions and MCP tokens")


if __name__ == "__main__":
    main()
