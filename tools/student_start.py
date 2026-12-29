"""Entrypoint for the extracted student kit. No operator or VPN configuration."""

import os
import shutil
import ssl
import sys
import webbrowser
from http.client import HTTPException
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    # The embedded runtime has a fixed ._pth and ignores cwd, user site and PYTHONPATH.
    sys.path.insert(0, str(ROOT))

from tools.campus_bridge import Bridge, Upstream, destination
from tools.dsh_client import launch


def prepare_student(base):
    for folder in ("temp", "agents"):
        (base / folder).mkdir()
    shutil.copytree(ROOT / "profile", base / "home/profiles/web")
    shutil.copyfile(ROOT / "workspace.yml", base / "workspace.yml")


def campus():
    endpoint = (ROOT / "server.txt").read_text(encoding="ascii").strip()
    upstream = Upstream(*destination(endpoint), ROOT / "pilot.pem")
    upstream.check()
    return upstream


def main(mode):
    if mode not in ("panel", "dsh"):
        raise SystemExit("请从解压后的 1-Panel.cmd 或 2-DSH.cmd 启动。")
    if mode == "dsh":
        install = Path(os.environ["LOCALAPPDATA"]) / "Programs/DeepSeek Harness"
        if not (install / "DeepSeek Harness.exe").is_file():
            raise SystemExit("未找到 DeepSeek Harness。可直接用 1-Panel.cmd 浏览，复算需安装 DSH。")
    print("正在验证课题组服务。校外请先连接学校 VPN。", flush=True)
    try:
        upstream = campus()
    except ssl.SSLError:
        raise SystemExit("证书校验失败。请检查电脑时间，向老师索取最新原包，不要跳过校验。") from None
    except (OSError, ValueError, HTTPException):
        raise SystemExit("无法连接。请检查校园网或学校 VPN，确认已完整解压，再联系老师。") from None
    print("已连接校内模拟环境。仅使用合成资料。请保留窗口，退出登录后按 Ctrl+C 结束。")
    if mode == "dsh":
        launch(upstream, prepare_profile=prepare_student)
    else:
        with Bridge(0, upstream) as server:
            url = f"http://{server.authority}/"
            print(f"若浏览器未打开，请在本机访问 {url}", flush=True)
            webbrowser.open(url)
            server.serve_forever(poll_interval=0.25)


if __name__ == "__main__":
    try:
        main(sys.argv[1] if len(sys.argv) == 2 else "")
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError):
        raise SystemExit("启动失败。请完整解压到个人可写的短路径，检查程序版本和目录权限。") from None
