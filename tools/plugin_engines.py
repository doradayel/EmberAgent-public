"""Pinned local tool distributions and isolated, cancellable child processes."""

import hashlib
import math
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from zipfile import BadZipFile, ZipFile


def _valid_part(name: str) -> bool:
    device = name.split(".", 1)[0].rstrip(" ").upper()
    return not (
        not name
        or name.endswith((" ", "."))
        or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
        or re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]", device)
    )


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _directory(path: Path) -> None:
    info = path.lstat()
    if _is_link(info) or not stat.S_ISDIR(info.st_mode):
        raise ValueError("引擎目录不可用或包含链接")


def tree_digest(path: Path) -> str:
    """Digest exact relative names, file contents and empty directories, independent of the install path.

    The top-level .tmp is runtime scratch. Never follow links there, either.
    """
    _directory(path)
    digest = hashlib.sha256()

    def walk(directory: Path, prefix: str, scratch: bool):
        with os.scandir(directory) as scan:
            entries = sorted(scan, key=lambda item: item.name)
        for entry in entries:
            # DirEntry.stat reports st_nlink=0 on Windows.
            info = os.lstat(entry.path)
            name = prefix + entry.name
            if _is_link(info):
                raise ValueError("引擎中不能包含链接")
            if stat.S_ISDIR(info.st_mode):
                temporary = scratch or name == ".tmp"
                if not temporary:
                    digest.update(b"D" + name.encode() + b"\0")
                walk(Path(entry.path), name + "/", temporary)
            elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                if not scratch:
                    digest.update(b"F" + name.encode() + b"\0")
                    with open(entry.path, "rb") as stream:
                        digest.update(hashlib.file_digest(stream, "sha256").digest())
            else:
                raise ValueError("引擎中包含非普通文件或硬链接")

    walk(path, "", False)
    return digest.hexdigest()


@dataclass(frozen=True)
class Engine:
    version: str
    sha256: str
    folder: str
    tree_sha256: str

    def __post_init__(self):
        if not re.fullmatch(r"[0-9a-f]{64}", self.sha256) or not re.fullmatch(
            r"[0-9a-f]{64}", self.tree_sha256
        ):
            raise ValueError("引擎校验值格式错误")
        for name in (self.version, self.folder):
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}", name) or not _valid_part(name):
                raise ValueError("引擎目录名无效")


def _unpack(archive: ZipFile, folder: str, stage: Path) -> None:
    seen = set()
    for item in archive.infolist():
        parts = item.orig_filename.removesuffix("/").split("/")
        key = tuple(part.casefold() for part in parts)
        kind = stat.S_IFMT(item.external_attr >> 16)
        if (
            parts[0] != folder
            or not all(map(_valid_part, parts))
            or key in seen
            or kind not in (0, stat.S_IFDIR if item.is_dir() else stat.S_IFREG)
            or item.external_attr & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or (len(parts) > 1 and key[1] == ".tmp")
        ):
            raise ValueError("引擎包目录或文件类型异常")
        seen.add(key)
        target = stage.joinpath(*parts)
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(item) as source, target.open("xb") as output:
                shutil.copyfileobj(source, output)


class EngineStore:
    """One trusted plugin's side-by-side installations. Pins come from shipped code only."""

    def __init__(self, root: Path):
        self.root = root.absolute()

    def _check_root(self, create=False):
        for directory in [*reversed(self.root.parents), self.root]:
            if create and not directory.exists():
                directory.mkdir(exist_ok=True)
            _directory(directory)

    def installed(self, engine: Engine) -> bool:
        """Cheap presence check for the catalog. Always call verify before execution."""
        try:
            self._check_root()
            _directory(self.root / engine.version)
            return True
        except (OSError, ValueError):
            return False

    def verify(self, engine: Engine) -> Path:
        self._check_root()
        path = self.root / engine.version
        if tree_digest(path) != engine.tree_sha256:
            raise ValueError("引擎文件或目录已变化，拒绝运行")
        return path

    def install(self, engine: Engine, archive: Path) -> Path:
        info = archive.lstat()
        if _is_link(info) or not stat.S_ISREG(info.st_mode):
            raise ValueError("请选择常规 ZIP 文件")
        with archive.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != engine.sha256:
                raise ValueError("引擎 ZIP 校验失败")
            self._check_root(create=True)
            target = self.root / engine.version
            if target.exists():
                return self.verify(engine)
            with tempfile.TemporaryDirectory(dir=self.root) as base:
                stage = Path(base) / engine.folder
                try:
                    with ZipFile(stream) as package:
                        _unpack(package, engine.folder, Path(base))
                except (BadZipFile, RuntimeError) as exc:
                    raise ValueError("无法解压引擎 ZIP") from exc
                if tree_digest(stage) != engine.tree_sha256:
                    raise ValueError("引擎解压后校验失败")
                stage.rename(target)
        return target


def _wait(cancel, deadline, poll):
    while True:
        if cancel.is_set():
            raise InterruptedError("已取消")
        rc = poll()
        if rc is not None:
            return rc
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("本机任务超时")
        cancel.wait(min(remaining, 0.1))


def _windows_process(argv, cwd, env, cancel, deadline):
    # Start suspended so even the first child spawned by the tool belongs to the job.
    # Python's Popen closes the primary thread handle, so use the same CPython API
    # directly and retain the handle until ResumeThread.
    import _winapi as win
    import ctypes as c
    import msvcrt
    from ctypes.wintypes import BOOL, DWORD, HANDLE

    class Limits(c.Structure):
        # JOBOBJECT_EXTENDED_LIMIT_INFORMATION, native Windows pointer widths.
        _fields_ = [
            ("cpu_times", c.c_int64 * 2),
            ("flags", DWORD),
            ("working_set", c.c_size_t * 2),
            ("active_processes", DWORD),
            ("affinity", c.c_size_t),
            ("priority", DWORD),
            ("scheduling", DWORD),
            ("io_counters", c.c_uint64 * 6),
            ("memory", c.c_size_t * 4),
        ]

    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = (c.c_void_p, c.c_wchar_p)
    kernel.CreateJobObjectW.restype = HANDLE
    kernel.SetInformationJobObject.argtypes = (HANDLE, DWORD, c.c_void_p, DWORD)
    kernel.SetInformationJobObject.restype = BOOL
    kernel.AssignProcessToJobObject.argtypes = (HANDLE, HANDLE)
    kernel.AssignProcessToJobObject.restype = BOOL
    kernel.TerminateJobObject.argtypes = (HANDLE, DWORD)
    kernel.TerminateJobObject.restype = BOOL
    kernel.ResumeThread.argtypes = (HANDLE,)
    kernel.ResumeThread.restype = DWORD

    with ExitStack() as handles:
        job = kernel.CreateJobObjectW(None, None)
        if not job:
            raise c.WinError(c.get_last_error())
        handles.callback(win.CloseHandle, job)
        limits = Limits(flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(job, 9, c.byref(limits), c.sizeof(limits)):
            raise c.WinError(c.get_last_error())

        with open(os.devnull, "r+b", buffering=0) as sink:
            null = msvcrt.get_osfhandle(sink.fileno())
            os.set_handle_inheritable(null, True)
            startup = subprocess.STARTUPINFO(
                dwFlags=subprocess.STARTF_USESTDHANDLES,
                hStdInput=null,
                hStdOutput=null,
                hStdError=null,
                lpAttributeList={"handle_list": [null]},
            )
            process, thread, _, _ = win.CreateProcess(
                argv[0],
                subprocess.list2cmdline(argv),
                None,
                None,
                True,
                subprocess.CREATE_NO_WINDOW | 0x4,
                env,
                str(cwd),
                startup,
            )
        handles.callback(win.CloseHandle, process)
        handles.callback(win.CloseHandle, thread)
        if not kernel.AssignProcessToJobObject(job, process):
            error = c.get_last_error()
            win.TerminateProcess(process, 1)
            raise c.WinError(error)
        if kernel.ResumeThread(thread) == 0xFFFFFFFF:
            raise c.WinError(c.get_last_error())

        def poll():
            if win.WaitForSingleObject(process, 0) == win.WAIT_OBJECT_0:
                return win.GetExitCodeProcess(process)

        try:
            return _wait(cancel, deadline, poll)
        except (InterruptedError, TimeoutError):
            # Do not race the host's removal of temporary inputs with a pending kill.
            if kernel.TerminateJobObject(job, 1):
                win.WaitForSingleObject(process, 5000)
            raise


def run_process(argv: list[str], cwd: Path, cancel: threading.Event, timeout: float) -> int:
    """Run only an adapter-built argument vector. Never receive commands from the browser."""
    argv = [os.fspath(arg) for arg in argv]
    if not argv or not Path(argv[0]).is_absolute() or not cwd.is_absolute():
        raise ValueError("需要明确的程序和工作目录")
    if cancel.is_set():
        raise InterruptedError("已取消")
    if timeout <= 0 or not math.isfinite(timeout):
        raise ValueError("任务时限无效")
    _directory(cwd)
    deadline = time.monotonic() + timeout
    keys = ("SystemRoot", "WINDIR", "SystemDrive", "PROCESSOR_ARCHITECTURE")
    env = {key: os.environ[key] for key in keys if key in os.environ}
    env.update(TEMP=str(cwd), TMP=str(cwd), TMPDIR=str(cwd))
    if os.name == "nt":
        return _windows_process(argv, cwd, env, cancel, deadline)

    import signal

    with subprocess.Popen(
        argv,
        cwd=cwd,
        env=env,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as process:
        try:
            return _wait(cancel, deadline, process.poll)
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
