"""Interactive maintenance client. No stored session, proxy inheritance, redirects or unattended mode."""

import argparse
import getpass
import hashlib
import os
import re
import ssl
import stat
import sys
import unicodedata
import warnings
from contextlib import ExitStack
from pathlib import Path

import httpx2 as httpx


class Stop(Exception):
    """Only fixed, safe messages may be displayed to the operator."""


def origin(value: str) -> httpx.URL:
    try:
        url = httpx.URL(value)
    except httpx.InvalidURL:
        raise Stop("服务地址格式错误")
    loopback = url.host in {"127.0.0.1", "::1"}
    if (
        not url.host
        or url.userinfo
        or url.raw_path != b"/"
        or url.fragment
        or any(c.isspace() or c in "\\@?#" for c in value)
        or not (url.scheme == "https" or (url.scheme == "http" and loopback))
    ):
        raise Stop("仅接受 HTTPS 服务根地址。本机测试可使用 http://127.0.0.1 或 http://[::1]")
    return url


def password(prompt):
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt)
        except getpass.GetPassWarning:
            raise Stop("当前终端不能隐藏输入，请使用独立的交互式终端")


def manifest(paths, opened):
    if not 1 <= len(paths) <= 64:
        raise Stop("请选择 1 至 64 个文件")
    result, names = [], set()
    for path in paths:
        name = unicodedata.normalize("NFKC", path.name)
        if (
            name.casefold() in names
            or name != name.strip()
            or len(name) > 120
            or any(unicodedata.category(c).startswith("C") for c in name)
            or not path.is_file()
            or path.is_symlink()
            or path.is_junction()
        ):
            raise Stop("只能选择名称有效且互不重复的普通文件，不接受链接和目录")
        names.add(name.casefold())
        handle = opened.enter_context(path.open("rb"))
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise Stop("候选文件不是普通文件")
        sha = hashlib.file_digest(handle, "sha256").hexdigest()
        handle.seek(0)
        result.append((handle, {"name": name, "size": info.st_size, "sha256": sha}))
    return result


def signature(item):
    return f"{item['size']} 字节  SHA-256 {item['sha256']}" if item else "无"


def show_changes(changes):
    print("\n请逐项核对本次与上一版的差异")
    if not changes:
        print("没有新增、修改或删除的文件。")
    for change in changes:
        before, after = change["before"], change["after"]
        action = "新增" if before is None else "删除" if after is None else "修改"
        print(f"{action}  {change['name']}\n  原 {signature(before)}\n  新 {signature(after)}")


def cleanup(client, method, path, headers, message):
    try:
        client.request(method, path, headers=headers).raise_for_status()
    except httpx.HTTPError:
        print(message, file=sys.stderr)


def publish(client, project, paths):
    if not re.fullmatch(r"[\w-]{1,64}", project):
        raise Stop("课题编号格式错误")
    base = f"/api/projects/{project}"
    user = input("独立维护账号：").strip()
    dataset = input("数据集名称（更正请沿用原名）：").strip()
    version = input("新版本号（如 v4）：").strip()
    if not user or not dataset or not re.fullmatch(r"v[1-9][0-9]{0,8}", version):
        raise Stop("请核对账号、数据集和版本号")

    with ExitStack() as opened:
        files = manifest(paths, opened)
        print(f"\n课题 {project}    数据集 {dataset}    新版本 {version}")
        print("以下是新版的完整文件清单。未列出的旧文件将在新版中移除。")
        for _, entry in files:
            print(entry["name"], signature(entry))
        if input("确认允许上传这些文件，请输入 上传：").strip() != "上传":
            raise Stop("已取消，未上传")

        secret = password("维护账号密码：")
        auth = (
            client.post("/api/login", json={"username": user, "password": secret})
            .raise_for_status()
            .json()
        )
        headers = {"Authorization": "Bearer " + auth["token"]}
        slot = None
        try:
            if not any(p["id"] == project and "maintainer" in p["roles"] for p in auth["projects"]):
                raise Stop("该账号没有这个课题的维护权限")
            reservation = (
                client.post(
                    base + "/datasets",
                    headers=headers,
                    json={
                        "dataset": dataset,
                        "version": version,
                        "password": secret,
                        "files": [{"name": item["name"], "size": item["size"]} for _, item in files],
                    },
                )
                .raise_for_status()
                .json()
            )
            del secret
            uid = reservation["id"]
            if not re.fullmatch("[a-f0-9]{32}", uid):
                raise Stop("服务返回的版本编号无效")
            slot = f"{base}/uploads/{uid}"
            print("候选编号", uid)
            for i, (stream, item) in enumerate(files):
                result = (
                    client.put(f"{slot}/{i}", headers=headers, content=stream).raise_for_status().json()
                )
                if result["sha256"] != item["sha256"]:
                    raise Stop("上传文件与已核对的本地文件不同，已停止发布")
            review = client.get(slot, headers=headers).raise_for_status().json()
            remote = [{k: f[k] for k in ("name", "size", "sha256")} for f in review["files"]]
            if remote != [item for _, item in files]:
                raise Stop("服务端清单与本地不一致，已停止发布")
            show_changes(review["changes"])
            reason = input("请填写更正或首次发布理由：").strip()
            if not reason or input(f"核对差异后输入 {version} 以发布：").strip() != version:
                raise Stop("已取消发布")
            result = (
                client.post(
                    slot + "/publish",
                    headers=headers,
                    json={
                        "confirmed": True,
                        "reason": reason,
                        "password": password("再次输入维护密码以发布："),
                    },
                )
                .raise_for_status()
                .json()
            )
            if result["id"] != uid or result["version"] != version or result["dataset"] != dataset:
                raise Stop("发布回执不一致，请按候选编号核对服务状态")
            slot = None
            print(f"已发布 {version}，版本编号 {uid}。请将编号交给课题负责人逐人授权。")
        finally:
            if slot:
                cleanup(client, "DELETE", slot, headers, "暂存清理未确认，请按候选编号核对发布结果。")
            cleanup(client, "POST", "/api/logout", headers, "退出未确认，请联系运维核验会话。")


def main(argv=None):
    parser = argparse.ArgumentParser(description="在隔离维护终端发布一版完整数据集")
    parser.add_argument("--server", required=True, help="HTTPS 服务根地址")
    parser.add_argument("--project", required=True, help="课题编号")
    parser.add_argument("--ca", type=Path, help="内网根证书 PEM 文件")
    parser.add_argument("files", nargs="+", type=Path, help="逐个列出本次完整文件")
    args = parser.parse_args(argv)
    try:
        url = origin(args.server)
        verify = ssl.create_default_context(cafile=str(args.ca)) if args.ca else True
        print("请确认维护终端已与助手隔离，服务地址为", url)
        with httpx.Client(
            base_url=url, trust_env=False, verify=verify, follow_redirects=False, timeout=120
        ) as client:
            publish(client, args.project, args.files)
    except Stop as exc:
        print(exc, file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("操作中断，请核对提交结果。", file=sys.stderr)
        return 1
    except httpx.HTTPStatusError as exc:
        print(
            f"服务返回 HTTP {exc.response.status_code}，请核对权限、清单、版本和可用空间。",
            file=sys.stderr,
        )
        return 1
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError):
        print("请求或文件处理未完成，请检查证书、连接和文件，并在重试前核对服务状态。", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
