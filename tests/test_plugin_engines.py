import hashlib
import json
import os
import stat
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from zipfile import ZipFile, ZipInfo

import psutil
import pytest

from tools.plugin_engines import Engine, EngineStore, run_process, tree_digest


def package(tmp_path, version="1.0"):
    source = tmp_path / "source" / version
    (source / "app").mkdir(parents=True)
    (source / "app/entry.py").write_text(version)
    archive = tmp_path / (version + ".zip")
    with ZipFile(archive, "w") as z:
        z.writestr("Tool/app/entry.py", version)
    return Engine(
        version, hashlib.sha256(archive.read_bytes()).hexdigest(), "Tool", tree_digest(source)
    ), archive


def test_isolated_versions_and_pinned_trees(tmp_path):
    store = EngineStore(tmp_path / "本地 工具" / "plugin")
    v1, zip1 = package(tmp_path)
    v2, zip2 = package(tmp_path, "2.0")
    assert not store.installed(v1)
    path = store.install(v1, zip1)
    assert store.installed(v1)
    assert store.install(v1, zip1) == store.verify(v1) == path
    assert store.install(v2, zip2) == store.verify(v2) != path
    (path / ".tmp").mkdir()
    (path / ".tmp/scratch").write_text("runtime scratch")
    assert store.verify(v1) == path
    (path / "app/other.py").write_text("")
    with pytest.raises(ValueError):
        store.verify(v1)
    (path / "app/other.py").unlink()
    (path / "app/entry.py").write_text("tampered")
    with pytest.raises(ValueError):
        store.verify(v1)
    assert store.verify(v2).joinpath("app/entry.py").read_text() == v2.version


def test_install_checks_archive_and_tree_before_publication(tmp_path):
    store = EngineStore(tmp_path / "tools")
    spec, archive = package(tmp_path)
    with pytest.raises(ValueError, match="ZIP 校验"):
        store.install(replace(spec, sha256="0" * 64), archive)
    with pytest.raises(ValueError, match="解压后校验"):
        store.install(replace(spec, tree_sha256="0" * 64), archive)
    assert not store.installed(spec)
    assert list(store.root.iterdir()) == []
    with pytest.raises(ValueError):
        replace(spec, version="../outside")


@pytest.mark.parametrize(
    "name",
    [
        "Other/runner",
        "Tool/../outside",
        "Tool/./runner",
        "Tool//file",
        "Tool/NUL.txt",
        "Tool/trailing.",
        "Tool/.tmp/data",
        "Tool/c:hello",
        "Tool/App/Entry.py",
        "Tool/link",
    ],
)
def test_archive_layout(tmp_path, name):
    store = EngineStore(tmp_path / "tools")
    spec, archive = package(tmp_path)
    item = ZipInfo(name)
    if name.endswith("link"):
        item.external_attr = (stat.S_IFLNK | 0o777) << 16
    with ZipFile(archive, "a") as z:
        z.writestr(item, "unexpected")
    approved = replace(spec, sha256=hashlib.sha256(archive.read_bytes()).hexdigest())
    with pytest.raises(ValueError, match="目录或文件类型"):
        store.install(approved, archive)
    assert list(store.root.iterdir()) == []


def test_hardlink_inside_scratch_is_rejected(tmp_path):
    store = EngineStore(tmp_path / "tools")
    spec, archive = package(tmp_path)
    path = store.install(spec, archive)
    (path / ".tmp").mkdir()
    os.link(archive, path / ".tmp/linked")
    with pytest.raises(ValueError, match="硬链接"):
        store.verify(spec)


def test_install_does_not_follow_parent_link(tmp_path):
    spec, archive = package(tmp_path)
    target = tmp_path / "elsewhere"
    target.mkdir()
    link = tmp_path / "parent"
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)
    store = EngineStore(link / "plugin")
    with pytest.raises(ValueError, match="链接"):
        store.install(spec, archive)
    assert not list(target.iterdir())


def test_subprocess_environment_and_literal_arguments(tmp_path, monkeypatch):
    monkeypatch.setenv("EMBER_WEB_MODEL_CONFIG", "private")
    marker = "中文 空格 & echo ok"
    script = """
import os, sys, json
assert not sys.stdin.read()
with open('out.json','w',encoding='utf-8') as f:
    json.dump([os.getcwd(),os.environ['TEMP'],os.environ.get('EMBER_WEB_MODEL_CONFIG'),sys.argv[1]],f)
sys.exit(2)
"""
    cmd = [sys.executable, "-I", "-B", "-S", "-c", script, marker]
    assert run_process(cmd, tmp_path, threading.Event(), 10) == 2
    assert json.loads((tmp_path / "out.json").read_text()) == [
        str(tmp_path),
        str(tmp_path),
        None,
        marker,
    ]
    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(InterruptedError):
        run_process(cmd, tmp_path, cancelled, 10)
    with pytest.raises(ValueError):
        run_process(["relative.exe"], tmp_path, threading.Event(), 10)


def test_timeout_stops_process(tmp_path):
    cmd = [sys.executable, "-I", "-B", "-S", "-c", "import time; time.sleep(30)"]
    with pytest.raises(TimeoutError):
        run_process(cmd, tmp_path, threading.Event(), 0.2)


def test_cancel_stops_descendant(tmp_path):
    started = tmp_path / "pid"
    script = """
import subprocess, sys
child = subprocess.Popen([sys.executable, '-I', '-B', '-S', '-c', 'import time; time.sleep(30)'])
with open('pid','w') as f:
    f.write(str(child.pid))
child.wait()
"""
    cmd = [sys.executable, "-I", "-B", "-S", "-c", script]
    stop = threading.Event()
    with ThreadPoolExecutor(max_workers=1) as workers:
        task = workers.submit(run_process, cmd, tmp_path, stop, 15)
        try:
            until = time.monotonic() + 8
            while not (started.exists() and started.stat().st_size) and time.monotonic() < until:
                if task.done():
                    pytest.fail(f"unexpected result {task.result()}")
                time.sleep(0.03)
            process = psutil.Process(int(started.read_text()))
        finally:
            stop.set()
        with pytest.raises(InterruptedError):
            task.result(timeout=5)
        try:
            process.wait(timeout=5)
        except psutil.TimeoutExpired:
            assert process.status() == psutil.STATUS_ZOMBIE
