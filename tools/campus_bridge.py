"""Loopback-only transport for one EmberAgent HTTPS server with a private trust anchor."""

import argparse
import ipaddress
import json
import math
import re
import secrets
import socket
import ssl
from contextlib import closing
from http.client import HTTPException, HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
ASSETS = (
    "app.js",
    "assistant.js",
    "data.js",
    "methods.js",
    "reviews.js",
    "style.css",
    "ui.js",
    "web.js",
    "plugins.js",
    "plugin-catalog.js",
    "plugin-share.js",
    "paper-check.js",
)
INDEX = ("/", "/index.html", "/web", "/web/")
LOCAL = re.compile(
    r"/_local/(?P<project>[A-Za-z0-9_-]{1,64})"
    r"(?:/upload/(?P<selection>[A-Za-z0-9_-]{1,128})/(?P<index>0|[1-9][0-9]{0,3})"
    r"|/install/(?P<plugin>[A-Za-z0-9_-]{1,64}))?"
)
PRIVATE = tuple(ipaddress.ip_network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
REQUEST = (
    "Authorization",
    "X-Ember-Request",
    "Content-Type",
    "Accept",
    "Range",
    "Origin",
    "MCP-Protocol-Version",
    "Mcp-Session-Id",
)
RESPONSE = (
    "Content-Type",
    "Content-Disposition",
    "Content-Range",
    "Accept-Ranges",
    "Content-Security-Policy",
    "X-Content-Type-Options",
    "Referrer-Policy",
    "Mcp-Session-Id",
    "WWW-Authenticate",
)


def destination(server):
    match = re.fullmatch(r"https://([A-Za-z0-9.-]{1,253}):([0-9]{1,5})/?", server)
    if not match:
        raise ValueError
    host, port = match[1].lower(), int(match[2])
    if not 0 < port <= 65535:
        raise ValueError
    if re.fullmatch(r"[0-9.]+", host):
        if not any(ipaddress.IPv4Address(host) in network for network in PRIVATE):
            raise ValueError
    elif not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,62}", host):
        raise ValueError
    return host, port


def resolve_private(host, port):
    records = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
    addresses = [info[4][0] for info in records]
    if not addresses or not all(any(ipaddress.IPv4Address(x) in n for n in PRIVATE) for x in addresses):
        raise ValueError("服务器须解析为校内私网 IPv4")
    return addresses[0]


def _unique(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError
    return value


def _finite(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError
    return number


class CampusConnection(HTTPSConnection):
    def connect(self):
        # Resolve once per connection. Dial that validated IP, but verify the DNS name in TLS.
        ip = resolve_private(self.host, self.port)
        with socket.create_connection((ip, self.port), timeout=self.timeout) as raw:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


class Upstream:
    def __init__(self, host, port, ca):
        # No system CAs, environment proxies, insecure mode or redirect handling.
        self.host, self.port = host, port
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.context.minimum_version = ssl.TLSVersion.TLSv1_2
        self.context.load_verify_locations(cafile=str(ca))

    def connect(self):
        # The only loopback TLS upstream is the operator's isolated SSH fixture.
        cls = HTTPSConnection if self.host == "127.0.0.1" else CampusConnection
        return cls(self.host, self.port, context=self.context, timeout=90)

    def check(self):
        with closing(self.connect()) as conn:
            conn.timeout = 10
            conn.request("GET", "/health")
            response = conn.getresponse()
            if response.status != 200 or json.loads(response.read(4097)) != {"ok": True}:
                raise ValueError


class Panel:
    """Keep the upstream identity and policy, but use this client's reviewed UI modules."""

    def __init__(self, parent=None):
        if parent is not None and not re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}", parent):
            raise ValueError
        self.parent = parent

    def serve_asset(self, handler):
        name = handler.path.removeprefix("/static/")
        if handler.command != "GET" or name not in ASSETS:
            return handler.send_error(404)
        asset = ROOT / "ember/static" / name
        if asset.resolve(strict=True) != asset:
            return handler.send_error(404)
        mime = "text/javascript" if asset.suffix == ".js" else "text/css"
        handler.send_content(asset.read_bytes(), mime + "; charset=utf-8")

    def serve_index(self, handler, response):
        csp = response.getheader("Content-Security-Policy")
        content = response.read(65537)
        if not csp or len(content) > 65536 or content.count(b"</head>") != 1:
            raise ValueError
        # Never derive frame policy from the URL or caller headers.
        if self.parent:
            csp += ", frame-ancestors " + self.parent
        framed = handler.headers.get("Sec-Fetch-Dest") == "iframe"
        if framed == bool(self.parent):
            tags = f'<meta name="ember-local" content="{handler.server.nonce}">'
            if self.parent:
                tags += f'<meta name="ember-dsh" content="{self.parent}">'
            content = content.replace(b"</head>", tags.encode() + b"</head>")
        handler.send_content(content, "text/html; charset=utf-8", policy=csp)


class Bridge(ThreadingHTTPServer):
    allow_reuse_address = False

    def __init__(self, port, upstream, *, plugin_root=None, engine_root=None):
        from .plugin_host import PluginHost

        self.upstream = upstream
        self.panel = Panel()
        self.nonce = secrets.token_urlsafe(32)
        self.plugins = PluginHost(plugin_root or ROOT / "local", engine_root=engine_root)
        super().__init__(("127.0.0.1", port), Handler)
        self.authority = f"127.0.0.1:{self.server_port}"

    def server_close(self):
        try:
            super().server_close()
        finally:
            self.plugins.close()

    def handle_error(self, request, client_address):
        # Do not disclose request data or exception traces from a worker.
        pass


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 90

    def log_message(self, *args):
        pass

    def send_error(self, code, *args):
        self.close_connection = True
        self.send_response_only(code)
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()

    def send_content(self, content, mime, *, status=200, policy=None, filename=None):
        self.send_response_only(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        if policy:
            self.send_header("Content-Security-Policy", policy)
        if filename:
            self.send_header(
                "Content-Disposition", "attachment; filename*=UTF-8''" + quote(filename, safe="")
            )
        self.end_headers()
        self.wfile.write(content)

    def _json(self, body, status=200):
        content = json.dumps(body, ensure_ascii=False, allow_nan=False).encode()
        self.send_content(content, "application/json; charset=utf-8", status=status)

    def _validate(self):
        authority = self.server.authority
        if self.headers.get_all("Host") != [authority]:
            return 403
        if not self.path.startswith("/") or "\\" in self.path or "#" in self.path:
            return 400
        if self.requestline.split()[1].startswith("//"):
            return 400
        if self.command != "GET":
            if self.headers.get_all("Origin", []) not in ([], ["http://" + authority]):
                return 403
            if self.headers.get("Sec-Fetch-Site", "none") not in ("same-origin", "none"):
                return 403
        if "Transfer-Encoding" in self.headers or len(self.headers.get_all("Content-Length", [])) > 1:
            return 400
        if not re.fullmatch(r"[0-9]{1,10}", self.headers.get("Content-Length", "0")):
            return 400
        if any(len(self.headers.get_all(name, [])) > 1 for name in REQUEST):
            return 400
        if self.command == "GET" and int(self.headers.get("Content-Length", 0)):
            return 400
        return None

    def _chunks(self, remaining):
        while remaining:
            block = self.rfile.read(min(65536, remaining))
            if not block:
                raise ConnectionError
            remaining -= len(block)
            yield block

    def _token(self):
        auth = re.fullmatch(r"Bearer ([A-Za-z0-9_-]{43})", self.headers.get("Authorization", ""))
        return auth[1] if auth else None

    def _member(self, project, token):
        # The only upstream data sent for identity validation is the session bearer.
        # Never forward the local request URL, nonce, job options or file bytes.
        with closing(self.server.upstream.connect()) as conn:
            conn.request("GET", "/api/me", headers={"Authorization": "Bearer " + token})
            response = conn.getresponse()
            if response.status in (401, 403):
                return response.status
            if response.status != 200:
                raise ValueError
            data = response.read(131073)
        if len(data) > 131072:
            raise ValueError
        user = json.loads(data, object_pairs_hook=_unique)
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", user["id"]):
            raise ValueError
        if not any(
            p["id"] == project and isinstance(p["roles"], list) and "member" in p["roles"]
            for p in user["projects"]
        ):
            return 403
        return user["id"]

    def _local(self):
        from .plugin_host import PluginError

        route = LOCAL.fullmatch(self.path)
        if not route or self.command != "POST":
            return self.send_error(404)
        if (
            self.headers.get_all("Origin") != ["http://" + self.server.authority]
            or self.headers.get_all("X-Ember-Local") != [self.server.nonce]
            or self.headers.get_all("Sec-Fetch-Site", ["same-origin"]) != ["same-origin"]
        ):
            return self.send_error(403)
        token = self._token()
        if not token:
            return self.send_error(401)
        binary = route["selection"] or route["plugin"]
        if self.headers.get("Content-Type") != (
            "application/octet-stream" if binary else "application/json"
        ):
            return self.send_error(415)
        if "Content-Length" not in self.headers or "Content-Encoding" in self.headers:
            return self.send_error(400)
        length = int(self.headers["Content-Length"])
        if length > (512 * 1024 * 1024 if binary else 128 * 1024):
            return self.send_error(413)
        project = route["project"]
        try:
            member = self._member(project, token)
        except (HTTPException, OSError, ValueError, KeyError, TypeError, RecursionError):
            return self._json({"detail": "无法核验本机会话，请检查连接。"}, 502)
        if isinstance(member, int):
            if member == 401:
                self.server.plugins.logout(token)
            return self._json({"detail": "请重新登录并核实项目资格。"}, member)
        host = self.server.plugins
        try:
            if route["selection"]:
                result = host.upload(
                    member, project, token, route["selection"], int(route["index"]), self.rfile, length
                )
            elif route["plugin"]:
                result = host.install(member, project, token, route["plugin"], self.rfile, length)
            else:
                try:
                    raw = self.rfile.read(length)
                    body = json.loads(
                        raw.decode(),
                        object_pairs_hook=_unique,
                        parse_constant=_finite,
                        parse_float=_finite,
                    )
                    if len(raw) != length or not isinstance(body, dict):
                        raise ValueError
                except (ValueError, RecursionError):
                    return self.send_error(400)
                result = host.request(member, project, token, body, self.server.upstream)
        except PluginError as exc:
            return self._json({"detail": str(exc)}, exc.status)
        except (HTTPException, OSError, ValueError, LookupError, TypeError, RuntimeError, OverflowError):
            return self._json({"detail": "本机任务未完成。"}, 500)
        if isinstance(result, tuple):
            content, filename = result
            return self.send_content(content, "application/octet-stream", filename=filename)
        self._json(result)

    def _forward(self):
        self.close_connection = True
        code = self._validate()
        if code:
            return self.send_error(code)
        sent = False
        try:
            # Neither malformed local URLs nor mistargeted local requests may fall
            # through to the HTTPS transport. Only known campus routes are forwarded.
            if "X-Ember-Local" in self.headers or self.path.startswith("/_local"):
                return self._local()
            if self.path.startswith("/static/"):
                return self.server.panel.serve_asset(self)
            page = self.command == "GET" and self.path in INDEX
            health = self.command == "GET" and self.path == "/health"
            if not (page or health or self.path.startswith(("/api/", "/mcp/"))):
                return self.send_error(404)
            route = self.path.partition("?")[0]
            token = self._token()
            # Stop local work even if the VPN is already down. The team service
            # still decides whether it can revoke the remote session.
            if token and self.command == "POST" and route == "/api/logout":
                self.server.plugins.logout(token)
            with closing(self.server.upstream.connect()) as conn:
                headers = {name: self.headers[name] for name in REQUEST if name in self.headers}
                length = int(self.headers.get("Content-Length", "0"))
                # Explicitly frame even zero-byte writes (e.g. logout).
                headers["Content-Length"] = str(length)
                conn.request(self.command, self.path, self._chunks(length), headers)
                response = conn.getresponse()
                if token and route == "/api/me" and response.status == 401:
                    self.server.plugins.logout(token)
                if 300 <= response.status < 400:
                    return self.send_error(502)
                if page and response.status == 200:
                    return self.server.panel.serve_index(self, response)
                self.send_response_only(response.status)
                for name in RESPONSE:
                    value = response.getheader(name)
                    if value is not None:
                        self.send_header(name, value)
                if response.length is not None:
                    self.send_header("Content-Length", str(response.length))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                sent = True
                self.end_headers()
                while block := response.read1(65536):
                    self.wfile.write(block)
        except (HTTPException, OSError, ValueError):
            if not sent:
                self.send_error(502)

    do_GET = do_POST = do_PUT = do_DELETE = _forward


def main():
    parser = argparse.ArgumentParser(description="EmberAgent 本机 HTTPS 连接桥")
    parser.add_argument("--server", required=True)
    parser.add_argument("--ca", type=Path, required=True)
    parser.add_argument("--port", type=int, default=18765)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--open", action="store_true", help="连接成功后打开浏览器")
    mode.add_argument("--dsh", action="store_true", help="同时启动独立 DSH Web 和个人课题组面板")
    args = parser.parse_args()
    try:
        if not 0 < args.port <= 65535:
            raise ValueError
        upstream = Upstream(*destination(args.server), args.ca)
        upstream.check()
        if args.check:
            print("校内 HTTPS 证书与服务状态已验证。")
            return
        if args.dsh:
            from .dsh_client import launch

            launch(upstream)
            return
        with Bridge(args.port, upstream) as server:
            print(f"已验证科研服务。请访问 http://{server.authority}/ ，按 Ctrl+C 停止。", flush=True)
            if args.open:
                import webbrowser

                webbrowser.open(f"http://{server.authority}/")
            server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    except (HTTPException, OSError, ValueError):
        parser.exit(1, "连接桥未启动，请核对私网地址、证书、网络、服务状态和本机端口。\n")


if __name__ == "__main__":
    main()
