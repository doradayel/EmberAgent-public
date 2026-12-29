"""Build the Windows student ZIP from an explicit list, never from a working directory tree."""

import hashlib
import io
import ipaddress
import json
import os
import re
import ssl
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .campus_bridge import ASSETS, ROOT, destination
from .dsh_client import prepare

RUNTIME = "python-3.14.4-embed-amd64.zip"
DIGEST = "cda80a9b1e75c0f1b4f9872ca1b417f0d19bce32facc811aea9180e70fad5fb9"
FOLDER = "EmberAgent-Student"
MODULES = (
    "tools/__init__.py",
    "tools/campus_bridge.py",
    "tools/dsh_client.py",
    "tools/student_start.py",
    "tools/plugin_host.py",
    "tools/plugin_inputs.py",
    "tools/plugin_catalog.py",
    "tools/plugin_engines.py",
    "tools/paper_check.py",
    "examples/stations.py",
)
PLUGIN = ("package.json", "host.js", "assistant.js", "client.js", "cordis.patch.yml")


def public_config(folder):
    address = (folder / "server.txt").read_text(encoding="utf-8-sig").strip()
    host, port = destination(address)
    # This distribution is for the existing private IPv4 site only.
    if port != 8443 or str(ipaddress.IPv4Address(host)) != host:
        raise ValueError("请核对校内模拟站地址")
    pem = (folder / "pilot.pem").read_text(encoding="ascii").strip()
    if not re.fullmatch(
        r"-----BEGIN CERTIFICATE-----\s+[A-Za-z0-9+/=\s]+-----END CERTIFICATE-----", pem
    ):
        raise ValueError("只能打包单张公开证书")
    public = ssl.DER_cert_to_PEM_cert(ssl.PEM_cert_to_DER_cert(pem))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.load_verify_locations(cadata=public)
    return {"server.txt": f"https://{host}:{port}\n".encode(), "pilot.pem": public.encode()}


def profile(base):
    # Use the repository's offline pnpm build. Ship the plugin itself, no link,
    # machine-specific path, pnpm store, credentials or developer DSH configuration.
    prepare(base)
    web = base / "home/profiles/web"
    plugin = web / "node_modules/ember-research-panel"
    if not plugin.samefile(ROOT / "dsh-plugin"):
        raise ValueError("未连接到本项目插件")
    package = json.loads((web / "package.json").read_text(encoding="utf-8-sig"))
    version = json.loads((plugin / "package.json").read_text())["version"]
    package["dependencies"] = {"ember-research-panel": version}
    files = {
        "profile/package.json": json.dumps(package, sort_keys=True).encode(),
        "profile/cordis.yml": b"[]\n",
        "profile/cordis.patch.yml": b"[]\n",
        "workspace.yml": (base / "workspace.yml").read_bytes(),
    }
    for name in PLUGIN:
        files["profile/node_modules/ember-research-panel/" + name] = (plugin / name).read_bytes()
    return files


def launcher(mode):
    return (
        (
            "@echo off\nsetlocal\nchcp 65001 >nul\n"
            'pushd "%~dp0" || exit /b 1\n'
            f'"app\\runtime\\python.exe" -I -B -S -X utf8 "app\\tools\\student_start.py" {mode}\n'
            'set "status=%errorlevel%"\npopd\nif not "%status%"=="0" pause\nexit /b %status%\n'
        )
        .replace("\n", "\r\n")
        .encode("ascii")
    )


def build():
    tmp = ROOT / ".tmp"
    runtime = (tmp / RUNTIME).read_bytes()
    if hashlib.sha256(runtime).hexdigest() != DIGEST:
        raise ValueError("Python 嵌入包文件校验失败")
    app = public_config(ROOT / "local/campus")
    with tempfile.TemporaryDirectory(dir=tmp, prefix="dsh-session-") as base:
        app.update(profile(Path(base)))
    for name in (*MODULES, *("ember/static/" + x for x in ASSETS)):
        src = ROOT / name
        if src.resolve(strict=True) != src:
            raise ValueError("拒绝外部链接")
        app[name] = src.read_bytes()
    with ZipFile(io.BytesIO(runtime)) as archive:
        for name in archive.namelist():
            if not re.fullmatch(r"[\w.-]+", name) or name in (".", ".."):
                raise ValueError("嵌入包目录异常")
            app["runtime/" + name] = archive.read(name)
    guide = (ROOT / "docs/student.txt").read_text(encoding="utf-8-sig")
    entries = {
        "1-Panel.cmd": launcher("panel"),
        "2-DSH.cmd": launcher("dsh"),
        "README.txt": guide.replace("\n", "\r\n").encode("utf-8-sig"),
        **{"app/" + k: v for k, v in app.items()},
    }
    output = ROOT / "local/releases"
    output.mkdir(parents=True, exist_ok=True)
    # A move out of a Windows TemporaryDirectory preserves its owner-only ACL.
    # Write the final bytes under releases so they inherit the normal project ACL.
    with io.BytesIO() as target:
        with ZipFile(target, "w") as archive:
            for name, content in sorted(entries.items()):
                info = ZipInfo(FOLDER + "/" + name, (2026, 12, 26, 0, 0, 0))
                archive.writestr(info, content, compress_type=ZIP_DEFLATED)
        digest = hashlib.sha256(target.getvalue()).hexdigest()
        release = output / f"{FOLDER}-win-x64-{digest[:12]}.zip"
        with tempfile.NamedTemporaryFile(dir=output, delete=False) as staged:
            staged.write(target.getvalue())
        try:
            os.replace(staged.name, release)
        finally:
            Path(staged.name).unlink(missing_ok=True)
    print(f"{release.name}  {release.stat().st_size} bytes  SHA256 {digest}")
    return release


if __name__ == "__main__":
    build()
