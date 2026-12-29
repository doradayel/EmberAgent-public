"""Start the local pilot or run a storage-side operation from a trusted terminal."""

import argparse
import sqlite3
import tempfile
from pathlib import Path

import uvicorn

from . import administration
from .app import create_app


def main():
    parser = argparse.ArgumentParser(prog="uv run python -m ember")
    commands = parser.add_subparsers(required=True, dest="command")
    administration.add_options(commands)
    for action in ("demo", "serve", "backup", "restore"):
        sub = commands.add_parser(action)
        if action == "demo":
            sub.add_argument(
                "--test", action="store_true", help="仅用于浏览器自动测试，合成账号使用固定测试密码"
            )
        else:
            sub.add_argument("--root", type=Path, required=True)
        if action in ("demo", "serve"):
            sub.add_argument("--port", type=int, default=8765)
        if action == "serve":
            sub.add_argument("--frame-origin", help="允许嵌入面板的 DSH Web 来源")
        elif action == "backup":
            sub.add_argument("--to", type=Path, required=True)
        elif action == "restore":
            sub.add_argument("--source", type=Path, required=True)
            sub.add_argument("--current", type=Path, help="可核验的最新离组与撤权数据库所在目录")
    args = parser.parse_args()
    if args.command in ("init", "owner", "register"):
        from tools.publish_dataset import Stop

        try:
            administration.run(args)
        except (ValueError, Stop, sqlite3.IntegrityError) as error:
            parser.error(str(error))
        return
    if args.command == "demo":
        from fastapi.testclient import TestClient

        from .demo import USERS, provision, sample

        tmp = Path(".tmp")
        tmp.mkdir(exist_ok=True)
        root = Path(tempfile.mkdtemp(dir=tmp, prefix="demo-"))
        app = create_app(root, frame_origin="http://127.0.0.1:*")
        passwords = provision(root, password="Test-pass-1234" if args.test else None)
        with TestClient(app) as client:
            sample(client, passwords)
        print(f"本机合成数据演示，仅供测试。实例目录 {root}")
        if not args.test:
            for user, password in passwords.items():
                print(f"{USERS[user][0]}  {user:10s}  {password}")
        print(f"打开 http://127.0.0.1:{args.port}/ ，按 Ctrl+C 停止。", flush=True)
    elif args.command == "serve":
        from .web_model import load_provider

        if not (args.root / "ember.sqlite3").is_file():
            parser.error("未找到已初始化的实例")
        app = create_app(args.root, frame_origin=args.frame_origin, web_model_config=load_provider())
    else:
        from .recovery import backup, restore

        if args.command == "backup":
            print(backup(args.root, args.to))
        else:
            print(restore(args.source, args.root, args.current))
        return
    uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()
