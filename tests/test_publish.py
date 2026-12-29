"""Drive the maintenance prompts against the real ASGI app with synthetic files."""

import hashlib
from contextlib import closing, nullcontext

import httpx2 as httpx
import pytest

from ember.core import connect
from tools import publish_dataset as cli

PASSWORD = "Test-pass-1234"
ORIGIN = "http://127.0.0.1:8000"


@pytest.mark.parametrize(
    "value",
    [
        "http://example.org",
        "http://127.0.0.1.example.org",
        "http://192.168.0.1",
        "https://user:pass@example.org",
        "https://example.org/path",
        "https://example.org?token=secret",
        "https://example.org#secret",
        "http://127.0.0.1\\@example.org",
    ],
)
def test_reject_unsafe_origins(value):
    with pytest.raises(cli.Stop):
        cli.origin(value)
    assert cli.origin("https://team.example.org").scheme == "https"
    assert cli.origin("http://[::1]:8000").host == "::1"


@pytest.fixture
def run(monkeypatch, client):
    def factory(**options):
        assert options["base_url"] == httpx.URL(ORIGIN)
        assert options["trust_env"] is False
        assert options["follow_redirects"] is False
        assert options["verify"] is True
        return nullcontext(client)

    monkeypatch.setattr(cli.httpx, "Client", factory)

    def invoke(*files, version="v3", confirm=True, passwords=None, actor="keeper", upload=True):
        responses = iter(
            [
                actor,
                "校准",
                version,
                "上传" if upload else "取消",
                "更新参考值",
                version if confirm else "取消",
            ]
        )
        if passwords is None:
            passwords = [PASSWORD, PASSWORD]
        credentials = iter(passwords)
        monkeypatch.setattr("builtins.input", lambda prompt: next(responses))
        monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: next(credentials))
        rc = cli.main(["--server", ORIGIN, "--project", "lab", *map(str, files)])
        assert not list(credentials), "意外跳过密码输入"
        return rc

    return invoke


def test_interactive_release_checks_diffs_and_logs_out(run, root, tmp_path, capsys):
    data, old, new = (tmp_path / n for n in ("measure.csv", "old.csv", "new.csv"))
    data.write_bytes(b"0,1\n" * 550000)
    old.write_bytes(b"old")
    new.write_bytes(b"new")
    assert run(data, old) == 0
    data.write_bytes(b"2,3\n" * 550000)
    assert run(data, new, version="v4") == 0
    with closing(connect(root)) as db:
        assert db.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0
        uid = db.execute("SELECT id FROM objects WHERE version='v4'").fetchone()[0]
        assert not db.execute("SELECT 1 FROM uploads").fetchone()
        assert not db.execute("SELECT 1 FROM grants").fetchone()
    text = capsys.readouterr()
    assert not text.err and PASSWORD not in text.out
    assert uid in text.out and "已发布 v4" in text.out
    assert hashlib.sha256(data.read_bytes()).hexdigest() in text.out
    for action in ("修改  measure.csv", "删除  old.csv", "新增  new.csv"):
        assert action in text.out


def test_cancel_unauthorized_and_failed_reauthentication_discard_staging(run, root, tmp_path, capsys):
    file = tmp_path / "sample.csv"
    file.write_bytes(b"x,y\n1,2\n")
    assert run(file, upload=False, passwords=[]) == 1
    assert run(file, actor="alice", passwords=[PASSWORD]) == 1
    assert run(file, confirm=False, passwords=[PASSWORD]) == 1
    assert run(file, passwords=[PASSWORD, "wrong-second-password"]) == 1
    assert not list((root / "candidates").iterdir())
    with closing(connect(root)) as db:
        for table in ("objects", "uploads", "sessions"):
            assert not db.execute(f"SELECT 1 FROM {table}").fetchone()
    text = capsys.readouterr()
    for secret in (PASSWORD, "wrong-second-password", "Bearer "):
        assert secret not in text.err + text.out
