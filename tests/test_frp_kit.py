"""Synthetic credentials only. No connection to a relay or to a campus device."""

import json
import ssl
import tarfile
import tomllib
import zipfile
from unittest.mock import MagicMock

import pytest

from tools import frp_kit as kit
from tools import frp_panel as panel


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(kit, "ROOT", tmp_path)
    monkeypatch.setattr(kit, "HOME", tmp_path / "local/frp")
    monkeypatch.setattr(panel, "HOME", kit.HOME)
    kit.HOME.mkdir(parents=True)
    (kit.HOME / "relay.json").write_text('{"ip":"192.0.2.1","port":7000}')
    campus = tmp_path / "local/campus"
    campus.mkdir()
    (campus / "server.txt").write_text("https://192.168.1.11:8443/")
    (campus / "admin.json").write_text('{"hostIp":"10.1.1.20","password":"never-export"}')
    for f in ("pilot.pem", "forwarded.pem"):
        (campus / f).write_text("test")
    return kit.HOME


def test_campus_routes_are_distinct_and_paired(home):
    routes = kit.routes_for("campus", None, 22)
    remote, local = map(
        tomllib.loads, kit.configurations({"ip": "192.0.2.1", "port": 7000}, "pc", routes)
    )
    assert [(p["localIP"], p["localPort"]) for p in remote["proxies"]] == [
        ("192.168.1.11", 8443),
        ("10.1.1.20", 8443),
    ]
    assert len({v["bindPort"] for v in local["visitors"]}) == 2
    assert len({p["secretKey"] for p in remote["proxies"]}) == 2
    assert remote["user"] != local["user"]
    for cfg in (remote, local):
        assert cfg["transport"]["tls"]["trustedCaFile"] == "./ca.crt"
        assert cfg["auth"]["tokenSource"]["type"] == "file"
    for proxy, visitor in zip(remote["proxies"], local["visitors"], strict=True):
        assert visitor["type"] == proxy["type"] == "stcp"
        assert visitor["bindAddr"] == "127.0.0.1"
        assert visitor["serverName"] == proxy["name"]
        assert proxy["allowUsers"] == [local["user"]]
        assert visitor["serverUser"] == remote["user"]
        assert visitor["secretKey"] == proxy["secretKey"]
        assert "remotePort" not in proxy


@pytest.mark.parametrize("name", ["aux", "nul", "a&calc", "../escape", "lab pc", "x" * 33, ""])
def test_invalid_name(home, name):
    with pytest.raises(ValueError):
        kit.generate(name, "windows", "ssh", 3)


@pytest.mark.parametrize("address", ["127.0.0.1", "192.0.2.1", "169.254.1.2", "9.9.9.9"])
def test_reject_noncampus(home, address):
    (home.parent / "campus/admin.json").write_text(json.dumps({"hostIp": address}))
    with pytest.raises(ValueError):
        kit.routes_for("campus", None, 22)


def test_no_collision_or_overwrite(home):
    dest = home / "device-lab/visitor"
    dest.mkdir(parents=True)
    (dest / "frpc.toml").write_text("[[visitors]]\nbindPort = 6101\n")
    with pytest.raises(ValueError):
        kit.generate("lab", "windows", "campus", 3)
    for port in (6000, 6101):
        with pytest.raises(ValueError):
            kit.ports(1, port)
    kind, ip, port, local = kit.routes_for("ssh", None, 2222)[0]
    assert (kind, ip, port) == ("ssh", "127.0.0.1", 2222)
    assert local > 6101


@pytest.mark.parametrize("system", ["windows", "linux"])
def test_pack_is_whitelisted(home, system):
    src = home / "build"
    src.mkdir()
    allowed = {
        "frpc.toml",
        "client.key",
        "client.crt",
        "client_token",
        "ca.crt",
        "LICENSE",
        "README.txt",
    }
    allowed.update({"start.cmd", "frpc.exe"} if system == "windows" else {"start.sh", "frpc"})
    for name in allowed | {"issuer.key", "admin.json", "visitor.key", "test.log"}:
        (src / name).write_bytes(b"fixture")
    path = home / kit.pack(src, "pc", system)
    if system == "windows":
        with zipfile.ZipFile(path) as archive:
            paths = archive.namelist()
            assert not archive.testzip()
    else:
        with tarfile.open(path) as archive:
            paths = archive.getnames()
            assert archive.getmember("pc/frpc").mode == 0o700
            assert archive.getmember("pc/client.key").mode == 0o600
    assert set(paths) == {"pc/" + name for name in allowed}


def test_tcp_goes_to_visitor_but_host_and_tls_verify_the_site(monkeypatch):
    sock = MagicMock()
    dial = MagicMock(return_value=sock)
    monkeypatch.setattr(panel.socket, "create_connection", dial)
    ctx = MagicMock(spec=ssl.SSLContext)
    ctx.verify_mode = ssl.CERT_REQUIRED
    conn = panel.VisitorConnection("10.1.1.20", 8443, ctx, 6102)
    conn.request("GET", "/health")
    dial.assert_called_once_with(("127.0.0.1", 6102), 90)
    ctx.wrap_socket.assert_called_once_with(sock.__enter__(), server_hostname="10.1.1.20")
    assert b"Host: 10.1.1.20:8443\r\n" in ctx.wrap_socket.return_value.sendall.call_args.args[0]
