import base64
import json

from ember.demo import SAMPLE, USERS, sample

API = "/api/projects/lab"
ENDPOINT = "/mcp/lab"


def test_read_only_scoped_mcp(client, headers):
    dataset = sample(client, dict.fromkeys(USERS, "Test-pass-1234"))
    alice = headers("alice")
    token = API + "/mcp-token"

    def issue(person):
        result = client.post(token, headers=headers(person)).raise_for_status().json()
        assert result["endpoint"] == ENDPOINT
        return {"Authorization": "Bearer " + result["token"]}

    def rpc(auth, method="tools/list", params=None, status=200):
        result = client.post(
            ENDPOINT,
            headers=auth,
            json={
                "jsonrpc": "2.0",
                "method": method,
                "params": params or {},
                "id": 3,
            },
        )
        assert result.status_code == status
        return result.json()

    def call(auth, name, args, status=200):
        result = rpc(auth, "tools/call", {"name": name, "arguments": args}, status)
        if status == 200:
            return json.loads(result["result"]["content"][0]["text"])

    mcp, bob = issue("alice"), issue("bob")
    for name in ("keeper", "other", "admin"):
        assert client.post(token, headers=headers(name)).status_code == 403
    assert client.get("/api/me", headers=mcp).status_code == 401
    assert client.get(ENDPOINT, headers=mcp).status_code == 405
    rpc(alice, status=401)
    rpc({**mcp, "Origin": "https://third-party.example"}, status=403)
    assert (
        rpc(mcp, "initialize", {"protocolVersion": "2025-06-18"})["result"]["protocolVersion"]
        == "2025-06-18"
    )
    assert (
        client.post(
            ENDPOINT, headers=mcp, json={"jsonrpc": "2.0", "method": "notifications/initialized"}
        ).status_code
        == 202
    )
    assert len(rpc(mcp)["result"]["tools"]) == 2
    assert "error" in rpc(mcp, "tools/call", {"name": "publish"})
    assert call(bob, "list_datasets", {}) == []
    assert call(mcp, "list_datasets", {"query": "rain"})[0]["id"] == dataset["id"]
    args = {"file_id": dataset["files"][0]["id"]}
    call(bob, "read_dataset_file", args, 403)
    assert base64.b64decode(call(mcp, "read_dataset_file", args)["base64"]) == SAMPLE
    assert client.get(API + "/mcp-sources", headers=alice).json() == [dataset["id"]]
    client.delete(API + "/mcp-sources", headers=alice).raise_for_status()
    assert client.get(API + "/mcp-sources", headers=alice).json() == []
    client.put(
        API + "/datasets/" + dataset["id"] + "/grants/alice",
        headers=headers("mentor"),
        json={"read": False},
    ).raise_for_status()
    call(mcp, "read_dataset_file", args, 403)
    replacement = issue("alice")
    rpc(mcp, status=401)
    client.delete(token, headers=alice).raise_for_status()
    rpc(replacement, status=401)
    fresh = issue("alice")
    client.post("/api/logout", headers=alice).raise_for_status()
    rpc(fresh, status=401)
    events = client.get("/api/ops/audit", headers=headers("ops")).json()
    assert any(e["action"] == "mcp.tool.denied" and e["actor"] == "alice" for e in events)
    assert not any("publish" in str(e) for e in events if e["action"].startswith("mcp."))
