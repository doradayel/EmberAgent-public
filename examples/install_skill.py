"""Explicit, project-scoped Skill install. Never executes downloaded scripts."""

import argparse
import getpass
import io
import json
import re
import ssl
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from uuid import uuid4

import httpx2 as httpx


def _local_directory(path: Path) -> Path:
    if path.is_symlink() or path.is_junction():
        raise ValueError("安装目录不能经过链接或联接点")
    path.mkdir(exist_ok=True)
    return path


def install_package(
    workspace: Path, origin: str, project: str, key: str, version: int, content: bytes
) -> Path:
    """Pin one approved version. Leave replaced contents intact, outside the loader's search path."""
    workspace = workspace.resolve(strict=True)
    if workspace in (Path.home().resolve(), workspace.parent) or not re.fullmatch(r"[0-9a-f]{32}", key):
        raise ValueError("请选择专用项目目录和有效的 Skill 编号")
    if not (workspace / ".git").exists() and any((p / ".git").exists() for p in workspace.parents):
        raise ValueError("当前目录嵌套在其他仓库中。请使用独立课题目录或该课题的仓库根目录")
    root = _local_directory(workspace / ".ember")
    binding = root / "project.json"
    identity = {"origin": origin, "project": project}
    if binding.is_symlink() or (binding.exists() and json.loads(binding.read_bytes()) != identity):
        raise ValueError("此目录已绑定其他项目或服务器")
    metadata = {"project": project, "id": key, "version": version}
    with TemporaryDirectory(dir=root) as temp:
        stage = Path(temp) / "package"
        stage.mkdir()
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if json.loads(archive.comment) != metadata or len(archive.infolist()) > 16:
                raise ValueError("下载包来源、版本或文件数不符")
            if (
                "SKILL.md" not in archive.namelist()
                or sum(f.file_size for f in archive.infolist()) > 256 * 1024
            ):
                raise ValueError("缺少 SKILL.md 或文件过大")
            names = set()
            for item in archive.infolist():
                name = item.filename
                if (
                    not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,75}\.(md|txt|py|csv|json|toml)", name)
                    or re.match(r"(?i)^(con|aux|prn|nul|com[0-9]|lpt[0-9])\.", name)
                    or name.lower() in names
                ):
                    raise ValueError("下载包文件名不安全")
                names.add(name.lower())
                with (stage / name).open("xb") as output:
                    output.write(archive.read(item))
        (stage / ".ember-version.json").write_text(json.dumps(metadata), encoding="utf-8")
        if not binding.exists():
            with binding.open("x", encoding="utf-8") as output:
                json.dump(identity, output)
        dsh = _local_directory(workspace / ".dsh")
        skills = _local_directory(dsh / "skills")
        target = skills / f"ember-{key}"
        if target.is_symlink() or target.is_junction():
            raise ValueError("目标目录不能为链接")
        prior = None
        if target.exists():
            lock = target / ".ember-version.json"
            if lock.is_symlink() or not lock.is_file() or json.loads(lock.read_bytes()).get("id") != key:
                raise ValueError("目标位置已有其他内容，已取消安装")
            prior = root / f"previous-{key}-{uuid4().hex}"
            target.rename(prior)
        try:
            stage.rename(target)
        except OSError:
            if prior:
                prior.rename(target)
            raise
    return target


def main():
    parser = argparse.ArgumentParser(
        description="将指定的获批 Skill 安装到课题工作目录，输入旧版号可回退。"
    )
    parser.add_argument("--origin", required=True)
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--project", required=True)
    parser.add_argument("--id", required=True)
    parser.add_argument("--version", required=True, type=int)
    parser.add_argument("--username", required=True)
    parser.add_argument("--ca", help="可选的内网 CA 证书文件")
    args = parser.parse_args()
    origin = args.origin.rstrip("/")
    url = urlsplit(origin)
    local = url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1")
    if (
        not (local or url.scheme == "https")
        or not url.hostname
        or url.username is not None
        or url.path
        or url.query
        or url.fragment
    ):
        parser.error("请使用团队 HTTPS 站点根地址，仅本地回环允许 HTTP")
    if (
        not re.fullmatch("[a-zA-Z0-9_-]+", args.project)
        or not re.fullmatch("[a-f0-9]{32}", args.id)
        or args.version < 1
    ):
        parser.error("项目、Skill 编号或版本号不正确")
    print(
        f"从 {origin} 的 {args.project} 安装 {args.id} v{args.version}，目标为 {args.workspace.resolve()}。"
    )
    if input("已检查脚本及其联网和文件行为，确认安装？输入 yes 继续 ").strip() != "yes":
        return
    with httpx.Client(
        base_url=origin, verify=ssl.create_default_context(cafile=args.ca), trust_env=False
    ) as client:
        login = client.post(
            "/api/login", json={"username": args.username, "password": getpass.getpass("个人密码 ")}
        )
        token = login.raise_for_status().json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        try:
            path = f"/api/projects/{args.project}/methods/{args.id}/{args.version}/download"
            data = client.get(path).raise_for_status().content
        finally:
            client.post("/api/logout").raise_for_status()
    target = install_package(args.workspace, origin, args.project, args.id, args.version, data)
    print(f"安装完成，未执行脚本。请在对应课题根目录打开 DSH，安装位置为 {target}")


if __name__ == "__main__":
    main()
