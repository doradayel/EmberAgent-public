"""Exercise the original portable engine from an isolated panel and optionally real DSH Web."""

import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from contextlib import closing, contextmanager
from http.client import HTTPConnection
from pathlib import Path

from ember.core import connect, write

from .campus_bridge import ROOT, Bridge
from .demo_fixture import fixture
from .dsh_client import session
from .plugin_catalog import PLUGINS
from .plugin_inputs import digest


class Observed(HTTPConnection):
    """Check the outgoing side of the local bridge, not just browser URLs."""

    def __init__(self, upstream):
        super().__init__("127.0.0.1", upstream.port, timeout=15)
        self.events = upstream.events

    def request(self, method, url, *args, **kwargs):
        allowed_posts = {"/api/login", "/api/logout", "/api/projects/lab/reviews"}
        allowed = method == "GET" or (method == "POST" and url in allowed_posts)
        if (method, url) == ("POST", "/api/projects/lab/snapshots"):
            self.events.append("reserve")
            allowed = True
        if method == "PUT" and re.fullmatch(
            "/api/projects/lab/datasets/[a-f0-9]{32}/grants/mentor", url
        ):
            allowed = True
        if re.fullmatch("/api/projects/lab/uploads/[a-f0-9]{32}/(0|publish)", url):
            allowed = method == ("PUT" if url.endswith("/0") else "POST")
            self.events.append("upload" if method == "PUT" else "publish")
        if not allowed or "/_local/" in url:
            self.events.append("unexpected")
            raise RuntimeError("Unexpected write or local path forwarded to the fixture")
        if url.startswith("/api/projects/lab/files/"):
            self.events.append("read")
        super().request(method, url, *args, **kwargs)

    def send(self, data):
        for marker in (b"local-only-sentinel", b"private-fixture.csv", b"X-Ember-Local:"):
            if marker in data:
                self.events.append("unexpected")
                raise RuntimeError("Private local input reached the upstream connection")
        super().send(data)


class FixtureUpstream:
    def __init__(self, port):
        self.port = port
        self.events = []

    def connect(self):
        return Observed(self)


@contextmanager
def panel(upstream, root):
    with Bridge(0, upstream, plugin_root=root) as bridge:
        thread = threading.Thread(target=bridge.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield "http://" + bridge.authority
        finally:
            bridge.shutdown()
            thread.join(timeout=5)


def browser(address, origin, passwords, base, archive):
    payload = json.dumps(
        {
            "address": address,
            "origin": origin,
            "passwords": passwords,
            "workspace": str(base),
            "archive": str(archive) if archive else None,
        }
    ).encode()
    subprocess.run(
        [shutil.which("pnpm"), "exec", "node", "tests/paper-plugin.mjs"],
        input=payload,
        check=True,
        timeout=360,
        cwd=ROOT,
        env=dict(os.environ, TEMP=str(base), TMP=str(base), TMPDIR=str(base)),
    )


def verify(base, archive, dsh):
    root, local = base / "service", base / "local"
    with fixture(root) as (port, passwords):
        with closing(connect(root)) as db, write(db):
            db.execute("INSERT INTO projects VALUES ('second','切换验证')")
            db.execute("INSERT INTO memberships VALUES ('second','alice','member')")
        upstream = FixtureUpstream(port)
        with panel(upstream, local) as origin:
            browser(origin, origin, passwords, base, archive)
        if dsh:
            log = base / "host.txt"
            with session(upstream, base / "work", observation=log, plugin_root=local) as (
                url,
                origin,
                _,
            ):
                browser(url, origin, passwords, base, None)
            events = log.read_text().splitlines()
            assert "started" in events and "blocked" not in events
        with closing(connect(root)) as db:
            assert not db.execute("SELECT 1 FROM sessions UNION ALL SELECT 1 FROM mcp_tokens").fetchone()
            assert db.execute("SELECT count(*) FROM review_rounds").fetchone()[0] == 2
            assert db.execute("SELECT count(*) FROM objects WHERE kind='snapshot'").fetchone()[0] == 1
        assert "unexpected" not in upstream.events
        assert upstream.events.count("read") == (3 if dsh else 2)
        assert [e for e in upstream.events if e != "read"] == ["reserve", "reserve", "upload", "publish"]
        records = list((local / "plugin-work").glob("*/run-*/run.json"))
        assert len(records) == (6 if dsh else 3)
        for record in records:
            assert not (record.parent / "inputs").exists()
            assert json.loads(record.read_text(encoding="utf-8"))["state"] in {"done", "cancelled"}
        print("PASS local request boundaries, input cleanup and session revocation")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip", required=True, type=Path, help="Approved, unmodified engine ZIP")
    parser.add_argument(
        "--dsh", action="store_true", help="Also check DSH Web with the same local install"
    )
    args = parser.parse_args()
    archive = args.zip.absolute()
    plugin = next(p for p in PLUGINS if p.id == "paper-data-check")
    if digest(archive) not in {engine.sha256 for engine in plugin.engines}:
        parser.error("Use the approved original ZIP")
    tmp = ROOT / ".tmp"
    tmp.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tmp, prefix="paper-") as folder:
        verify(Path(folder), archive, args.dsh)


if __name__ == "__main__":
    main()
