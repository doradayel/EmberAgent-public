"""Create paired, foreground-only STCP clients for a managed FRP 0.71 relay."""

import argparse
import hashlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import tarfile
import tempfile
import tomllib
import zipfile
from pathlib import Path

from .campus_bridge import PRIVATE, destination

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "local/frp"
RELEASE = "0.71.0"
ARCHIVES = {
    "windows": ("windows_amd64.zip", "9e5062e3e5cf07e67144a3a4acf175ef6a2486f3605dd6cf288bae34ab39819f"),
    "linux": ("linux_amd64.tar.gz", "84f27e39f11169f7adcef8e8b70c9329de17747b1f14dad9fb95eef5682ea716"),
}


def run(*args, cwd=None):
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, timeout=45).stdout


def restrict(folder):
    folder.mkdir(mode=0o700)
    if os.name == "nt":
        sid = re.search(rb"S-1-\d+(?:-\d+)+", run("whoami.exe", "/user", "/fo", "csv", "/nh")).group()
        run(
            "icacls.exe",
            folder,
            "/inheritance:r",
            "/grant:r",
            f"*{sid.decode()}:(OI)(CI)F",
            "*S-1-5-18:(OI)(CI)F",
        )


def release(cache, system):
    suffix, expected = ARCHIVES[system]
    archive = cache / f"frp_{RELEASE}_{suffix}"
    if hashlib.sha256(archive.read_bytes()).hexdigest() != expected:
        raise ValueError(f"FRP 官方发行包校验失败 {archive.name}")
    return archive


def binary(dest, system):
    archive = release(HOME, system)
    prefix = f"frp_{RELEASE}_{system}_amd64/"
    if system == "windows":
        with zipfile.ZipFile(archive) as bundle:
            for name in ("frpc.exe", "LICENSE"):
                (dest / name).write_bytes(bundle.read(prefix + name))
    else:
        with tarfile.open(archive, "r:gz") as bundle:
            for name in ("frpc", "LICENSE"):
                (dest / name).write_bytes(bundle.extractfile(prefix + name).read())
        (dest / "frpc").chmod(0o700)


def initialize(visitor, cache):
    """Import only relay trust and its shared token, never an existing client's private key."""
    conf = tomllib.loads((visitor / "frpc.toml").read_text("utf-8-sig"))
    relay = {"ip": str(ipaddress.IPv4Address(conf["serverAddr"])), "port": conf["serverPort"]}
    if not 1 <= relay["port"] <= 65535 or conf["auth"]["method"] != "token":
        raise ValueError("中继配置不匹配")
    ca = visitor / "ca.crt"
    token = visitor / "client_token"
    if not token.read_bytes().strip() or not re.fullmatch(
        rb"-----BEGIN CERTIFICATE-----[A-Za-z0-9+/=\s]+-----END CERTIFICATE-----\s*", ca.read_bytes()
    ):
        raise ValueError("需要单张中继 CA 和非空令牌")
    if HOME.exists():
        raise ValueError("已有本机签发目录，禁止覆盖或重新生成 CA")
    files = [release(cache, system) for system in ARCHIVES]
    HOME.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=HOME.parent) as temp:
        stage = Path(temp) / "signer"
        restrict(stage)
        for src in (ca, token, *files):
            shutil.copyfile(src, stage / src.name)
        (stage / "relay.json").write_text(json.dumps(relay), encoding="ascii")
        make_issuer(stage)
        stage.rename(HOME)
    print("仅将此公开证书加入 frps 客户端信任链", HOME / "issuer.crt")


def make_issuer(folder):
    if any((folder / f"issuer.{ext}").exists() for ext in ("key", "crt")):
        raise ValueError("禁止覆盖已有签发密钥")
    (folder / "req.cnf").write_text("[req]\ndistinguished_name=subject\n[subject]\n", "ascii")
    run(
        "openssl",
        "req",
        "-config",
        "req.cnf",
        "-new",
        "-x509",
        "-newkey",
        "ec",
        "-pkeyopt",
        "ec_paramgen_curve:prime256v1",
        "-nodes",
        "-sha256",
        "-days",
        "1825",
        "-subj",
        "/CN=EmberAgent FRP Client CA",
        "-addext",
        "basicConstraints=critical,CA:TRUE,pathlen:0",
        "-addext",
        "keyUsage=critical,keyCertSign,cRLSign",
        "-addext",
        "extendedKeyUsage=clientAuth",
        "-keyout",
        "issuer.key",
        "-out",
        "issuer.crt",
        cwd=folder,
    )
    (folder / "client.ext").write_text(
        "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
        "extendedKeyUsage=clientAuth\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid\n",
        encoding="ascii",
    )


def issue(folder, identity, days):
    run(
        "openssl",
        "req",
        "-config",
        HOME / "req.cnf",
        "-new",
        "-newkey",
        "ec",
        "-pkeyopt",
        "ec_paramgen_curve:prime256v1",
        "-nodes",
        "-sha256",
        "-subj",
        "/CN=" + identity,
        "-keyout",
        "client.key",
        "-out",
        "client.csr",
        cwd=folder,
    )
    run(
        "openssl",
        "x509",
        "-req",
        "-in",
        "client.csr",
        "-CA",
        HOME / "issuer.crt",
        "-CAkey",
        HOME / "issuer.key",
        "-set_serial",
        "0x01" + secrets.token_hex(16),
        "-days",
        str(days),
        "-sha256",
        "-extfile",
        HOME / "client.ext",
        "-out",
        "client.crt",
        cwd=folder,
    )
    (folder / "client.csr").unlink()
    run(
        "openssl",
        "verify",
        "-CAfile",
        HOME / "issuer.crt",
        "-purpose",
        "sslclient",
        "client.crt",
        cwd=folder,
    )


def common(relay, identity):
    return f'''serverAddr = "{relay["ip"]}"
serverPort = {relay["port"]}
user = "{identity}"
loginFailExit = true
auth.method = "token"
auth.additionalScopes = ["HeartBeats", "NewWorkConns"]
auth.tokenSource.type = "file"
auth.tokenSource.file.path = "./client_token"
transport.wireProtocol = "v2"
transport.tls.enable = true
transport.tls.certFile = "./client.crt"
transport.tls.keyFile = "./client.key"
transport.tls.trustedCaFile = "./ca.crt"
'''


def configurations(relay, name, routes):
    suffix = name + "-" + secrets.token_hex(5)
    target, visitor = "device-" + suffix, "operator-" + suffix
    server, client = common(relay, target), common(relay, visitor)
    for kind, address, port, local in routes:
        shared = secrets.token_urlsafe(32)
        server += f'''
[[proxies]]
name = "{kind}"
type = "stcp"
localIP = "{address}"
localPort = {port}
secretKey = "{shared}"
allowUsers = ["{visitor}"]
'''
        client += f'''
[[visitors]]
name = "visit-{kind}"
type = "stcp"
serverUser = "{target}"
serverName = "{kind}"
secretKey = "{shared}"
bindAddr = "127.0.0.1"
bindPort = {local}
'''
    return server, client


def ports(count, start):
    taken = {6000}
    for known in HOME.glob("device-*/visitor/frpc.toml"):
        taken.update(v["bindPort"] for v in tomllib.loads(known.read_text("ascii"))["visitors"])
    found = []
    for port in range(start or 6101, (start + count) if start else 7100):
        if port in taken:
            continue
        try:
            with socket.socket() as check:
                check.bind(("127.0.0.1", port))
        except OSError:
            continue
        found.append(port)
        if len(found) == count:
            return found
    raise ValueError("本机端口不可用，请指定其他 --port")


def routes_for(mode, start, ssh_port):
    if mode == "ssh":
        return [("ssh", "127.0.0.1", ssh_port, ports(1, start)[0])]
    campus = ROOT / "local/campus"
    address = (campus / "server.txt").read_text("utf-8-sig").strip()
    host, port = destination(address)
    private = ipaddress.IPv4Address(host)
    gateway = ipaddress.IPv4Address(json.loads((campus / "admin.json").read_text("utf-8-sig"))["hostIp"])
    if port != 8443 or not all(any(a in net for net in PRIVATE) for a in (private, gateway)):
        raise ValueError("请确认校园网私网地址")
    first, second = ports(2, start)
    return [("pilot", str(private), 8443, first), ("forwarded", str(gateway), 8443, second)]


def write_cmd(path, body):
    path.write_text(
        '@echo off\nsetlocal\ncd /d "%~dp0" || exit /b 1\n'
        + body
        + '\nset "status=%errorlevel%"\nif not "%status%"=="0" pause\nexit /b %status%\n',
        encoding="ascii",
        newline="\r\n",
    )


def make_client(folder, system, config, days, verifier):
    folder.mkdir(mode=0o700)
    binary(folder, system)
    for name in ("ca.crt", "client_token"):
        shutil.copyfile(HOME / name, folder / name)
    (folder / "frpc.toml").write_text(config, encoding="ascii", newline="\n")
    issue(folder, tomllib.loads(config)["user"], days)
    if system == "windows":
        write_cmd(
            folder / "start.cmd",
            'echo Keep this window open. Press Ctrl+C to stop.\n".\\frpc.exe" -c ".\\frpc.toml"',
        )
    else:
        script = folder / "start.sh"
        script.write_text(
            '#!/bin/sh\nset -eu\ncd "$(dirname "$0")"\numask 077\nexec ./frpc -c ./frpc.toml\n',
            encoding="ascii",
            newline="\n",
        )
        script.chmod(0o700)
    run(verifier, "verify", "-c", "frpc.toml", cwd=folder)


def pack(folder, name, system):
    paths = ["frpc.toml", "client.key", "client.crt", "client_token", "ca.crt", "LICENSE", "README.txt"]
    if system == "windows":
        output = folder.parent / f"{name}-windows-x64.zip"
        with zipfile.ZipFile(output, "x", zipfile.ZIP_DEFLATED) as archive:
            for path in paths + ["start.cmd", "frpc.exe"]:
                archive.write(folder / path, f"{name}/{path}")
    else:
        output = folder.parent / f"{name}-linux-x64.tar.gz"
        with tarfile.open(output, "x:gz") as archive:
            for path in paths + ["start.sh", "frpc"]:
                info = archive.gettarinfo(str(folder / path), f"{name}/{path}")
                info.mode = 0o700 if path in ("start.sh", "frpc") else 0o600
                info.uid = info.gid = 0
                info.uname = info.gname = ""
                with (folder / path).open("rb") as stream:
                    archive.addfile(info, stream)
    return output.name


def generate(name, system, mode, days, start=None, ssh_port=22):
    if not re.fullmatch("[a-z][a-z0-9-]{0,31}", name) or name in {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"{s}{n}" for s in ("com", "lpt") for n in range(1, 10)),
    }:
        raise ValueError("名称请用小写英文字母开头的短名称，可带数字和短横线")
    if (
        not 1 <= days <= 365
        or not 1 <= ssh_port <= 65535
        or (start is not None and not 1024 <= start <= (65534 if mode == "campus" else 65535))
    ):
        raise ValueError("证书有效期或端口超出范围")
    if mode not in {"campus", "ssh"} or system not in ARCHIVES:
        raise ValueError("不支持的系统或用途")
    dest = HOME / ("device-" + name)
    if dest.exists():
        raise ValueError("同名设备已存在，请换名。旧包仍然有效")
    relay = json.loads((HOME / "relay.json").read_text("ascii"))
    routes = routes_for(mode, start, ssh_port)
    remote, operator = configurations(relay, name, routes)
    with tempfile.TemporaryDirectory(dir=HOME) as tmp:
        work = Path(tmp) / "pair"
        work.mkdir()
        visitor = work / "visitor"
        verifier = visitor / "frpc.exe"
        make_client(visitor, "windows", operator, days, verifier)
        target = Path(tmp) / "target"
        make_client(target, system, remote, days, verifier)
        begin = (
            "解压到自己的私有目录，双击 start.cmd"
            if system == "windows"
            else ("在自己的私有目录用 tar -xzf 解压，进入解压目录后运行 ./start.sh")
        )
        scope = (
            "仅转发两个指定的 EmberAgent HTTPS 入口"
            if mode == "campus"
            else ("仅转发本机现有 SSH 服务，须另有 SSH 账号，建议使用公钥认证")
        )
        summary = "\n".join(f"{host}  TCP {port}" for _, host, port, _ in routes)
        (target / "README.txt").write_text(
            f"{name}  临时运维连接\n\n{begin}。{scope}。\n{summary}\n\n"
            f"请确认这是获准使用的电脑。证书从生成起有效 {days} 天。\n"
            "看见 start proxy success 后保持窗口打开并通知运维人员。结束时按 Ctrl+C。\n"
            "不会安装系统服务。压缩包和解压目录含中继令牌、设备证书和私钥，勿转发或上传公共网盘。"
            "使用结束后请从目标机清除两份文件。\n",
            encoding="utf-8-sig",
        )
        filename = pack(target, name, system)
        shutil.move(target.parent / filename, work / filename)
        if mode == "campus":
            for kind, _, _, _ in routes:
                shutil.copyfile(ROOT / "local/campus" / f"{kind}.pem", visitor / f"{kind}.pem")
            (visitor / "routes.json").write_text(json.dumps(routes), "ascii")
            write_cmd(
                visitor / "open.cmd",
                'pushd "..\\..\\..\\.." || exit /b 1\n'
                f"uv run --locked python -m tools.frp_panel {name} --open",
            )
        else:
            write_cmd(
                visitor / "ssh.cmd",
                'set "account="\nset /p "account=SSH user: "\n'
                'powershell.exe -NoProfile -Command "if ($env:account -notmatch '
                "'^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,62}$') {exit 2}; "
                f"ssh.exe -o HostKeyAlias=frp-{name} -o StrictHostKeyChecking=ask "
                f'-p {routes[0][3]} -l $env:account 127.0.0.1; exit $LASTEXITCODE"',
            )
        work.rename(dest)
    print("只交给对应机器的私密包", dest / filename)
    print("本机入口", dest / "visitor/start.cmd")
    for kind, _, _, local in routes:
        print(kind, f"127.0.0.1:{local}")
    return dest


def main():
    parser = argparse.ArgumentParser(description="给获准管理的机器生成限时 STCP 客户端和配套本机入口")
    commands = parser.add_subparsers(dest="action", required=True)
    init = commands.add_parser("init")
    init.add_argument("visitor", type=Path)
    init.add_argument("--cache", type=Path, default=ROOT / ".tmp/frp-releases")
    new = commands.add_parser("new")
    new.add_argument("name", nargs="?")
    new.add_argument("--system", choices=ARCHIVES)
    new.add_argument("--mode", choices=["ssh", "campus"])
    new.add_argument("--days", type=int)
    new.add_argument("--port", type=int, help="本机访问端口，留空自动选取")
    new.add_argument("--ssh-port", type=int, default=22)
    args = parser.parse_args()
    if args.action == "init":
        initialize(args.visitor, args.cache)
        return
    name = args.name or input("设备短名称（如 lab-pc） ").strip()
    system = args.system or (input("系统 windows / linux [windows] ").strip() or "windows")
    mode = args.mode or (input("用途 ssh / campus [ssh] ").strip() or "ssh")
    days = args.days if args.days is not None else (3 if mode == "campus" else 30)
    generate(name, system, mode, days, args.port, args.ssh_port)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"{Path(exc.cmd[0]).name} 操作失败，退出码 {exc.returncode}") from None
    except (OSError, ValueError, KeyError) as exc:
        raise SystemExit(f"生成失败，请核对配置和目录权限。{exc}") from None
