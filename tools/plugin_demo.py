"""Launch the student bridge against a new synthetic service, without campus access."""

import argparse
import tempfile
import webbrowser
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path

from ember.demo import USERS

from .campus_bridge import ROOT, Bridge
from .demo_fixture import fixture


class DemoService:
    def __init__(self, port):
        self.port = port

    def connect(self):
        return HTTPConnection("127.0.0.1", self.port, timeout=30)


@contextmanager
def demo(root):
    tmp = root / ".tmp"
    tmp.mkdir(exist_ok=True)
    if tmp.resolve() != tmp:
        raise ValueError("临时目录不能指向其他位置。")
    run = Path(tempfile.mkdtemp(dir=tmp, prefix="plugin-demo-"))
    inputs = run / "核对样例"
    inputs.mkdir()
    (inputs / "响应.csv").write_text("sample,response\nA,1\nB,2\nC,3\nD,4\n", encoding="utf-8-sig")
    (inputs / "核对清单.csv").write_text(
        "文件,工作表,区域,用途,图表,样本量,均值,样本标准差\n"
        "响应.csv,数据,B2:B5,合成样本,附表一,4,3.50,1.29\n",
        encoding="utf-8-sig",
    )
    # Reuse pinned engine installations only. All users, preferences and reports
    # live in the new demo directory, even if the same IDs exist on campus.
    with (
        fixture(run / "service") as (port, passwords),
        Bridge(
            0, DemoService(port), plugin_root=run / "local", engine_root=root / "local/plugins"
        ) as bridge,
    ):
        yield bridge, passwords, inputs


def main():
    parser = argparse.ArgumentParser(description="本机科研工具演示，仅供合成数据试用。")
    parser.add_argument("--no-open", action="store_true", help="仅显示地址，不自动打开浏览器")
    args = parser.parse_args()
    try:
        with demo(ROOT) as (bridge, passwords, inputs):
            address = f"http://{bridge.authority}/"
            print("EmberAgent  |  本机离线演示  |  无需 VPN")
            print("仅使用合成资料。请用下方本次随机密码，勿输入校内账号或密码。\n")
            for member, password in passwords.items():
                print(f"{USERS[member][0]}  {member:8s}  {password}")
            print("\n建议先用 alice 登录，点“网页助手”→“CSV 统计”→“开始统计”。")
            print("rain_mm 的均值应为 2.0。退出后换 bob 登录，观察同一项目里的权限差异。")
            print("\n可选演示（需另备 PaperDataCheck 引擎）")
            print("1. 用 alice 登录，在“科研工具”中启用“论文数据核对”。未安装时先选择原始 ZIP。")
            print("2. 点“本机核对”，展开“也可选择整个文件夹”。复制下面的路径选择样例目录。")
            print(f"   {inputs}")
            print("3. 已附核对清单。确认两份文件后运行，点“查看摘要”，应看到均值 3.50 与 2.50 不一致。")
            print(f"\n每次启动都使用新账号和设置。本次实例与结果保留在 {inputs.parent}")
            print(f"打开 {address} ，请保留此窗口，退出面板后按 Ctrl+C 停止。", flush=True)
            if not args.no_open:
                webbrowser.open(address)
            bridge.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
