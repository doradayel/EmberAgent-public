"""Loopback transport boundaries for the personal DSH Web profile."""

import io
import threading
from contextlib import closing
from http.client import HTTPConnection
from queue import Queue

import pytest

from tools.campus_bridge import Bridge
from tools.dsh_client import Panel, read_address


class TemporaryUpstream:
    offline = False
    status = 200
    policy = "default-src 'self'; frame-ancestors http://127.0.0.1:*"
    index = b"<html><head></head><body>campus marker</body></html>"

    def connect(self):
        if self.offline:
            raise ConnectionError
        return self

    def request(self, method, path, body, headers):
        assert method == "GET" and path == "/"

    def getresponse(self):
        return self

    def getheader(self, key):
        assert key == "Content-Security-Policy"
        return self.policy

    def read(self, limit):
        return self.index[:limit]

    def close(self):
        pass


@pytest.fixture
def client(tmp_path):
    upstream = TemporaryUpstream()
    with Bridge(0, upstream, plugin_root=tmp_path) as bridge:
        bridge.panel = Panel("http://127.0.0.1:12345")
        thread = threading.Thread(target=bridge.serve_forever, args=(0.05,), daemon=True)
        thread.start()

        def get(path="/", **headers):
            with closing(HTTPConnection(bridge.authority, timeout=2)) as conn:
                conn.request("GET", path, headers=headers)
                response = conn.getresponse()
                return response.status, response.headers, response.read()

        try:
            yield upstream, get
        finally:
            bridge.shutdown()
            thread.join(timeout=2)


def test_approved_parent_and_no_store(client):
    upstream, get = client
    status, headers, content = get(**{"Sec-Fetch-Dest": "iframe"})
    assert status == 200
    assert headers["Cache-Control"] == "no-store"
    assert (
        headers["Content-Security-Policy"]
        == upstream.policy + ", frame-ancestors http://127.0.0.1:12345"
    )
    assert b'<meta name="ember-dsh" content="http://127.0.0.1:12345">' in content
    assert b'<meta name="ember-local"' in content
    assert b"campus marker" in content
    assert get()[2] == upstream.index
    assert get("/static/assistant.js", Host="untrusted.example")[0] == 403
    assert get("/static/assistant.js")[0] == 200
    for origin in ["https://third.invalid", "http://localhost:80", "http://127.0.0.1:80/?url=x"]:
        with pytest.raises(ValueError):
            Panel(origin)


def test_outage_recovery_and_missing_policy(client):
    upstream, get = client
    upstream.offline = True
    assert get()[0] == 502
    assert get("/static/app.js")[0] == 200
    upstream.offline = False
    assert get()[0] == 200
    upstream.policy = None
    assert get()[0] == 502


def test_web_address_stays_in_memory(capsys):
    queue = Queue(maxsize=1)
    read_address(io.BytesIO(b"unrelated https://example.org/\nhttp://127.0.0.1:3401/\x1b[0m\n"), queue)
    assert queue.get_nowait() == "http://127.0.0.1:3401/"
    assert capsys.readouterr() == ("", "")


def test_private_dns_and_mixed_answers(monkeypatch):
    from tools.campus_bridge import destination, resolve_private

    assert destination("https://lab.internal:8443") == ("lab.internal", 8443)
    for bad in [
        "http://lab.internal:443",
        "https://127.0.0.1:443",
        "https://8.8.8.8:8443",
        "https://user@lab.internal:443",
        "https://lab..internal:8443",
        "https://lab.internal:0",
    ]:
        with pytest.raises(ValueError):
            destination(bad)
    answers = ["10.1.2.3"]
    monkeypatch.setattr(
        "socket.getaddrinfo", lambda *args: [(None, None, None, None, (a, 443)) for a in answers]
    )
    assert resolve_private("lab.internal", 443) == "10.1.2.3"
    answers.append("203.0.113.1")
    with pytest.raises(ValueError):
        resolve_private("lab.internal", 443)
