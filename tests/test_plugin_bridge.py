"""Exercise the real loopback endpoint and capture everything sent to the team service."""

import json
import socket
import threading
from http.client import HTTPResponse
from unittest.mock import Mock
from urllib.parse import quote

import pytest

from tools import plugin_host
from tools.campus_bridge import ASSETS, ROOT, Bridge

TOKEN = "T" * 43
AUTH = {"Authorization": "Bearer " + TOKEN}
MEMBER = {"id": "alice", "projects": [{"id": "lab", "roles": ["member"]}]}


class Campus:
    status = 200
    identity = MEMBER
    policy = "default-src 'self'; frame-ancestors 'none'"

    def __init__(self):
        self.requests = []

    def connect(self):
        return self

    def request(self, method, path, body=None, headers=None):
        self.requests.append((method, path, body, headers))
        self.path = path

    def getresponse(self):
        return self

    def getheader(self, name):
        assert name == "Content-Security-Policy"
        return self.policy

    def read(self, size):
        if self.path == "/api/me":
            return json.dumps(self.identity).encode()[:size]
        return b"<html><head></head><body>site banner</body></html>"

    def close(self):
        pass


@pytest.fixture
def client(tmp_path, monkeypatch):
    campus = Campus()
    host = Mock()
    factory = Mock(return_value=host)
    monkeypatch.setattr(plugin_host, "PluginHost", factory)
    with Bridge(0, campus, plugin_root=tmp_path) as server:
        factory.assert_called_once_with(tmp_path, engine_root=None)
        thread = threading.Thread(target=server.serve_forever, args=(0.03,), daemon=True)
        thread.start()

        def request(path="/_local/lab", body=b"{}", method="POST", **overrides):
            body = body or b""
            headers = {"Host": server.authority, "Content-Length": str(len(body))}
            if method == "POST":
                headers.update(
                    {
                        **AUTH,
                        "Origin": "http://" + server.authority,
                        "X-Ember-Local": server.nonce,
                        "Content-Type": "application/json",
                    }
                )
            headers.update(overrides)
            lines = [f"{method} {path} HTTP/1.1"]
            lines.extend(f"{k}: {v}" for k, v in headers.items() if v is not None)
            # Send the short framing probes as one write. Windows resets a connection
            # if the client is still transmitting a body when the server rejects its headers.
            with socket.create_connection(server.server_address, timeout=3) as conn:
                conn.sendall(("\r\n".join(lines) + "\r\n\r\n").encode() + body)
                with HTTPResponse(conn) as response:
                    response.begin()
                    return response.status, response.headers, response.read()

        try:
            yield campus, host, request
        finally:
            server.shutdown()
            thread.join(timeout=2)
    host.close.assert_called_once()


def test_panel_and_web_serve_local_assets(client):
    campus, _, request = client
    for path in ("/", "/web", "/web/"):
        status, headers, body = request(path, None, "GET")
        assert status == 200 and headers["Content-Security-Policy"] == campus.policy
        assert b'<meta name="ember-local" content="' in body and b"site banner" in body
        assert b"ember-dsh" not in body
    campus.requests.clear()
    for name in ASSETS:
        status, headers, body = request("/static/" + name, None, "GET")
        assert status == 200 and headers["Cache-Control"] == "no-store"
        assert body == (ROOT / "ember/static" / name).read_bytes()
    assert request("/static/unknown.js", None, "GET")[0] == 404
    assert not campus.requests


def test_no_forwarding_of_local_routes_or_misdirected_payloads(client):
    campus, host, request = client
    for route in ("/_local", "/_local/lab/unknown", "/_local/lab?x", "/api/login", "/mcp/lab"):
        assert request(route, b"private")[0] == 404
    for route in ("/_local/lab", "/_local/lab/upload/abc/0", "/%5Flocal/lab", "/unknown"):
        assert request(route, b"private", **{"X-Ember-Local": None})[0] >= 400
    for header, value in [
        ("Host", "example.invalid"),
        ("X-Ember-Local", "wrong"),
        ("Origin", None),
        ("Origin", "https://example.invalid"),
        ("Authorization", None),
        ("Authorization", "Bearer invalid"),
        ("Sec-Fetch-Site", "cross-site"),
        ("Content-Encoding", "gzip"),
        ("Content-Type", "text/plain"),
        ("Content-Length", "131073"),
    ]:
        assert request(**{header: value})[0] >= 400
    assert (
        request(
            "/_local/lab/install/foo",
            **{"Content-Type": "application/octet-stream", "Content-Length": str(512 * 1024 * 1024 + 1)},
        )[0]
        == 413
    )
    assert not campus.requests
    assert not host.mock_calls


def test_logout_cancels_local_work_even_if_upstream_is_offline(client):
    campus, host, request = client
    ordinary = {"X-Ember-Local": None}
    assert request("/api/logout", None, **ordinary, Origin="https://other.invalid")[0] == 403
    assert request("/api/logout", None)[0] == 404
    host.logout.assert_not_called()
    assert not campus.requests
    campus.getresponse = Mock(return_value=Mock(status=200, length=0))
    campus.getresponse.return_value.getheader.return_value = None
    campus.getresponse.return_value.read1.return_value = b""
    assert request("/api/logout", None, **ordinary)[0] == 200
    host.logout.assert_called_once_with(TOKEN)
    assert [r[:2] for r in campus.requests] == [("POST", "/api/logout")]
    assert campus.requests[0][3]["Authorization"] == AUTH["Authorization"]
    host.logout.reset_mock()
    campus.connect = Mock(side_effect=ConnectionError)
    assert request("/api/logout", None, **ordinary, Authorization="Bearer invalid")[0] == 502
    host.logout.assert_not_called()
    assert request("/api/logout", None, **ordinary)[0] == 502
    host.logout.assert_called_once_with(TOKEN)


def test_each_call_revalidates_and_only_sends_identity_header(client):
    campus, host, request = client
    host.request.return_value = {"ok": True}
    status, _, _ = request(body=b'{"action":"list"}')
    assert status == 200
    host.request.assert_called_once_with("alice", "lab", TOKEN, {"action": "list"}, campus)
    campus.identity = {"id": "alice", "projects": [{"id": "lab", "roles": ["maintainer"]}]}
    assert request()[0] == 403
    campus.identity = MEMBER
    assert request("/_local/other")[0] == 403
    campus.identity = {"id": "bad"}
    assert request()[0] == 502
    host.logout.assert_not_called()
    campus.status = 401
    assert request()[0] == 401
    host.logout.assert_called_once_with(TOKEN)
    campus.status = 302
    assert request()[0] == 502
    assert host.request.call_count == 1
    assert campus.requests == [("GET", "/api/me", None, AUTH)] * 6


def test_ordinary_session_expiry_cancels_local_work(client):
    campus, host, request = client
    campus.getresponse = Mock(return_value=Mock(status=401, length=0))
    campus.getresponse.return_value.getheader.return_value = None
    campus.getresponse.return_value.read1.return_value = b""
    assert request("/api/me", None, "GET", **AUTH)[0] == 401
    host.logout.assert_called_once_with(TOKEN)


def test_streaming_and_download(client):
    campus, host, request = client
    binary = {"Content-Type": "application/octet-stream"}
    host.upload.side_effect = lambda *args: {"read": args[-2].read(args[-1]).decode()}
    host.install.side_effect = host.upload.side_effect
    assert json.loads(request("/_local/lab/upload/s1/3", b"local-file", **binary)[2]) == {
        "read": "local-file"
    }
    assert host.upload.call_args.args[:5] == ("alice", "lab", TOKEN, "s1", 3)
    assert json.loads(request("/_local/lab/install/tool", b"local-zip", **binary)[2]) == {
        "read": "local-zip"
    }
    assert host.install.call_args.args[:4] == ("alice", "lab", TOKEN, "tool")
    host.request.return_value = b"<html>private</html>", "核对报告.html"
    status, headers, body = request(body=b'{"action":"openResult"}')
    assert status == 200 and body == b"<html>private</html>"
    assert headers["Content-Disposition"] == "attachment; filename*=UTF-8''" + quote("核对报告.html")
    assert headers["Content-Type"] == "application/octet-stream"
    assert headers["X-Content-Type-Options"] == "nosniff" and headers["Cache-Control"] == "no-store"
    assert campus.requests == [("GET", "/api/me", None, AUTH)] * 3


def test_malformed_payload_and_failed_handlers_do_not_fall_through(client):
    campus, host, request = client
    for body in (b"null", b"[]", b"\xff", b'{"a":NaN}', b'{"a":1e999}', b'{"a":1,"a":2}'):
        assert request(body=body)[0] == 400
    assert not host.mock_calls
    host.request.side_effect = plugin_host.PluginError(409, "任务已取消")
    status, _, body = request()
    assert status == 409 and json.loads(body) == {"detail": "任务已取消"}
    host.request.side_effect = RuntimeError("private context")
    status, _, body = request()
    assert status == 500 and b"private" not in body
    assert campus.requests == [("GET", "/api/me", None, AUTH)] * 8
