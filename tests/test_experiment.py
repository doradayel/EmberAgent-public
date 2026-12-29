from fastapi.testclient import TestClient

from ember.app import create_app
from ember.demo import SAMPLE, USERS, authenticate, sample
from examples.stations import summarize


def test_recipient_after_authors_logout_and_server_restart(client, root, tmp_path, headers):
    version = sample(client, dict.fromkeys(USERS, "Test-pass-1234"))
    project = "/api/projects/lab"
    source = tmp_path / "rain.csv"
    output = tmp_path / "result.csv"
    alice = headers("alice")
    source.write_bytes(
        client.get(project + "/files/" + version["files"][0]["id"], headers=alice)
        .raise_for_status()
        .content
    )
    summarize(source, output)
    assert source.read_bytes() == SAMPLE
    original = output.read_bytes()
    assert original.splitlines()[-1] == b"4,1,2.0,4.2"
    client.put(
        f"{project}/datasets/{version['id']}/grants/bob", headers=headers("mentor"), json={"read": True}
    ).raise_for_status()
    metadata = {
        "sources": [version["id"]],
        "recipients": ["bob"],
        "notes": "剔除 -999 后按测站求均值",
        "code": "stations-v1",
        "skills": "无",
        "parameters": "missing=-999",
        "confirmed": True,
        "files": [{"name": output.name, "size": len(original)}],
    }
    slot = (
        client.post(project + "/snapshots", headers=alice, json=metadata).raise_for_status().json()["id"]
    )
    url = f"{project}/uploads/{slot}"
    client.put(url + "/0", headers=alice, content=original).raise_for_status()
    client.post(url + "/publish", headers=alice, json={}).raise_for_status()
    client.post("/api/logout", headers=alice).raise_for_status()
    output.write_text("new local experiment")
    with TestClient(create_app(root)) as reopened:
        bob = authenticate(reopened, "bob", "Test-pass-1234")
        records = reopened.get(project + "/snapshots", headers=bob).raise_for_status().json()
        assert len(records) == 1
        assert records[0]["notes"] == metadata["notes"]
        result = records[0]["files"][0]
        assert reopened.get(project + "/files/" + result["id"], headers=bob).content == original
