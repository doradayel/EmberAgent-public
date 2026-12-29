"""Access an EmberAgent HTTPS site through a paired local STCP visitor."""

import argparse
import hashlib
import json
import re
import socket
import ssl
import subprocess
import time
import tomllib
import webbrowser
import zipfile
from contextlib import closing, contextmanager
from http.client import HTTPException, HTTPSConnection

from .campus_bridge import Bridge, Upstream, destination
from .frp_kit import HOME, RELEASE, release


class VisitorConnection(HTTPSConnection):
    def __init__(self, host, port, context, local):
        super().__init__(host, port, context=context, timeout=90)
        self.local = local

    def connect(self):
        # Only the TCP dial goes to the loopback visitor. Never fall back to direct.
        with socket.create_connection(("127.0.0.1", self.local), self.timeout) as raw:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


class ViaVisitor(Upstream):
    def __init__(self, host, port, ca, local):
        super().__init__(host, port, ca)
        self.local = local

    def connect(self):
        return VisitorConnection(self.host, self.port, self.context, self.local)


def settings(name):
    if not re.fullmatch("[a-z][a-z0-9-]{0,31}", name):
        raise ValueError("设备名称无效")
    folder = HOME / ("device-" + name) / "visitor"
    config = tomllib.loads((folder / "frpc.toml").read_text("ascii"))
    rules = {v["serverName"]: v for v in config["visitors"]}
    clients = {}
    for kind, host, port, local in json.loads((folder / "routes.json").read_text("ascii")):
        if kind not in ("pilot", "forwarded") or port != 8443 or not 1024 <= local <= 65535:
            raise ValueError("目标配置异常")
        rule = rules[kind]
        if rule["type"] != "stcp" or rule["bindAddr"] != "127.0.0.1" or rule["bindPort"] != local:
            raise ValueError("访问端配置不匹配")
        destination(f"https://{host}:{port}")
        clients[kind] = ViaVisitor(host, port, folder / (kind + ".pem"), local)
    if set(clients) != {"pilot", "forwarded"}:
        raise ValueError("缺少校内入口")
    return folder, clients


@contextmanager
def visitor(folder, clients):
    exe = folder / "frpc.exe"
    with zipfile.ZipFile(release(HOME, "windows")) as archive:
        expected = archive.read(f"frp_{RELEASE}_windows_amd64/frpc.exe")
    if hashlib.sha256(exe.read_bytes()).digest() != hashlib.sha256(expected).digest():
        raise ValueError("本机 frpc 与发行包不匹配")
    with subprocess.Popen(
        [exe, "-c", "frpc.toml"],
        cwd=folder,
        creationflags=subprocess.CREATE_NO_WINDOW,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as process:
        try:
            import psutil

            child = psutil.Process(process.pid)
            required = {("127.0.0.1", c.local) for c in clients.values()}
            for _ in range(80):
                if process.poll() is not None:
                    break
                try:
                    bound = {
                        c.laddr for c in child.net_connections("tcp") if c.status == psutil.CONN_LISTEN
                    }
                except psutil.NoSuchProcess:
                    break
                if required <= bound:
                    yield
                    return
                time.sleep(0.25)
            raise RuntimeError("本机访问端未就绪，请检查证书、中继连接及端口占用")
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=6)


def verify(client):
    for path in ("/health", "/", "/web", "/api/me"):
        with closing(client.connect()) as conn:
            conn.timeout = 10
            conn.request("GET", path)
            response = conn.getresponse()
            if response.status != (401 if path == "/api/me" else 200):
                raise ValueError(f"{path} HTTP {response.status}")
            data = response.read(65537)
            if path == "/health" and json.loads(data) != {"ok": True}:
                raise ValueError("健康页响应异常")
            if path in ("/", "/web") and (
                b"</head>" not in data
                or "校内模拟环境".encode() not in data
                or not response.getheader("Content-Security-Policy")
            ):
                raise ValueError("站点页面校验失败")


def main():
    parser = argparse.ArgumentParser(description="仅经校内电脑验证 EmberAgent 并按需打开浏览器")
    parser.add_argument("name")
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args()
    folder, clients = settings(args.name)
    with visitor(folder, clients):
        ready = []
        for kind, client in clients.items():
            try:
                verify(client)
            except ssl.SSLCertVerificationError:
                print(kind, "证书与预期不符，未发送账号")
            except ValueError as error:
                print(kind, str(error))
            except (OSError, HTTPException) as error:
                print(kind, "连接未完成", type(error).__name__)
            else:
                print(kind, "证书、健康页、首页、网页助手和匿名访问限制均通过")
                ready.append(client)
        if not ready:
            raise SystemExit("暂无可用校内路径，请核对校内电脑的两个代理、路由及网关转发")
        if args.open:
            with Bridge(0, ready[0]) as bridge:
                print(f"请保持窗口打开，用完后按 Ctrl+C 关闭。http://{bridge.authority}/")
                webbrowser.open(f"http://{bridge.authority}/")
                bridge.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (ValueError, OSError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from None
