import asyncio
import json
from contextlib import closing

import pytest
from pydantic import ValidationError

from ember import web_model
from ember.core import connect
from tools.verify_ui import model_fixture

API = "/api/projects/lab/web"
QUESTION = "只给模型的测试问题"


@pytest.fixture
def enabled(client):
    with model_fixture() as (provider, received):
        client.app.state.web_model = provider
        yield provider, received


def body(provider):
    return {
        "mode": "chat",
        "revision": provider.public()["revision"],
        "confirmed": True,
        "question": QUESTION,
        "history": [],
    }


def test_no_model_by_default(client, headers):
    assert client.get(API + "/model").status_code == 401
    assert client.get(API + "/model", headers=headers("alice")).json() == {"provider": None}
    assert client.get(API + "/model", headers=headers("other")).status_code == 403
    assert client.get(API + "/model", headers=headers("keeper")).status_code == 403
    config = web_model.Provider(endpoint="https://model.invalid/chat", model="local", api_key="test")
    assert client.post(API + "/chat", json=body(config), headers=headers("alice")).status_code == 424


def test_operator_config(tmp_path, monkeypatch):
    monkeypatch.delenv("EMBER_WEB_MODEL_CONFIG", raising=False)
    assert web_model.load_provider() is None
    path = tmp_path / "config.json"
    monkeypatch.setenv("EMBER_WEB_MODEL_CONFIG", str(path))
    config = {
        "model": "mock",
        "api_key": "test-private-secret",
        "endpoint": "https://model.invalid/v1/chat",
    }
    path.write_text(json.dumps(config))
    provider = web_model.load_provider()
    assert provider.public()["origin"] == "https://model.invalid"
    assert config["api_key"] not in repr(provider)
    for url in [
        "http://remote.invalid/chat",
        "http://127.0.0.1@other.invalid/chat",
        "https://x:77777/api",
        "https://user:key@host/chat",
        "https://host/chat?key=secret",
        "file:///etc/config",
    ]:
        path.write_text(json.dumps({**config, "endpoint": url}))
        with pytest.raises(ValueError, match="请检查网页模型配置") as exc:
            web_model.load_provider()
        assert config["api_key"] not in str(exc.value)
    with pytest.raises(ValidationError):
        web_model.Provider(**{**config, "api_key": "invalid\nvalue"})


def test_call_scope_limits_history_and_audit(enabled, client, headers, root):
    provider, received = enabled
    alice = headers("alice")
    info = client.get(API + "/model", headers=alice).json()["provider"]
    assert info == provider.public()
    assert provider.api_key.get_secret_value() not in str(info)
    request = body(provider)
    for field in [
        {"confirmed": False},
        {"revision": "0" * 64},
        {"endpoint": "https://other.invalid"},
        {"mode": "system"},
        {"question": " "},
        {"question": "a" * 8001},
        {"history": [{"role": "system", "content": "hi"}]},
        {"history": [{"question": "x", "answer": "y"}] * 7},
        {"history": [{"question": "x" * 8000, "answer": "y" * 16000}]},
    ]:
        assert client.post(API + "/chat", headers=alice, json={**request, **field}).status_code == 422
    for user in ["keeper", "other", "admin"]:
        assert client.post(API + "/chat", headers=headers(user), json=request).status_code == 403
    active = client.app.state.web_active
    active.add("alice")
    assert client.post(API + "/chat", headers=alice, json=request).status_code == 429
    active.clear()
    assert not received
    request.update(history=[{"question": "上文", "answer": "上轮回复"}], mode="polish")
    response = client.post(API + "/chat", headers=alice, json=request)
    assert response.status_code == 200 and not response.json()["truncated"]
    assert not active and len(received) == 1
    payload = received[0]
    assert "润色" in payload["messages"][0]["content"]
    assert payload["messages"][1:] == [
        {"role": "user", "content": "上文"},
        {"role": "assistant", "content": "上轮回复"},
        {"role": "user", "content": QUESTION},
    ]
    assert set(payload) == {"model", "stream", "max_tokens", "messages"}
    assert "alice" not in str(payload) and alice["Authorization"] not in str(payload)
    with closing(connect(root)) as db:
        rows = [tuple(r) for r in db.execute("SELECT * FROM audit")]
    for text in [QUESTION, response.json()["answer"], provider.api_key.get_secret_value(), "上轮回复"]:
        assert text not in str(rows)
    assert "web.model.send" in str(rows) and "web.model.reply" in str(rows)


def test_failed_provider_and_revocation(enabled, monkeypatch, client, headers):
    provider, _ = enabled
    alice = headers("alice")
    for question in ["test-bad-response", "test-redirect", "test-large"]:
        result = client.post(API + "/chat", headers=alice, json={**body(provider), "question": question})
        assert result.status_code == 424 and "provider-private" not in result.text
        assert not client.app.state.web_active

    async def revoke(*args):
        result = await asyncio.to_thread(client.post, "/api/logout", headers=alice)
        result.raise_for_status()
        return {"answer": "revoked-response"}

    monkeypatch.setattr(web_model, "complete", revoke)
    result = client.post(API + "/chat", headers=alice, json=body(provider))
    assert result.status_code == 401 and "revoked-response" not in result.text
