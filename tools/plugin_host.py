"""Local task supervisor shared by the student panel and DSH. Standard library only."""

import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from .plugin_engines import Engine, EngineStore
from .plugin_inputs import (
    LIMIT,
    Input,
    PluginError,
    Sources,
    digest,
    directory,
    inputs,
    regular,
    require,
    save_input,
)


@dataclass(frozen=True)
class Result:
    state: str
    message: str
    summary: dict
    outputs: dict[str, Path]


@dataclass(frozen=True)
class Run:
    engine: Path
    version: str
    source: Path
    output: Path
    hashes: dict[str, str]
    options: dict
    cancel: threading.Event


@dataclass(frozen=True)
class Plugin:
    id: str
    engines: tuple[Engine, ...]
    extensions: tuple[str, ...]
    available: bool
    validate: Callable[[dict, tuple[Input, ...]], None]
    run: Callable[[Run], Result]
    api_version: int = 1

    def engine(self, version):
        for engine in self.engines:
            if version == engine.version:
                return engine
        raise PluginError(422, "该引擎版本未获批准。")


@dataclass
class Task:
    owner: tuple
    plugin: Plugin
    engine: Engine
    files: tuple[Input, ...]
    options: dict
    folder: Path
    key: str = field(default_factory=lambda: uuid4().hex)
    created: float = field(default_factory=time.time)
    hashes: dict = field(default_factory=dict)
    cancel: threading.Event = field(default_factory=threading.Event)
    writing: bool = False
    worker: threading.Thread | None = None
    state: str = "running"
    message: str = "正在核对输入和引擎版本。"
    summary: dict | None = None
    outputs: dict = field(default_factory=dict)

    @property
    def sources(self):
        return list(dict.fromkeys(item.source for item in self.files if item.fid))

    def describe(self):
        return {
            "id": self.key,
            "plugin": self.plugin.id,
            "version": self.engine.version,
            "state": self.state,
            "message": self.message,
            "summary": self.summary,
            "outputs": list(self.outputs),
            "sources": self.sources,
            "localCount": sum(not item.fid for item in self.files),
            "directory": str(self.folder / "reports"),
            "created": int(self.created),
        }


def _session(token):
    return hashlib.sha256(token.encode()).digest()


def _owner(member, project, token):
    return member, project, _session(token)


def _scope(owner):
    return hashlib.sha256(json.dumps(owner[:2]).encode()).hexdigest()[:24]


def _save(path, body):
    temp = path.with_name(uuid4().hex + ".tmp")
    with temp.open("x", encoding="utf-8") as out:
        json.dump(body, out, ensure_ascii=False, allow_nan=False)
    os.replace(temp, path)


def _clean(folder):
    if folder.is_dir() and folder.resolve() == folder:
        shutil.rmtree(folder)


class PluginHost:
    def __init__(self, root: Path, plugins=None, *, engine_root: Path | None = None):
        if plugins is None:
            from .plugin_catalog import PLUGINS

            plugins = PLUGINS
        self.root = Path(root).absolute()
        self.engine_root = self.root / "plugins" if engine_root is None else Path(engine_root).absolute()
        self.registry = {}
        for plugin in plugins:
            if (
                plugin.api_version != 1
                or not re.fullmatch("[a-z][a-z0-9-]{0,63}", plugin.id)
                or plugin.id in self.registry
                or not plugin.engines
                or len({e.version.casefold() for e in plugin.engines}) != len(plugin.engines)
            ):
                raise ValueError("插件清单无效或重复")
            self.registry[plugin.id] = plugin
        self.lock = threading.RLock()
        self.pending = {}
        self.jobs = {}
        # Block late completions of requests that passed /api/me before logout.
        # Bound this race guard even when the upstream cannot verify a logout.
        self.ended = deque(maxlen=256)
        self.closed = False

    def _active(self, owner):
        require(not self.closed)
        require(owner[2] not in self.ended, "本机会话已退出，请重新登录。", 401)

    def logout(self, token):
        session = _session(token)
        with self.lock:
            if session not in self.ended:
                self.ended.append(session)
            for task in self.jobs.values():
                if task.owner[2] == session and task.state == "running":
                    task.cancel.set()
                    task.message = "正在停止任务。"
            for task in list(self.pending.values()):
                if task.owner[2] == session:
                    try:
                        self._discard(task)
                    except OSError:
                        # A locked local file must not prevent upstream logout.
                        continue

    def _plugin(self, key):
        require(isinstance(key, str) and key in self.registry, "本机插件不可用。", 404)
        return self.registry[key]

    def _store(self, plugin):
        return EngineStore(self.engine_root / plugin.id)

    def _work(self, owner):
        require(self.root.parent.resolve() == self.root.parent, "本机工作目录异常。")
        return directory(self.root.parent, self.root.name, "plugin-work", _scope(owner))

    def _config(self, owner, plugin):
        return self._work(owner) / (plugin.id + ".json")

    def _settings(self, owner, plugin):
        path = self._config(owner, plugin)
        if path.exists():
            regular(path)
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and any(
                    e.version == data.get("version") for e in plugin.engines
                ):
                    return data.get("enabled") is True, plugin.engine(data["version"])
            except (ValueError, RecursionError):
                # A broken preference must not enable an engine or block other tools.
                return False, plugin.engines[0]
        return False, plugin.engines[0]

    def _enabled(self, owner, plugin):
        enabled, engine = self._settings(owner, plugin)
        require(enabled and plugin.available, "此项目未启用插件或系统不兼容。")
        require(self._store(plugin).installed(engine), "请先安装已批准的工具包。")
        return engine

    def _enable(self, owner, plugin, enabled, engine):
        require(type(enabled) is bool)
        with self.lock:
            self._active(owner)
            _save(self._config(owner, plugin), {"enabled": enabled, "version": engine.version})
            for task in self.jobs.values():
                if (
                    task.owner[:2] == owner[:2]
                    and task.plugin == plugin
                    and task.state == "running"
                    and (not enabled or task.engine != engine)
                ):
                    task.cancel.set()
            for task in list(self.pending.values()):
                if task.owner[:2] == owner[:2] and task.plugin == plugin:
                    self._discard(task)
        return {"ok": True}

    def install(self, member, project, token, plugin, stream, length):
        owner = _owner(member, project, token)
        with self.lock:
            self._active(owner)
        spec = self._plugin(plugin)
        require(spec.available and 0 < length <= LIMIT)
        with tempfile.TemporaryDirectory(dir=self._work(owner)) as tmp:
            sha = save_input(Path(tmp), Input("package.zip", length), stream)
            engine = next((e for e in spec.engines if e.sha256 == sha), None)
            require(engine, "压缩包与已批准版本不符，请选择原始 ZIP。")
            try:
                self._store(spec).install(engine, Path(tmp) / "package.zip")
            except (ValueError, OSError) as exc:
                raise PluginError(422, "安装校验失败，请检查本机目录和引擎完整性。") from exc
        return self._enable(owner, spec, True, engine)

    def _discard(self, task):
        self.pending.pop(task.key, None)
        task.cancel.set()
        if not task.writing:
            _clean(task.folder)

    def _task(self, records, key, owner):
        task = records.get(key) if isinstance(key, str) else None
        require(task and task.owner == owner, "该任务不可用或已过期。", 404)
        return task

    def _prepare(self, owner, body, access):
        plugin = self._plugin(body["plugin"])
        engine = self._enabled(owner, plugin)
        files = inputs(body["files"], body["remote"], access, plugin.extensions)
        require(isinstance(body["options"], dict))
        plugin.validate(body["options"], files)
        with self.lock:
            self._active(owner)
            require(len(self.pending) < 4, "待处理任务过多，请稍后再试。")
            folder = Path(tempfile.mkdtemp(dir=self._work(owner), prefix="run-"))
            directory(folder, "inputs")
            task = Task(owner, plugin, engine, files, body["options"], folder)
            self.pending[task.key] = task
            return {"selection": task.key, "directory": str(folder / "reports")}

    def upload(self, member, project, token, selection, index, stream, length):
        with self.lock:
            task = self._task(self.pending, selection, _owner(member, project, token))
            require(0 <= index < len(task.files))
            item = task.files[index]
            require(
                not task.writing
                and not item.fid
                and item.size == length
                and item.name not in task.hashes
            )
            task.writing = True
        # Never hold the supervisor lock while waiting for a browser's file stream.
        ok = False
        try:
            sha = save_input(task.folder / "inputs", item, stream, task.cancel)
            with self.lock:
                require(not task.cancel.is_set(), "本次选取已取消。")
                task.hashes[item.name] = sha
                ok = True
                return {"ok": True}
        finally:
            with self.lock:
                task.writing = False
                if not ok or task.cancel.is_set():
                    self._discard(task)

    def _start(self, task, access):
        require(not task.writing, "本机文件仍在写入。")
        require(
            not any(j.state == "running" for j in self.jobs.values()), "本机已有任务运行，请稍后再试。"
        )
        require(self._enabled(task.owner, task.plugin) == task.engine, "版本已变化，请重新选择。")
        require(all(i.fid or i.name in task.hashes for i in task.files), "文件尚未全部传完。")
        self.pending.pop(task.key)
        self.jobs[task.key] = task
        while len(self.jobs) > 32:
            self.jobs.pop(next(iter(self.jobs)))
        task.worker = threading.Thread(target=self._run, args=(task, access), daemon=True)
        task.worker.start()
        return task.describe()

    def _execute(self, task, access):
        src = task.folder / "inputs"
        require(task.folder.resolve() == task.folder and src.resolve() == src)
        if task.cancel.is_set():
            raise InterruptedError
        access.check(task.files)
        for item in task.files:
            if task.cancel.is_set():
                raise InterruptedError
            if item.fid:
                task.hashes[item.name] = access.copy(item, src, task.cancel)
        if task.cancel.is_set():
            raise InterruptedError
        access.check(task.files)
        try:
            path = self._store(task.plugin).verify(task.engine)
        except (ValueError, OSError) as exc:
            raise PluginError(422, "引擎完整性校验失败，请核对已安装的版本。") from exc
        if task.cancel.is_set():
            raise InterruptedError

        # A recursive scanner must only see the files the member confirmed.
        def verify_inputs():
            found = {}
            for base, dirs, names in os.walk(src, onerror=_raise):
                parent = Path(base)
                for d in dirs:
                    child = parent / d
                    require(child.resolve() == child and not child.is_symlink())
                for name in names:
                    file = parent / name
                    found[file.relative_to(src).as_posix()] = digest(file)
            require(found == task.hashes, "本机输入已变化，请重新选择。")

        verify_inputs()
        if task.cancel.is_set():
            raise InterruptedError
        out = directory(task.folder, "reports")
        task.message = "本机正在运行，可离开此页后再查看。"
        result = task.plugin.run(
            Run(path, task.engine.version, src, out, dict(task.hashes), task.options, task.cancel)
        )
        if task.cancel.is_set():
            raise InterruptedError
        verify_inputs()
        access.check(task.files)
        require(result.state in ("done", "partial", "failed"))
        outputs = {}
        for key, file in result.outputs.items():
            require(file.parent == out and re.fullmatch("[a-z0-9-]{1,32}", key))
            outputs[key] = (file, digest(file))
        return result, outputs

    def _run(self, task, access):
        outputs = {}
        try:
            result, outputs = self._execute(task, access)
        except PluginError as exc:
            result = Result("failed", str(exc), {}, {})
        except TimeoutError:
            result = Result("failed", "执行超时，请分批重试。", {}, {})
        except Exception:  # noqa: BLE001 - terminal state required even for an unexpected adapter failure
            # Engine exceptions and system errors can contain private paths or data.
            result = Result("failed", "运行中断，请检查输入、磁盘空间或服务连接。", {}, {})
        with self.lock:
            if task.cancel.is_set():
                result, outputs = Result("cancelled", "任务已取消。", {}, {}), {}
            try:
                _clean(task.folder / "inputs")
                if not outputs:
                    _clean(task.folder / "reports")
                _save(
                    task.folder / "run.json",
                    {
                        "id": task.key,
                        "plugin": task.plugin.id,
                        "version": task.engine.version,
                        "created": int(task.created),
                        "state": result.state,
                        "inputs": task.hashes,
                        "sources": task.sources,
                        "options": task.options,
                        "outputs": {name: sha for name, (_, sha) in outputs.items()},
                    },
                )
            except (OSError, ValueError):
                result, outputs = Result("failed", "请检查本机记录和临时输入清理情况。", {}, {}), {}
            task.state, task.message = result.state, result.message
            task.summary, task.outputs = result.summary or None, outputs

    def _list(self, owner, access):
        plugins = []
        for plugin in self.registry.values():
            enabled, engine = self._settings(owner, plugin)
            installed = self._store(plugin).installed
            plugins.append(
                {
                    "id": plugin.id,
                    "available": plugin.available,
                    "enabled": enabled,
                    "version": engine.version,
                    "installed": installed(engine),
                    "versions": [
                        {"version": e.version, "installed": installed(e)} for e in plugin.engines
                    ],
                }
            )
        with self.lock:
            tasks = [j for j in reversed(self.jobs.values()) if j.owner == owner]
        catalog = access.catalog() if any(j.sources for j in tasks) else {}
        with self.lock:
            self._active(owner)
            return {
                "plugins": plugins,
                "jobs": [
                    j.describe() for j in tasks if all(catalog.get(i.fid) == i for i in j.files if i.fid)
                ],
            }

    def request(self, member, project, token, body, upstream):
        owner = _owner(member, project, token)
        access = Sources(upstream, project, token)
        params = {
            "list": set(),
            "enable": {"plugin", "enabled", "version"},
            "prepare": {"plugin", "files", "remote", "options"},
            "start": {"selection"},
            "discard": {"selection"},
            "status": {"job"},
            "cancel": {"job"},
            "openResult": {"job", "output"},
        }
        require(isinstance(body, dict))
        action = body.get("action")
        require(
            isinstance(action, str) and action in params and body.keys() == params[action] | {"action"}
        )
        with self.lock:
            self._active(owner)
            for task in list(self.pending.values()):
                if time.time() - task.created > 900:
                    self._discard(task)
        if action == "list":
            return self._list(owner, access)
        if action == "enable":
            plugin = self._plugin(body["plugin"])
            return self._enable(owner, plugin, body["enabled"], plugin.engine(body["version"]))
        if action == "prepare":
            return self._prepare(owner, body, access)
        with self.lock:
            if "selection" in body:
                task = self._task(self.pending, body["selection"], owner)
                if action == "start":
                    return self._start(task, access)
                self._discard(task)
                return {"ok": True}
            task = self._task(self.jobs, body["job"], owner)
            if action == "cancel" and task.state == "running":
                task.cancel.set()
                task.message = "正在停止任务。"
        access.check(task.files)
        with self.lock:
            self._active(owner)
            if action != "openResult":
                return task.describe()
            key = body["output"]
            require(isinstance(key, str) and key in task.outputs, "没有可读取的结果文件。", 404)
            path, sha = task.outputs[key]
        require(regular(path).st_size <= LIMIT, "报告较大，请在本机结果目录查看。")
        data = path.read_bytes()
        require(hashlib.sha256(data).hexdigest() == sha, "本机报告已变动，请核实原件。")
        access.check(task.files)
        with self.lock:
            self._active(owner)
        return data, path.name

    def close(self):
        with self.lock:
            self.closed = True
            for task in list(self.pending.values()):
                self._discard(task)
            workers = [j.worker for j in self.jobs.values() if j.state == "running"]
            for job in self.jobs.values():
                job.cancel.set()
        for worker in workers:
            worker.join(timeout=15)


def _raise(error):
    raise error
