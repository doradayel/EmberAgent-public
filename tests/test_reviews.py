"""T7. These synthetic labels and URLs are never opened by the service."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

BASE = "/api/projects/lab/reviews"
URL = "https://www.overleaf.com/project/a0c0a0c0a0c0a0c0a0c0a0c0"
SUBMISSION = {
    "request_id": "first",
    "mentor": "mentor",
    "title": "私稿降雨估计",
    "url": URL,
    "label": "student-v1",
    "question": "保密问题",
}
RETURN = {"request_id": "return", "result_label": "review-v1", "comment": "保密批注"}


@pytest.fixture(autouse=True)
def default_host(monkeypatch):
    monkeypatch.delenv("EMBER_OVERLEAF_HOST", raising=False)


def assert_redacted(response):
    for private in [URL, "保密问题", "私稿降雨估计", "保密批注", "student-v1", "review-v1"]:
        assert private not in response.text


def test_rounds_and_final(client, headers):
    alice, mentor = headers("alice"), headers("mentor")
    submission = SUBMISSION.copy()
    for number, action in enumerate(["return", "return", "close"], start=1):
        submission.update(request_id=f"send-{number}", label=f"student-v{number}")
        row = client.post(BASE, headers=alice, json=submission).json()
        assert row["round"] == number and row["status"] == "pending"
        assert row["request_ids"] == [submission["request_id"]]
        assert client.post(BASE, headers=alice, json=submission).json() == row
        paper = row["paper_id"]
        if number > 1:
            assert paper == submission["paper_id"]
        conflict = client.post(BASE, headers=alice, json={**submission, "question": "更改载荷"})
        assert conflict.status_code == 409
        assert_redacted(conflict)
        submission.update(paper_id=paper)
        pending = client.post(BASE, headers=alice, json={**submission, "request_id": "other"})
        assert pending.status_code == 409
        path = f"{BASE}/{paper}/{number}/{action}"
        answer = {**RETURN, "result_label": f"review-v{number}", "request_id": f"done-{number}"}
        result = client.post(path, headers=mentor, json=answer).json()
        assert result["status"] == ("closed" if action == "close" else "returned")
        assert result["request_ids"] == [answer["request_id"]]
        assert client.post(path, headers=mentor, json=answer).json() == result
        assert (
            client.get(f"{BASE}/{paper}/{number}", headers=alice).json()["result_label"]
            == answer["result_label"]
        )
    assert client.post(BASE, headers=alice, json={**submission, "request_id": "four"}).status_code == 409
    history = client.get(BASE, headers=alice).json()
    assert [item["round"] for item in history] == [3, 2, 1]
    for user in ["bob", "admin", "ops", "other"]:
        listing = client.get(BASE, headers=headers(user), params={"q": SUBMISSION["title"]})
        assert listing.json() == [] if user == "bob" else listing.status_code == 403
        detail = client.get(f"{BASE}/{paper}/1", headers=headers(user))
        assert detail.status_code in {403, 404}
        assert_redacted(detail)
    audit = client.get("/api/ops/audit", headers=headers("ops"))
    assert_redacted(audit)
    assert sum(e["action"] == "review.submit" for e in audit.json()) == 3
    another = client.post(BASE, headers=alice, json=SUBMISSION).json()
    assert another["round"] == 1 and another["paper_id"] != paper


def test_correction_withdrawal_and_new_mentor(client, headers):
    alice, mentor, bob = headers("alice"), headers("mentor"), headers("bob")
    assert client.post(BASE, headers=mentor, json=SUBMISSION).status_code == 403
    assert client.post(BASE, headers=alice, json={**SUBMISSION, "mentor": "bob"}).status_code == 403
    paper = client.post(BASE, headers=alice, json=SUBMISSION).json()["paper_id"]
    base = f"{BASE}/{paper}"
    correction = {"request_id": "bad-invite", "comment": "无法打开标签"}
    assert (
        client.post(f"{base}/1/correct", headers=mentor, json={"request_id": "blank"}).status_code == 422
    )
    assert (
        client.post(f"{base}/1/correct", headers=mentor, json=correction).json()["status"]
        == "correction"
    )
    resubmit = {**SUBMISSION, "paper_id": paper, "request_id": "second"}
    assert client.post(BASE, headers=bob, json=resubmit).status_code == 404
    assert client.post(BASE, headers=alice, json=resubmit).json()["round"] == 2
    assert (
        client.post(f"{base}/2/withdraw", headers=alice, json={"request_id": "withdraw"}).json()[
            "status"
        ]
        == "withdrawn"
    )
    withdrawn = client.get(f"{base}/2", headers=mentor)
    assert withdrawn.status_code == 404
    assert_redacted(withdrawn)
    assert client.get(f"{base}/2", headers=alice).json()["status"] == "withdrawn"
    assert client.put(
        "/api/projects/lab/members/bob", headers=mentor, json={"roles": ["mentor"]}
    ).is_success
    third = {**resubmit, "mentor": "bob", "request_id": "third"}
    assert client.post(BASE, headers=alice, json=third).json()["round"] == 3
    assert [r["round"] for r in client.get(BASE, headers=bob).json()] == [3]
    assert [r["round"] for r in client.get(BASE, headers=mentor).json()] == [1]
    assert client.post(f"{base}/3/return", headers=mentor, json=RETURN).status_code == 404
    assert client.post(f"{base}/3/return", headers=bob, json=RETURN).is_success
    assert client.put(
        "/api/projects/lab/members/bob", headers=mentor, json={"roles": ["member"]}
    ).is_success
    assert client.get(BASE, headers=bob).json() == []
    replay = client.post(f"{base}/3/return", headers=bob, json=RETURN)
    assert replay.status_code == 403
    assert_redacted(replay)


def test_concurrent_withdraw_and_return(client, headers):
    alice, mentor = headers("alice"), headers("mentor")
    paper = client.post(BASE, headers=alice, json=SUBMISSION).json()["paper_id"]
    path = f"{BASE}/{paper}/1"
    barrier = Barrier(2)

    def race(action, auth, body):
        barrier.wait(timeout=5)
        return client.post(f"{path}/{action}", headers=auth, json=body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        withdrawal = pool.submit(race, "withdraw", alice, {"request_id": "cancel"})
        returned = pool.submit(race, "return", mentor, RETURN)
        success, conflict = sorted(
            [withdrawal.result(), returned.result()], key=lambda res: res.status_code
        )
    assert success.status_code == 200 and conflict.status_code == 409
    assert_redacted(conflict)
    assert client.get(path, headers=alice).json()["status"] == success.json()["status"]
    if success.json()["status"] == "withdrawn":
        assert client.get(path, headers=mentor).status_code == 404


def test_only_plain_project_urls(client, headers, monkeypatch):
    alice = headers("alice")
    for bad in [
        URL + "?token=secret",
        URL + "#private",
        URL + "/secret",
        URL.replace("https:", "http:"),
        URL.replace("www.", "alice:key@www."),
        URL.replace("project", "read"),
        URL.replace(".com", ".com.example.org"),
    ]:
        result = client.post(BASE, headers=alice, json={**SUBMISSION, "url": bad})
        assert result.status_code == 422
        assert_redacted(result)
    monkeypatch.setenv("EMBER_OVERLEAF_HOST", "tex.example.org:8443")
    assert client.post(BASE, headers=alice, json=SUBMISSION).status_code == 422
    local = URL.replace("www.overleaf.com", "tex.example.org:8443")
    assert client.post(BASE, headers=alice, json={**SUBMISSION, "url": local}).is_success
