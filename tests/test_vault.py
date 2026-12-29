"""Two-party sealer protocol. Linux also exercises dir_fd/O_NOFOLLOW on the real candidate tree."""

import socket
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, nullcontext

import pytest

from ember import vault
from ember.core import connect

BASE = "/api/projects/lab"
DATA = b"n,value\n1,22\n"
PASSWORD = "Test-pass-1234"


@pytest.fixture
def pending(monkeypatch, root, client, headers):
    monkeypatch.setenv("EMBER_VAULT_SOCKET", str(root / "vault.sock"))
    if sys.platform != "linux":
        # Windows has no openat/O_NOFOLLOW. The daemon entry point itself remains Linux-only.
        monkeypatch.setattr(
            vault, "_readers", lambda folder: nullcontext(lambda fid: (folder / fid).open("rb"))
        )
    keeper = headers("keeper")
    uid = (
        client.post(
            BASE + "/datasets",
            headers=keeper,
            json={
                "dataset": "probe",
                "version": "v1",
                "password": PASSWORD,
                "files": [{"name": "raw.csv", "size": len(DATA)}],
            },
        )
        .raise_for_status()
        .json()["id"]
    )
    slot = f"{BASE}/uploads/{uid}"
    client.put(slot + "/0", headers=keeper, content=DATA).raise_for_status()
    file = client.get(slot, headers=keeper).raise_for_status().json()["files"][0]

    def publish():
        return client.post(
            slot + "/publish",
            headers=keeper,
            json={"reason": "test", "password": PASSWORD, "confirmed": True},
        )

    return uid, file["id"], publish


@contextmanager
def bridge(root, monkeypatch):
    with ThreadPoolExecutor(max_workers=1) as pool:
        api, daemon = socket.socketpair()
        with api, daemon:
            monkeypatch.setattr(vault, "_connect", lambda *args: api)

            def serve():
                with daemon:
                    vault._exchange(root, daemon)

            job = pool.submit(serve)
            yield job


def test_isolated_publication_and_missing_daemon_fail_closed(pending, root, monkeypatch):
    uid, fid, publish = pending
    assert publish().status_code == 503
    assert not (root / "datasets" / uid).exists()
    with bridge(root, monkeypatch) as job:
        result = publish().raise_for_status().json()
        job.result(timeout=3)
    target = root / "datasets" / uid / fid
    assert target.read_bytes() == DATA
    assert not target.stat().st_mode & 0o222
    assert not (root / "candidates" / uid).exists()
    assert result["id"] == uid
    with pytest.raises(PermissionError):
        vault._manifest(root, uid)


def test_cannot_overwrite_or_supply_manifest(pending, root, monkeypatch):
    uid, fid, publish = pending
    old = root / "datasets" / uid
    old.mkdir()
    (old / fid).write_bytes(b"protected")
    with bridge(root, monkeypatch) as job:
        assert publish().status_code == 409
        with pytest.raises(FileExistsError):
            job.result(timeout=3)
    assert (old / fid).read_bytes() == b"protected"
    api, daemon = socket.socketpair()
    with api, daemon:
        api.sendall(b'{"path":"../","files":[]}\n')
        with pytest.raises(ValueError):
            vault._exchange(root, daemon)


def test_digest_rechecked_on_private_copy(pending, root, monkeypatch):
    uid, fid, publish = pending
    original = vault._copy

    def changed(*args):
        (root / "candidates" / uid / fid).write_bytes(b"z" * len(DATA))
        original(*args)

    monkeypatch.setattr(vault, "_copy", changed)
    with bridge(root, monkeypatch) as job:
        assert publish().status_code == 409
        with pytest.raises(ValueError):
            job.result(timeout=3)
    assert not (root / "datasets" / uid).exists()


def test_session_rechecked_without_writer_lock_during_copy(pending, root, monkeypatch):
    uid, fid, publish = pending
    original = vault._copy

    def revoke(*args):
        original(*args)
        with closing(connect(root)) as db:
            db.execute("PRAGMA busy_timeout=100")
            db.execute("DELETE FROM sessions WHERE member='keeper'")

    monkeypatch.setattr(vault, "_copy", revoke)
    with bridge(root, monkeypatch) as job:
        assert publish().status_code == 401
        with pytest.raises(ValueError):
            job.result(timeout=3)
    assert not (root / "datasets" / uid).exists()
    assert (root / "candidates" / uid / fid).read_bytes() == DATA
    with closing(connect(root)) as db:
        assert not db.execute("SELECT 1 FROM objects").fetchone()
