"""Verify only the configured campus origin. Optional interactive, read-only member comparison."""

import argparse
import hashlib
import ipaddress
import json
import os
import re
import shutil
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path

from .campus_bridge import Upstream, destination
from .dsh_client import ROOT
from .publish_dataset import password


def member_check(upstream):
    def call(method, path, status, body=None, token=None):
        with closing(upstream.connect()) as conn:
            headers = {"Content-Type": "application/json"}
            if token:
                headers["Authorization"] = "Bearer " + token
            conn.request(method, path, json.dumps(body).encode() if body is not None else None, headers)
            response = conn.getresponse()
            if response.status != status:
                raise RuntimeError("Unexpected access result")
            return json.loads(response.read())

    username = input("本人科研账号 ").strip()
    denied = input("运维核准的未授权合成文件编号 ").strip()
    if not re.fullmatch("[a-f0-9]{32}", denied):
        raise ValueError("Invalid file ID")
    identity = call("POST", "/api/login", 200, {"username": username, "password": password("个人密码 ")})
    token = identity["token"]
    try:
        api = "/api/projects/lab"
        rows = call("GET", api + "/datasets", 200, token=token)
        call("GET", api + "/files/" + denied + "?preview=true", 403, token=token)
        assistant = call("POST", api + "/mcp-token", 200, {}, token)["token"]

        def tool(name, args, status):
            return call(
                "POST",
                "/mcp/lab",
                status,
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": args},
                },
                assistant,
            )

        listed = json.loads(tool("list_datasets", {}, 200)["result"]["content"][0]["text"])
        if rows != listed:
            raise RuntimeError("MCP mismatch")
        tool("read_dataset_file", {"file_id": denied}, 403)
        fingerprint = [identity["id"], denied, sorted(r["id"] for r in rows)]
        return {
            "visible": len(rows),
            "denied": [403, 403],
            "scope": hashlib.sha256(json.dumps(fingerprint).encode()).hexdigest(),
        }
    finally:
        call("POST", "/api/logout", 200, {}, token)
        call("GET", "/api/me", 401, token=token)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--member", action="store_true")
    options = parser.parse_args()
    config = ROOT / "local/campus"
    host, port = destination((config / "server.txt").read_text(encoding="utf-8-sig").strip())
    ca = config / "pilot.pem"
    upstream = Upstream(host, port, ca)
    upstream.check()
    data = json.dumps({"host": host, "port": port, "ca": ca.read_text(encoding="ascii")}).encode()
    dsh = Path(os.environ["LOCALAPPDATA"]) / "Programs/DeepSeek Harness/DeepSeek Harness.exe"
    (ROOT / ".tmp").mkdir(exist_ok=True)
    sandbox = Path(tempfile.mkdtemp(dir=ROOT / ".tmp", prefix="path-"))
    base = {k: os.environ[k] for k in ("WINDIR", "PATH", "SystemRoot") if k in os.environ}
    base.update(
        TEMP=str(sandbox),
        TMP=str(sandbox),
        DSH_HOME=str(sandbox / "home"),
        DSH_AGENTS_HOME=str(sandbox / "agents"),
        DSH_TELEMETRY_MODE="DISABLED",
    )
    result = {
        "endpoint": hashlib.sha256(data).hexdigest(),
    }
    try:
        ipaddress.ip_address(host)
    except ValueError:
        result["dns"] = "domain"
    else:
        result["dns"] = "IP only"
    for label, exe in (("node", shutil.which("node")), ("dsh_runtime", dsh)):
        p = subprocess.run(
            [exe, ROOT / "tools/path_probe.mjs"],
            env=dict(base, ELECTRON_RUN_AS_NODE="1"),
            input=data,
            timeout=50,
            capture_output=True,
            check=False,
        )
        if p.returncode:
            raise SystemExit(label + " TLS check failed")
        result[label] = json.loads(p.stdout)
    result["anonymous"] = [200, 401, 401]
    if options.member:
        result["member"] = member_check(upstream)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
