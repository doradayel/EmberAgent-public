import pytest

from tools.build_offline import ROOT, RUNTIME, application, runtime


def test_demo_has_local_entry_point_and_no_operator_material():
    entries = dict(application(ROOT))
    assert {name for name in entries if not name.startswith("app/")} == {
        "Start.cmd",
        "使用说明.txt",
        "技术方案.png",
    }
    launcher = entries["Start.cmd"].decode("ascii")
    assert "-I -B -S -X utf8 -m tools.plugin_demo" in launcher and "%*" not in launcher
    assert 'set "EMBER_VAULT_SOCKET="' in launcher
    assert b"\n" not in entries["Start.cmd"].replace(b"\r\n", b"")
    assert "本机离线演示" in entries["app/ember/static/app.js"].decode()
    assert "临时账号" in entries["使用说明.txt"].decode("utf-8-sig")
    assert entries["技术方案.png"].startswith(b"\x89PNG\r\n\x1a\n")
    for name in entries:
        assert not any(part in name for part in ("local/", ".tmp/", "admin.json", "server.txt", ".pem"))
    assert "app/tools/pilot_password.py" not in entries
    assert "app/tools/student_start.py" not in entries


def test_offline_runtime_rejects_unrecognized_bytes(tmp_path):
    (tmp_path / RUNTIME).write_bytes(b"unapproved")
    with pytest.raises(ValueError, match="校验失败"):
        list(runtime(tmp_path))
