"""Build the local-only demo with pinned Windows wheels and no operator files."""

import hashlib
import io
import os
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .build_student import DIGEST, RUNTIME
from .campus_bridge import ASSETS, ROOT

FOLDER = "EmberAgent-Offline"
SERVER = (
    "__init__",
    "app",
    "core",
    "data",
    "demo",
    "identity",
    "mcp",
    "methods",
    "reviews",
    "storage",
    "web_csv",
    "web_model",
)
CLIENT = (
    "__init__",
    "campus_bridge",
    "demo_fixture",
    "paper_check",
    "plugin_catalog",
    "plugin_demo",
    "plugin_engines",
    "plugin_host",
    "plugin_inputs",
)
START = r"""@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
set "EMBER_VAULT_SOCKET="
set "EMBER_WEB_MODEL_CONFIG="
set "BROWSER="
set "TEMP=%CD%\app\.tmp"
set "TMP=%TEMP%"
set "TMPDIR=%TEMP%"
if not exist "%TEMP%" mkdir "%TEMP%" || exit /b 1
"app\runtime\python.exe" -I -B -S -X utf8 -m tools.plugin_demo
set "result=%errorlevel%"
popd
if not "%result%"=="0" pause
exit /b %result%
"""


def checked_bytes(root, name):
    file = root / name
    if file.resolve(strict=True) != file or not file.is_file():
        raise ValueError(f"只允许普通文件 {name}")
    return file.read_bytes()


def application(root):
    yield "Start.cmd", START.replace("\n", "\r\n").encode("ascii")
    guide = checked_bytes(root, "docs/offline.txt").decode("utf-8-sig")
    yield "使用说明.txt", ("\r\n".join(guide.splitlines()) + "\r\n").encode("utf-8-sig")
    yield "技术方案.png", checked_bytes(root, "docs/architecture.png")
    for directory, modules in (("ember", SERVER), ("tools", CLIENT)):
        for module in modules:
            name = f"{directory}/{module}.py"
            yield "app/" + name, checked_bytes(root, name)
    for asset in ("index.html", *ASSETS):
        name = "ember/static/" + asset
        content = checked_bytes(root, name)
        if asset == "app.js":
            # Keep the real campus client's VPN advice out of the offline login screen.
            original = "仅显示你获准访问的项目和材料。校外使用请先连接校园 VPN。".encode()
            if content.count(original) != 1:
                raise ValueError("请核对离线登录页提示")
            content = content.replace(
                original, "本机离线演示 · 请用启动窗口里的 alice 和随机密码，无需 VPN。".encode()
            )
        yield "app/" + name, content


def runtime(tmp):
    source = checked_bytes(tmp, RUNTIME)
    if hashlib.sha256(source).hexdigest() != DIGEST:
        raise ValueError("Python 嵌入包校验失败")
    with ZipFile(io.BytesIO(source)) as archive:
        for name in archive.namelist():
            data = archive.read(name)
            if name == "python314._pth":
                data = b"python314.zip\r\n.\r\n..\\packages\r\n..\r\n"
            yield "app/runtime/" + name, data


def dependencies(work):
    lock = work / "requirements.txt"
    target = work / "packages"
    subprocess.run(
        ["uv", "export", "--locked", "--no-dev", "--no-emit-project", "-o", str(lock), "--quiet"],
        cwd=ROOT,
        check=True,
    )
    subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "--target",
            str(target),
            "--python-version",
            "3.14.4",
            "--only-binary",
            ":all:",
            "--require-hashes",
            "--link-mode",
            "copy",
            "-r",
            str(lock),
            "--quiet",
        ],
        cwd=ROOT,
        check=True,
    )
    for file in sorted(target.rglob("*")):
        name = file.relative_to(target)
        # Exclude console launchers bound to the build machine, retain wheel licenses.
        if name.parts[0] in {"bin", "Scripts", ".lock"} or file.is_dir():
            continue
        if "__pycache__" in name.parts or file.suffix == ".pyc":
            continue
        yield "app/packages/" + name.as_posix(), checked_bytes(target, name)


def build():
    if os.name != "nt" or os.environ.get("PROCESSOR_ARCHITECTURE", "").upper() != "AMD64":
        raise RuntimeError("请在 Windows x64 上构建")
    tmp = ROOT / ".tmp"
    output = ROOT / "local/releases"
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tmp, prefix="offline-") as folder, io.BytesIO() as buf:
        with ZipFile(buf, "w") as archive:
            for entries in (application(ROOT), runtime(tmp), dependencies(Path(folder))):
                for name, data in entries:
                    entry = ZipInfo(f"{FOLDER}/{name}", (2026, 12, 29, 0, 0, 0))
                    archive.writestr(entry, data, compress_type=ZIP_DEFLATED)
        digest = hashlib.sha256(buf.getbuffer()).hexdigest()
        release = output / f"{FOLDER}-win-x64-{digest[:12]}.zip"
        with tempfile.NamedTemporaryFile(dir=output, delete=False) as staged:
            staged.write(buf.getbuffer())
        try:
            os.replace(staged.name, release)
        finally:
            Path(staged.name).unlink(missing_ok=True)
    print(f"{release.name}  {release.stat().st_size} bytes  SHA256 {digest}")
    return release


if __name__ == "__main__":
    build()
