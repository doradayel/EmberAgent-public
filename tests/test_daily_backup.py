import json
from types import SimpleNamespace

import pytest

from ember.demo import USERS, sample
from ember.recovery import restore
from tools import daily_backup


def test_mount_is_required_and_must_match(monkeypatch, tmp_path):
    monkeypatch.setattr(
        daily_backup.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(
            stdout=json.dumps({"filesystems": [{"fstype": "nfs4", "source": "test:/one"}]})
        ),
    )
    with pytest.raises(ValueError, match="来源"):
        daily_backup.verify_mount(tmp_path, "test:/two")
    other = tmp_path / "separate"
    other.mkdir()
    other.chmod(0o700)
    monkeypatch.setattr(
        daily_backup.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(
            stdout=json.dumps({"filesystems": [{"fstype": "ext4", "source": "test:/one"}]})
        ),
    )
    with pytest.raises(ValueError, match="来源"):
        daily_backup.verify_mount(other, "test:/one")


def test_delivery_rechecks_remote_copy(root, client, monkeypatch):
    sample(client, dict.fromkeys(USERS, "Test-pass-1234"))
    mount = root.parent / (root.name + "-offhost")
    mount.mkdir()
    monkeypatch.setattr(daily_backup, "verify_mount", lambda *args: None)
    report = daily_backup.deliver(root, root.parent, mount, "fake")
    target = mount / report["point"]
    assert report["files"] == 1
    assert restore(target, root.parent / (root.name + "-restore"), root)["files"] == 1
    monkeypatch.setattr(daily_backup, "_sha", lambda p: "broken" if p.is_relative_to(mount) else "ok")
    with pytest.raises(ValueError, match="回读"):
        daily_backup.deliver(root, root.parent, mount, "fake")
    partial = next(mount.glob("*/.incomplete")).parent
    with pytest.raises(ValueError):
        restore(partial, root.parent / (root.name + "-failed"), root)
