import csv
from contextlib import closing

import pytest
from fastapi import HTTPException

from ember import web_csv
from ember.core import connect
from ember.demo import SAMPLE, USERS, sample
from examples.stations import summarize

PROJECT = "/api/projects/lab"


def test_web_station_results_and_revocation(client, headers, root, monkeypatch):
    obj = sample(client, dict.fromkeys(USERS, "Test-pass-1234"))
    fid = obj["files"][0]["id"]
    path = root / "datasets" / obj["id"] / fid
    url = PROJECT + "/web/csv/" + fid
    body = {"missing": "-999"}
    alice = headers("alice")
    assert client.post(url, json=body).status_code == 401
    for user in ["bob", "other", "mentor", "keeper"]:
        denied = client.post(url, headers=headers(user), json=body)
        assert denied.status_code == 403 and "rain" not in denied.text
    assert client.post(url, headers=alice, json={"path": "rain.csv"}).status_code == 422
    result = client.post(url, headers=alice, json=body).raise_for_status().json()
    assert result["rows"] == 5
    assert result["columns"][0] == {"name": "station", "valid": 0, "missing": 0, "other": 5}
    rain = result["columns"][1]
    assert rain["min"] == 0.1 and rain["median"] == pytest.approx(1.85)
    output = root / "local.csv"
    summarize(path, output)
    control = [float(n) for n in output.read_text().splitlines()[1].split(",")]
    assert [rain[k] for k in ["valid", "missing", "mean", "max"]] == control == [4, 1, 2, 4.2]
    download = client.post(url, headers=alice, json={**body, "export": True}).raise_for_status()
    rows = list(csv.reader(download.content.decode("utf-8-sig").splitlines()))
    assert rows[2][:5] == ["2 · rain_mm", "4", "1", "0", "2.0"]
    assert path.read_bytes() == SAMPLE
    assert client.get(PROJECT + "/snapshots", headers=alice).json() == []
    with closing(connect(root)) as db:
        assert db.execute("SELECT count(*) FROM mcp_tokens").fetchone()[0] == 0
        logs = [tuple(r) for r in db.execute("SELECT * FROM audit WHERE action LIKE 'web.csv.%'")]
    assert "-999" not in str(logs) and "rain_mm" not in str(logs)
    original = web_csv.summarize

    def revoke(*args):
        client.put(
            PROJECT + f"/datasets/{obj['id']}/grants/alice",
            headers=headers("mentor"),
            json={"read": False},
        ).raise_for_status()
        return original(*args)

    monkeypatch.setattr(web_csv, "summarize", revoke)
    for export in [False, True]:
        result = client.post(url, headers=alice, json={**body, "export": export})
        assert result.status_code == 403 and "rain_mm" not in result.text


def test_csv_limits_and_text_handling():
    source = " =1+1,测量\nA,\nB,NaN\nC,Inf\nD, NA \nE, 0\n".encode("utf-8-sig")
    result = web_csv.summarize(source, "NA")
    assert result["columns"][1]["other"] == result["columns"][1]["missing"] == 2
    assert result["columns"][1]["mean"] == 0
    assert "1 · =1+1" in web_csv.export_table(result["columns"]).body.decode()
    for raw in [
        b"",
        b"x\n",
        b"x\ny,z",
        b"x\n\xff",
        b"x\n\0",
        b'x\n"q',
        b"x\n1e308\n1e308",
        b"x," * 32 + b"x",
    ]:
        with pytest.raises(HTTPException) as exc:
            web_csv.summarize(raw, "")
        assert exc.value.status_code == 422
    with pytest.raises(HTTPException) as exc:
        web_csv.summarize(b"x\n" + b"1\n" * 10001, "")
    assert exc.value.status_code == 413
