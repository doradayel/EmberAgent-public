"""Host-owned, read-only inputs for trusted local tool adapters."""

import hashlib
import json
import re
import stat
import unicodedata
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

LIMIT = 512 * 1024 * 1024


class PluginError(Exception):
    """Only fixed messages from this exception may reach the panel."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def require(value, message="本机工具参数不正确。", status=422):
    if not value:
        raise PluginError(status, message)


def directory(parent: Path, *parts: str) -> Path:
    current = parent
    for part in parts:
        current /= part
        current.mkdir(exist_ok=True, mode=0o700)
        require(current.resolve() == current and current.is_dir(), "本机工作目录异常。")
    return current


def regular(path: Path):
    info = path.lstat()
    require(
        path.resolve() == path
        and stat.S_ISREG(info.st_mode)
        and info.st_nlink == 1
        and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
        "本机文件类型或位置异常。",
    )
    return info


def digest(path: Path) -> str:
    regular(path)
    with path.open("rb") as fp:
        return hashlib.file_digest(fp, "sha256").hexdigest()


@dataclass(frozen=True)
class Input:
    name: str
    size: int
    fid: str = ""
    source: str = ""
    version: str = ""
    sha256: str = ""


class Sources:
    """Resolve only server-issued IDs on the already pinned upstream. No proxy for user URLs."""

    def __init__(self, upstream, project, token):
        self.upstream = upstream
        self.prefix = f"/api/projects/{project}"
        self.headers = {"Authorization": "Bearer " + token}

    def catalog(self):
        with closing(self.upstream.connect()) as conn:
            conn.timeout = 12
            conn.request("GET", self.prefix + "/datasets", headers=self.headers)
            res = conn.getresponse()
            require(res.status == 200, "无法核实数据授权。", 403)
            data = res.read(8 * 1024 * 1024 + 1)
            require(len(data) <= 8 * 1024 * 1024, "数据目录太大，无法核实。")
            rows = json.loads(data)
        return {
            f["id"]: Input(f["name"], f["size"], f["id"], row["id"], row["version"], f["sha256"])
            for row in rows
            for f in row["files"]
        }

    def check(self, items):
        if any(item.fid for item in items):
            catalog = self.catalog()
            require(all(catalog.get(x.fid) == x for x in items if x.fid), "来源版本已不可用。", 403)

    def copy(self, item, folder, cancel):
        with closing(self.upstream.connect()) as conn:
            conn.timeout = 12
            conn.request("GET", self.prefix + "/files/" + item.fid, headers=self.headers)
            res = conn.getresponse()
            require(res.status == 200 and res.length == item.size, "来源文件不可用。", 403)
            actual = save_input(folder, item, res, cancel)
            require(actual == item.sha256, "来源文件校验不一致。")
            return actual


def inputs(files, remote, sources, extensions):
    require(isinstance(files, list) and isinstance(remote, list))
    require(1 <= len(files) + len(remote) <= 64, "每批请选择 1 至 64 份材料。")
    items = []
    for f in files:
        require(isinstance(f, dict) and f.keys() == {"name", "size"})
        items.append(Input(**f))
    if remote:
        require(all(isinstance(i, str) and re.fullmatch("[0-9a-f]{32}", i) for i in remote))
        catalog = sources.catalog()
        for fid in remote:
            require(fid in catalog, "无权使用所选来源文件。", 403)
            item = catalog[fid]
            require("/" not in item.name and re.fullmatch("[0-9a-f]{32}", item.source))
            require(re.fullmatch("[0-9a-f]{64}", item.sha256))
            items.append(item)
    names = set()
    for item in items:
        require(type(item.size) is int and 0 < item.size <= LIMIT, "请选择非空文件，每批最多 512 MiB。")
        name = item.name
        require(isinstance(name, str) and 0 < len(name) <= 180)
        require(Path(name).suffix.lower() in extensions, "所选文件类型不支持。")
        parts = name.split("/")
        for part in parts:
            require(
                part
                and not part.startswith((".", "~$"))
                and part == part.strip()
                and not part.endswith(".")
                and not re.search(r'[\\:*?"<>|\x00-\x1f\ud800-\udfff]', part)
                and not re.match(r"(?i)^(?:con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]) *(?:\.|$)", part),
                "请核对文件名，不能包含隐藏路径、设备名或特殊字符。",
            )
        key = unicodedata.normalize("NFC", name).casefold()
        require(key not in names, "存在同名文件，请分批检查或更换名称。")
        names.add(key)
    require(sum(item.size for item in items) <= LIMIT, "单批文件合计不得超过 512 MiB。", 413)
    return tuple(items)


def save_input(folder, item, stream, cancel=None):
    require(folder.resolve() == folder, "本机输入目录异常。")
    parent = directory(folder, *item.name.split("/")[:-1])
    target = parent / Path(item.name).name
    require(parent.resolve() == parent and parent.is_relative_to(folder))
    with target.open("xb") as out:
        remaining = item.size
        sha = hashlib.sha256()
        while remaining:
            if cancel is not None and cancel.is_set():
                raise InterruptedError
            chunk = stream.read(min(remaining, 256 * 1024))
            require(chunk, "本机文件传输中断。")
            sha.update(chunk)
            out.write(chunk)
            remaining -= len(chunk)
        return sha.hexdigest()
