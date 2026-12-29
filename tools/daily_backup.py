"""One scheduled backup to an explicitly verified remote Linux mount."""

import argparse
import json
import os
import shutil
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from ember.recovery import _sha, backup


def verify_mount(mount: Path, expected: str):
    if mount.resolve(strict=True) != mount or not expected:
        raise ValueError("请提供挂载点绝对路径和核准的共享源")
    result = subprocess.run(
        ["findmnt", "--json", "--mountpoint", str(mount), "--output", "FSTYPE,SOURCE"],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    rows = json.loads(result.stdout)["filesystems"]
    if (
        len(rows) != 1
        or rows[0]["fstype"] not in {"nfs", "nfs4", "cifs", "fuse.sshfs"}
        or rows[0]["source"] != expected
    ):
        raise ValueError("异机挂载来源不符")
    if mount.stat().st_mode & 0o077 or mount.stat().st_uid != os.geteuid():
        raise ValueError("需要备份执行账号独占目录")


def deliver(root, stage, mount, expected):
    verify_mount(mount, expected)
    if stage.resolve().is_relative_to(root.resolve()) or stage.resolve().is_relative_to(mount):
        raise ValueError("暂存目录须独立于在线实例和备份目标")
    with tempfile.TemporaryDirectory(dir=stage, prefix="daily-") as tmp:
        source = Path(tmp) / "point"
        manifest = backup(root, source)
        verify_mount(mount, expected)
        target = mount / datetime.now(UTC).strftime("ember-%Y%m%dT%H%M%S-%fZ")
        target.mkdir(mode=0o700)
        marker = target / ".incomplete"
        marker.touch(exist_ok=False)
        for file in source.rglob("*"):
            if not file.is_file():
                continue
            dst = target / file.relative_to(source)
            dst.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with file.open("rb") as src, dst.open("xb") as output:
                shutil.copyfileobj(src, output)
                output.flush()
                os.fsync(output.fileno())
            if _sha(file) != _sha(dst):
                raise ValueError("异机回读校验失败")
        verify_mount(mount, expected)
        marker.unlink()
        return {"point": target.name, "files": manifest["files"], "counts": manifest["counts"]}


def main():
    parser = argparse.ArgumentParser()
    for option in ("root", "stage", "mount"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--expected", required=True)
    options = parser.parse_args()
    os.umask(0o077)
    try:
        print(json.dumps(deliver(**vars(options))))
    except Exception as exc:  # noqa: BLE001 - never print storage paths or connection details
        raise SystemExit(
            "异机备份失败，请运维核验挂载、容量和最近恢复点。" + type(exc).__name__
        ) from None


if __name__ == "__main__":
    main()
