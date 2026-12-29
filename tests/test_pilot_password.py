"""Local disposable SQLite data only. No listener, live account or external connection."""

import io
import json
from contextlib import closing

import pytest

from ember.core import connect, hasher, verify_password
from ember.identity import register
from tools import pilot_password as cli

NEW = '模拟验证值-☀-"local"'
OLD = "Test-pass-1234"


@pytest.fixture
def pilot(root, monkeypatch):
    marker = root / "synthetic"
    monkeypatch.setattr(cli, "ROOT", root)
    monkeypatch.setattr(cli, "MARKER", marker)
    with closing(connect(root)) as db:
        marker.write_text(db.execute("SELECT id FROM instance").fetchone()[0] + "\n", encoding="ascii")
        for i, who in enumerate(("alice", "bob", "alice")):
            db.execute("INSERT INTO sessions VALUES(?,?,?)", (f"s{i}", who, 2000000000))
            db.execute("INSERT INTO mcp_tokens VALUES(?,?,?)", (f"t{i}", f"s{i}", "lab"))
        yield db


def send(monkeypatch, raw, args=None):
    monkeypatch.setattr(cli.sys, "stdin", io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8"))
    return cli.main(["alice", "--stdin"] if args is None else args)


def encoded(value):
    return json.dumps(value, ensure_ascii=False).encode("utf-8") + b"\n"


@pytest.mark.parametrize("prefix", [b"", b"\n"])
def test_reset_is_atomic_scoped_and_secret_free(pilot, monkeypatch, capsys, prefix):
    assert send(monkeypatch, prefix + encoded(NEW)) == 0
    assert verify_password(pilot, "alice", NEW)
    assert not verify_password(pilot, "alice", OLD)
    assert verify_password(pilot, "bob", OLD)
    assert [r[0] for r in pilot.execute("SELECT digest FROM sessions")] == ["s1"]
    assert [r[0] for r in pilot.execute("SELECT digest FROM mcp_tokens")] == ["t1"]
    event = pilot.execute("SELECT * FROM audit WHERE action='account.password_reset'").fetchone()
    assert event["object_id"] == "alice"
    assert json.loads(event["change"]) == {"sessions_revoked": 2, "mcp_tokens_revoked": 2}
    output = capsys.readouterr()
    for secret in (NEW, OLD, "模拟验证值", "$argon2"):
        assert secret not in output.out + output.err + str(dict(event))


def test_getpass_requires_tty_and_matching_confirmation(pilot, monkeypatch, capsys):
    assert send(monkeypatch, encoded(NEW), ["alice"]) == 1
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    values = iter([NEW, "another value", NEW, NEW])
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: next(values))
    assert cli.main(["alice", "--stdin"]) == 1
    assert cli.main(["alice"]) == 1
    assert verify_password(pilot, "alice", OLD)
    assert cli.main(["alice"]) == 0
    assert verify_password(pilot, "alice", NEW)
    text = capsys.readouterr()
    assert NEW not in text.out + text.err


def test_bad_input_and_duplicate_password_do_not_revoke(pilot, monkeypatch, capsys):
    pilot.execute("UPDATE members SET active=0,password_hash=? WHERE id='bob'", (hasher.hash(NEW),))
    for raw in (
        encoded("short"),
        encoded("z" * 257),
        encoded(NEW),
        encoded(OLD),
        encoded({"a": NEW}),
        b"not-json\n",
        b"\xff\n",
        b'"\x01"\n',
        b"x" * 5000,
    ):
        assert send(monkeypatch, raw) == 1
    for args in (["alice", "--root", "fake"], ["unknown"], ["--stdin", "admin", NEW]):
        assert send(monkeypatch, encoded(NEW), args) == 2
    output = capsys.readouterr()
    assert "模拟验证值" not in output.out + output.err
    assert pilot.execute("SELECT count(*) FROM sessions").fetchone()[0] == 3
    assert verify_password(pilot, "alice", OLD)


@pytest.mark.parametrize("fault", ["missing", "mismatch", "role", "project", "account", "disabled"])
def test_guarded_pilot_only(pilot, monkeypatch, fault):
    if fault == "missing":
        cli.MARKER.unlink()
    elif fault == "mismatch":
        cli.MARKER.write_text("a" * 32, encoding="ascii")
    elif fault == "role":
        pilot.execute("DELETE FROM memberships WHERE member='mentor' AND role='owner'")
    elif fault == "project":
        pilot.execute("INSERT INTO projects VALUES('third','额外项目')")
    elif fault == "account":
        pilot.execute("UPDATE members SET login='replacement' WHERE id='other'")
    else:
        pilot.execute("UPDATE members SET active=0 WHERE id='alice'")
    assert send(monkeypatch, encoded(NEW)) == 1
    assert not verify_password(pilot, "alice", NEW)
    assert pilot.execute("SELECT active FROM members WHERE id='alice'").fetchone()[0] == (
        fault != "disabled"
    )
    assert not pilot.execute("SELECT 1 FROM audit WHERE action='account.password_reset'").fetchone()
    assert pilot.execute("SELECT count(*) FROM mcp_tokens").fetchone()[0] == 3


def test_audit_failure_rolls_back_password_and_revocations(pilot, monkeypatch):
    pilot.execute("CREATE TRIGGER fail BEFORE INSERT ON audit BEGIN SELECT RAISE(ABORT,'test'); END")
    assert send(monkeypatch, encoded(NEW)) == 1
    assert verify_password(pilot, "alice", OLD)
    assert pilot.execute("SELECT count(*) FROM sessions").fetchone()[0] == 3
    assert pilot.execute("SELECT count(*) FROM mcp_tokens").fetchone()[0] == 3


@pytest.fixture
def trial(pilot):
    path = cli.MARKER.with_name("trial-group.json")
    group = {
        "instance": cli.MARKER.read_text().strip(),
        "project": "trial",
        "owner": "lead",
        "members": ["lead", "peer"],
    }
    path.write_text(json.dumps(group), encoding="utf-8")
    pilot.execute("INSERT INTO projects VALUES ('trial','独立试用课题')")
    for uid in group["members"]:
        register(pilot, "bootstrap", uid, uid, "research", OLD)
        pilot.execute("INSERT INTO memberships VALUES ('trial',?,'member')", (uid,))
    pilot.execute("INSERT INTO memberships VALUES ('trial','lead','owner')")
    return path, group


def test_trial_reset_keeps_original_accounts_and_password_policy(pilot, trial, monkeypatch):
    for user in ("lead", "peer", "alice"):
        cli._check(pilot, user)
    assert send(monkeypatch, encoded("short"), ["peer", "--stdin"]) == 1
    assert send(monkeypatch, encoded(NEW), ["peer", "--stdin"]) == 0
    assert verify_password(pilot, "peer", NEW)
    assert verify_password(pilot, "lead", OLD)
    assert send(monkeypatch, encoded(NEW + "2"), ["alice", "--stdin"]) == 0
    assert verify_password(pilot, "alice", NEW + "2")
    with pytest.raises(ValueError, match="12"):
        register(pilot, "bootstrap", "next", "新成员", "research", "short")


@pytest.mark.parametrize(
    "change",
    [
        {"instance": "0" * 32},
        {"owner": "peer"},
        {"members": ["lead", "peer", "peer"]},
        {"members": ["lead", "peer", "alice"]},
        {"members": ["lead", "peer", "bad\n"]},
        {"project": "lab"},
        {"project": None},
        {"unexpected": True},
    ],
)
def test_trial_manifest_must_match_instance_and_roles(pilot, trial, monkeypatch, change):
    path, group = trial
    path.write_text(json.dumps(group | change), encoding="utf-8")
    assert send(monkeypatch, encoded(NEW), ["lead", "--stdin"]) == 1
    assert not pilot.execute("SELECT 1 FROM audit WHERE action='account.password_reset'").fetchone()


def test_trial_refuses_missing_manifest_and_role_drift(pilot, trial, monkeypatch):
    path, _ = trial
    assert send(monkeypatch, encoded(NEW), ["unregistered", "--stdin"]) == 2
    pilot.execute("INSERT INTO memberships VALUES ('trial','peer','mentor')")
    assert send(monkeypatch, encoded(NEW)) == 1
    pilot.execute("DELETE FROM memberships WHERE project='trial' AND role='mentor'")
    path.unlink()
    assert send(monkeypatch, encoded(NEW)) == 1
    assert send(monkeypatch, encoded(NEW), ["peer", "--stdin"]) == 2
    assert not pilot.execute("SELECT 1 FROM audit WHERE action='account.password_reset'").fetchone()
    assert pilot.execute("SELECT count(*) FROM mcp_tokens").fetchone()[0] == 3
