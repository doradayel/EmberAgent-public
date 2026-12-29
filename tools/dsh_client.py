"""Start one isolated Windows DSH Web process and its pinned loopback panel."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import webbrowser
from contextlib import contextmanager
from pathlib import Path
from queue import Empty, Queue
from urllib.parse import urlsplit

from .campus_bridge import ROOT, Bridge, Panel


def prepare(base):
    shell = shutil.which("pwsh")
    if not shell or not shutil.which("pnpm"):
        raise RuntimeError("请安装 PowerShell 7 和 pnpm，再启动个人入口。")
    result = subprocess.run(
        [
            shell,
            "-NoProfile",
            "-File",
            str(ROOT / "tools/dsh-profile.ps1"),
            "-PrepareOnly",
            "-Session",
            base.name,
        ],
        cwd=ROOT,
        check=False,
        env=dict(os.environ, TEMP=str(base), TMP=str(base), TMPDIR=str(base)),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=90,
    )
    if result.returncode:
        raise RuntimeError("未能离线准备独立配置，请检查 pnpm 和课题组插件。")


def start_process(base, workspace, origin, observation=None):
    install = Path(os.environ["LOCALAPPDATA"]) / "Programs/DeepSeek Harness"
    cli = install / "resources/app.asar/dsh/node_modules/@deepseek-ai/dsh-desktop-host/lib/cli.js"
    exe = install / "DeepSeek Harness.exe"
    if not exe.is_file():
        raise RuntimeError("未找到 DeepSeek Harness，请核对 Windows 安装位置。")
    keep = (
        "SystemRoot",
        "WINDIR",
        "PATH",
        "PATHEXT",
        "COMSPEC",
        "ProgramFiles",
        "ProgramFiles(x86)",
        "LOCALAPPDATA",
        "APPDATA",
        "USERPROFILE",
        "SystemDrive",
        "PROCESSOR_ARCHITECTURE",
    )
    env = {key: os.environ[key] for key in keep if key in os.environ}
    env.update(
        ELECTRON_RUN_AS_NODE="1",
        DSH_HOME=str(base / "home"),
        DSH_AGENTS_HOME=str(base / "agents"),
        DSH_TELEMETRY_MODE="DISABLED",
        EMBER_ORIGIN=origin,
        EMBER_PERSONAL="1",
        EMBER_PYTHON=sys.executable,
        EMBER_STATIONS=str(ROOT / "examples/stations.py"),
        TEMP=str(base / "temp"),
        TMP=str(base / "temp"),
    )
    extra = []
    if observation is not None:
        env["EMBER_NETWORK_OBSERVATION"] = str(observation)
        extra = ["--require", str(ROOT / "tests/observe-host.cjs")]
    return subprocess.Popen(
        [
            str(exe),
            "--expose-internals",
            *extra,
            str(cli),
            "--profile",
            "web",
            "--patch",
            str(base / "workspace.yml"),
            "--no-open",
            "--port",
            "0",
        ],
        cwd=workspace,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


def read_address(stream, addresses):
    # The Web URL grants access to this DSH. Never print the child output.
    for line in stream:
        match = re.search(rb"http://127\.0\.0\.1:\d+[^\s\x1b]*", line)
        if match and match[0].isascii():
            addresses.put_nowait(match[0].decode("ascii"))
            for _ in stream:
                pass
            return
    addresses.put_nowait(None)


@contextmanager
def session(upstream, workspace, *, observation=None, prepare_profile=prepare, plugin_root=None):
    tmp = ROOT / ".tmp"
    tmp.mkdir(exist_ok=True)
    base = Path(tempfile.mkdtemp(dir=tmp, prefix="dsh-session-"))
    workspace.mkdir(parents=True, exist_ok=True)
    prepare_profile(base)
    with Bridge(0, upstream, plugin_root=plugin_root) as bridge:
        origin = "http://" + bridge.authority
        child = start_process(base, workspace, origin, observation)
        addresses = Queue(maxsize=1)
        reader = threading.Thread(target=read_address, args=(child.stdout, addresses), daemon=True)
        reader.start()
        try:
            try:
                url = addresses.get(timeout=35)
            except Empty:
                url = None
            if not url:
                raise RuntimeError("DSH Web 启动失败。请核对安装版本和插件。")
            bridge.panel = Panel("http://" + urlsplit(url).netloc)
            thread = threading.Thread(target=bridge.serve_forever, args=(0.15,), daemon=True)
            thread.start()
            try:
                yield url, origin, child
            finally:
                bridge.shutdown()
                thread.join(timeout=5)
        finally:
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=10)
            reader.join(timeout=3)
            child.stdout.close()


def launch(upstream, *, prepare_profile=prepare):
    workspace = ROOT / "local/dsh-work"
    print("正在启动个人 DSH Web，请保留此窗口。", flush=True)
    try:
        with session(upstream, workspace, prepare_profile=prepare_profile) as (url, _, child):
            if not webbrowser.open(url):
                raise RuntimeError("未能打开 DSH Web，请检查默认浏览器。")
            print("如有欢迎页请点「继续」，按 Esc 跳过 API Key，再从侧栏打开「课题组」。", flush=True)
            print(
                f"个人工作区 {workspace}\n使用后退出课题组，再按 Ctrl+C 关闭本次 DSH 及本机入口。",
                flush=True,
            )
            while child.poll() is None:
                try:
                    child.wait(timeout=0.3)
                except subprocess.TimeoutExpired:
                    continue
            if child.returncode:
                raise RuntimeError("本次 DSH 已中止，请重新启动。")
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None
    except subprocess.TimeoutExpired:
        raise SystemExit("准备个人环境超时，请核对 pnpm 和 DSH。") from None
