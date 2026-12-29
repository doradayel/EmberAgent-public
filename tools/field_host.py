"""Disposable Linux side of field_probe. Read one setup envelope on private SSH stdin."""

import json
import os
import re
import select
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path

import psutil
import uvicorn
from fastapi.testclient import TestClient


def emit(data):
    print(json.dumps(data), flush=True)


def run():
    parent = Path.cwd()
    if (
        not re.fullmatch(r"/opt/ember-demo/\.tmp-field-[a-f0-9]{16}", str(parent))
        or not os.getuid()
        or parent.stat().st_uid != os.getuid()
        or parent.stat().st_mode & 0o077
        or os.getenv("EMBER_VAULT_SOCKET")
    ):
        raise RuntimeError("Private staging directory required")
    os.umask(0o077)
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        base = Path(tmp)
        setup = json.loads(sys.stdin.readline())
        for name, content in setup["source"].items():
            if not re.fullmatch(r"ember/(static/)?[\w.-]+\.(py|js|css|html)", name):
                raise ValueError("Unexpected source path")
            path = base / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        sys.path.insert(0, tmp)
        from ember.app import create_app
        from ember.demo import authenticate, provision, sample

        root = base / "synthetic"
        app = create_app(root, frame_origin="http://127.0.0.1:*")
        accounts = provision(root)
        if not setup["load"]:
            with closing(sqlite3.connect(root / "ember.sqlite3", isolation_level=None)) as db:
                db.execute("INSERT INTO projects VALUES ('second','Switch')")
                db.execute("INSERT INTO memberships VALUES ('second','alice','member')")
        with TestClient(app) as c:
            dataset = sample(c, accounts)
            if setup["load"]:
                owner = authenticate(c, "mentor", accounts["mentor"])
                for name in ("bob", "mentor"):
                    c.put(
                        "/api/projects/lab/datasets/" + dataset["id"] + "/grants/" + name,
                        headers=owner,
                        json={"read": True},
                    ).raise_for_status()
                c.post("/api/logout", headers=owner).raise_for_status()
        key, cert = base / "key", base / "public.pem"
        subprocess.run(
            [
                "/usr/bin/openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-subj",
                "/CN=127.0.0.1",
                "-days",
                "1",
                "-addext",
                "subjectAltName=IP:127.0.0.1",
                "-keyout",
                str(key),
                "-out",
                str(cert),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=setup["port"],
                ssl_keyfile=str(key),
                ssl_certfile=str(cert),
                log_level="critical",
                access_log=False,
                proxy_headers=False,
                timeout_graceful_shutdown=10,
            )
        )
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.05)
            if not server.started:
                raise RuntimeError("Startup failed")

            def size():
                return sum(p.stat().st_size for p in root.rglob("*") if p.is_file())

            proc = psutil.Process()
            free = psutil.virtual_memory().available
            peak = 0
            before = size()
            start = time.monotonic()
            if setup.get("outage"):
                # This isolated instance must survive one transport outage. Never keep it
                # alive indefinitely or depend on the lost SSH connection for cleanup.
                signal.signal(signal.SIGHUP, signal.SIG_IGN)
                emit(
                    {
                        "cert": cert.read_text(),
                        "accounts": {"alice": accounts["alice"]},
                        "temp": base.name,
                    }
                )
                while time.monotonic() - start < 360 and not (base / "finish").exists():
                    time.sleep(0.5)
                return
            emit({"cert": cert.read_text(), "accounts": accounts, "dataset": dataset})
            while time.monotonic() - start < 2400:
                peak = max(peak, proc.memory_info().rss)
                free = min(free, psutil.virtual_memory().available)
                if not thread.is_alive() or free < 256 * 1024**2:
                    raise RuntimeError("Resource guard")
                if select.select([sys.stdin], [], [], 0.25)[0]:
                    command = sys.stdin.readline().strip()
                    if not command or command == "stop":
                        break
                    if command == "reference" and not setup["load"]:
                        # Freeze the disposable service before exporting a final revocation reference.
                        import base64

                        from ember.core import connect, write

                        server.should_exit = True
                        thread.join(timeout=35)
                        if thread.is_alive():
                            raise RuntimeError("Freeze failed")
                        current = base / "reference"
                        current.mkdir()
                        with closing(connect(root)) as live, closing(connect(current)) as copy:
                            live.backup(copy)
                            copy.execute("PRAGMA journal_mode=DELETE")
                            with write(copy):
                                copy.execute("DELETE FROM sessions")
                                copy.execute("DELETE FROM uploads")
                            copy.execute("VACUUM")
                        emit(
                            {
                                "ember.sqlite3": base64.b64encode(
                                    (current / "ember.sqlite3").read_bytes()
                                ).decode()
                            }
                        )
                        break
                    if command == "backup" and not setup["load"]:
                        import base64

                        from ember.recovery import backup

                        folder = base / "backup"
                        backup(root, folder)
                        emit(
                            {
                                p.relative_to(folder).as_posix(): base64.b64encode(
                                    p.read_bytes()
                                ).decode()
                                for p in folder.rglob("*")
                                if p.is_file()
                            }
                        )
                    else:
                        raise ValueError("Invalid control")
        finally:
            server.should_exit = True
            thread.join(timeout=25)
        if thread.is_alive():
            raise RuntimeError("Server did not stop")
        with closing(sqlite3.connect(root / "ember.sqlite3")) as db:
            stats = {
                "server_peak_rss": peak,
                "min_available": free,
                "disk_growth": size() - before,
                "disk_free": shutil.disk_usage(root).free,
                "uptime": round(time.monotonic() - start, 2),
                "integrity": db.execute("pragma integrity_check").fetchone()[0],
                "counts": {
                    table: db.execute("select count(*) from " + table).fetchone()[0]
                    for table in (
                        "tasks",
                        "sessions",
                        "mcp_tokens",
                        "methods",
                        "review_rounds",
                        "objects",
                    )
                },
                "audit": dict(
                    db.execute("select action,count(*) from audit where result='ok' group by action")
                ),
            }
    emit(stats)


if __name__ == "__main__":
    run()
