"""Exercise a synthetic EmberAgent demo via HTTPS or a loopback tunnel.

Supply the demo password dictionary on stdin. Reports contain only fixed test
labels and counts/status codes, never credentials or application response bodies.
"""

import argparse
import base64
import hashlib
import json
import ssl
import sys
from contextlib import ExitStack
from urllib.parse import urlsplit
from uuid import uuid4

import httpx2

LAB = "/api/projects/lab"
SAMPLE = b"station,rain_mm\nA,2.3\nB,0.1\nC,-999\nD,1.4\nE,4.2\n"
OUTPUT = b"valid_rows,mean_mm\n4,2.0\n"


def check(value):
    if not value:
        raise ValueError("unexpected demo state")


def verify(client, passwords, report):
    tokens = {}

    def request(member, method, route, expected=(200,), **kwargs):
        headers = {"Authorization": "Bearer " + tokens[member]} if member in tokens else {}
        response = client.request(method, route, headers=headers, **kwargs)
        if response.status_code not in expected:
            report["unexpected_status"] = response.status_code
            raise ValueError("unexpected HTTP status")
        return response

    def get(member, route):
        return request(member, "GET", LAB + route).json()

    def post(member, route, body):
        return request(member, "POST", LAB + route, json=body).json()

    def rpc(member, method, params):
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        return request(member, "POST", "/mcp/lab", json=body).json()["result"]

    def call(member, name, **args):
        result = rpc(member, "tools/call", {"name": name, "arguments": args})
        return json.loads(result["content"][0]["text"])

    def logout(member):
        request(member, "POST", "/api/logout")
        request(member, "GET", "/api/me", (401,))
        report["logged_out"] += 1

    with ExitStack() as clean:
        report["step"] = "login"
        report["logged_out"] = 0
        for member in ("alice", "bob", "mentor"):
            login = request(
                member, "POST", "/api/login", json={"username": member, "password": passwords[member]}
            ).json()
            tokens[member] = login["token"]
            clean.callback(logout, member)
            who = request(member, "GET", "/api/me").json()
            check(who["id"] == member and any(p["id"] == "lab" for p in who["projects"]))
        check(len(set(tokens.values())) == 3)
        report["identities"] = 3

        report["step"] = "synthetic_fixture"
        (dataset,) = get("alice", "/datasets")
        (source,) = dataset["files"]
        check(dataset["version"] == "v3" and source["name"] == "rain.csv")
        check(source["sha256"] == hashlib.sha256(SAMPLE).hexdigest())
        check(get("bob", "/datasets") == [] and get("mentor", "/datasets") == [])
        oid = dataset["id"]
        grants = get("mentor", "/grants")
        check(len(grants) == 1 and grants[0]["id"] == oid and grants[0]["members"] == ["alice"])
        original = LAB + "/files/" + source["id"]
        check(request("alice", "GET", original).content == SAMPLE)
        report["source_denied_before"] = request("bob", "GET", original, (403, 404)).status_code

        report["step"] = "mcp"
        for member in ("alice", "bob"):
            key = member + "-mcp"
            tokens[key] = post(member, "/mcp-token", {})["token"]
            check(tokens[key] != tokens[member])
            rpc(key, "initialize", {"protocolVersion": "2025-11-25"})
            check("list_datasets" in {t["name"] for t in rpc(key, "tools/list", {})["tools"]})
        check(call("bob-mcp", "list_datasets") == [])
        check(call("alice-mcp", "list_datasets") == [dataset])
        chunk = call("alice-mcp", "read_dataset_file", file_id=source["id"])
        check(base64.b64decode(chunk["base64"]) == SAMPLE)
        check(get("alice", "/mcp-sources") == [oid])
        report["mcp_catalog_counts"] = [1, 0]

        report["step"] = "share_before_grant"
        body = {
            "files": [{"name": "demo-summary.csv", "size": len(OUTPUT)}],
            "sources": [oid],
            "recipients": ["bob"],
            "notes": "合成样例，排除缺测行后取均值",
            "code": "verify-campus-v1",
            "parameters": "missing=-999",
            "skills": "none",
            "confirmed": True,
        }
        report["share_denied_before"] = request(
            "alice", "POST", LAB + "/snapshots", (403,), json=body
        ).status_code

        def grant(read):
            request("mentor", "PUT", f"{LAB}/datasets/{oid}/grants/bob", json={"read": read})

        def restore():
            grant(False)
            check(get("mentor", "/grants") == grants)
            report["grants_restored"] = True

        report["step"] = "grant"
        report["grants_restored"] = False
        with ExitStack() as changes:
            changes.callback(restore)
            grant(True)
            check(call("bob-mcp", "list_datasets") == [dataset])
            check(request("bob", "GET", original).content == SAMPLE)
            report["step"] = "upload"
            uid = post("alice", "/snapshots", body)["id"]
            upload = "/uploads/" + uid

            def remove_or_withdraw():
                if any(s["id"] == uid for s in get("alice", "/snapshots")):
                    post("alice", f"/snapshots/{uid}/withdraw", {})
                    report["snapshot_withdrawn"] = True
                else:
                    request("alice", "DELETE", LAB + upload)

            changes.callback(remove_or_withdraw)
            request("alice", "PUT", LAB + upload + "/0", content=OUTPUT)
            item = post("alice", upload + "/publish", {})
            check(item["id"] == uid)
            report["step"] = "fetch"
            check(item in get("bob", "/snapshots"))
            link = LAB + "/files/" + item["files"][0]["id"]
            check(request("bob", "GET", link).content == OUTPUT)
            report["download_matches"] = True
            report["step"] = "revoke"
            grant(False)
            report["source_denied_after"] = request("bob", "GET", original, (403, 404)).status_code
            report["snapshot_denied_after"] = request("bob", "GET", link, (403, 404)).status_code
            check(not any(s["id"] == uid for s in get("bob", "/snapshots")))
            check(call("bob-mcp", "list_datasets") == [])
            report["mcp_denied_after"] = True

        report["step"] = "review"
        submission = {
            "request_id": uuid4().hex,
            "mentor": "mentor",
            "title": "合成演示稿",
            "url": "https://www.overleaf.com/project/000000000000000000000000",
            "label": "demo-v1",
            "question": "模拟送审，不访问外部项目",
        }
        review = post("alice", "/reviews", submission)
        check(review["round"] == 1 and review["status"] == "pending")
        path = f"/reviews/{review['paper_id']}/1"
        try:
            check(post("alice", "/reviews", submission) == review)
            check(get("mentor", path)["status"] == "pending")
            report["review_denied"] = request("bob", "GET", LAB + path, (403, 404)).status_code
            post(
                "mentor",
                path + "/return",
                {"request_id": uuid4().hex, "result_label": "demo-return", "comment": "模拟返还"},
            )
            check(get("alice", path)["status"] == "returned")
            report["review_returned"] = True
        finally:
            if get("alice", path)["status"] == "pending":
                post("alice", path + "/withdraw", {"request_id": uuid4().hex})
        report["step"] = "logout"
    for key in ("alice-mcp", "bob-mcp"):
        request(
            key, "POST", "/mcp/lab", (401,), json={"jsonrpc": "2.0", "method": "tools/list", "id": 2}
        )
    report["mcp_logout_denied"] = True
    report["step"] = "complete"


def main():
    parser = argparse.ArgumentParser(
        description="Verify an isolated synthetic demo. Read JSON passwords on stdin."
    )
    parser.add_argument("--server", required=True)
    parser.add_argument("--ca")
    args = parser.parse_args()
    report = {"ok": False, "step": "configuration"}
    try:
        url = urlsplit(args.server)
        check(
            url.hostname
            and url.username is None
            and url.path in ("", "/")
            and not url.query
            and not url.fragment
        )
        check(url.scheme == "https" or (url.scheme == "http" and url.hostname == "127.0.0.1"))
        passwords = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        check(all(isinstance(passwords[k], str) and passwords[k] for k in ("alice", "bob", "mentor")))
        with httpx2.Client(
            base_url=args.server,
            verify=ssl.create_default_context(cafile=args.ca),
            timeout=20,
            trust_env=False,
            follow_redirects=False,
        ) as client:
            verify(client, passwords, report)
        report["ok"] = True
    except Exception as exc:  # noqa: BLE001 - never echo a remote body, URL or input value on failure
        report["error_type"] = type(exc).__name__
    print(json.dumps(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
