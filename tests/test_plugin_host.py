"""Run a second, tiny trusted adapter to test the host independently of PaperDataCheck."""

import hashlib
import io
import json
import threading
from dataclasses import replace
from pathlib import Path
from zipfile import ZipFile

import pytest

from tools.plugin_engines import Engine, tree_digest
from tools.plugin_host import Plugin, PluginError, PluginHost, Result
from tools.plugin_inputs import require

OWNER = ("alice", "lab", "token")
AUTH = [
    ("bob", "lab", "token"),
    ("alice", "alt", "token"),
    ("alice", "lab", "other"),
]
DATA = b"hello"
FID = "d" * 32
SOURCE = "a" * 32


def sha(data):
    return hashlib.sha256(data).hexdigest()


def adapter(run):
    assert (run.engine / "tool").read_bytes() == DATA
    out = run.output / "result.txt"
    out.write_text("test")
    return Result("done", "ok", {"n": len(run.hashes)}, {"txt": out})


def call(host, action, owner=OWNER, upstream=None, **options):
    return host.request(*owner, {"action": action, **options}, upstream)


def create(host, name="样本/sample.csv", upstream=None, owner=OWNER):
    files = [] if upstream else [{"name": name, "size": len(DATA)}]
    return call(
        host,
        "prepare",
        owner=owner,
        plugin="test",
        files=files,
        remote=[FID] if upstream else [],
        upstream=upstream,
        options={},
    )["selection"]


def write(host, key):
    host.upload(*OWNER, key, 0, io.BytesIO(DATA), len(DATA))


def finish(host, key, upstream=None):
    job = call(host, "start", selection=key, upstream=upstream)
    assert job["state"] == "running"
    host.jobs[key].worker.join(timeout=4)
    return call(host, "status", job=key, upstream=upstream)


@pytest.fixture
def fixture_plugin(tmp_path):
    source = tmp_path / "fixture"
    source.mkdir()
    (source / "tool").write_bytes(DATA)
    stream = io.BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr("Example/tool", DATA)
    package = stream.getvalue()
    engine = Engine("1", sha(package), "Example", tree_digest(source))
    spec = Plugin("test", (engine,), (".csv",), True, lambda params, _: require(not params), adapter)
    return spec, package


@pytest.fixture
def host(tmp_path, fixture_plugin):
    spec, package = fixture_plugin
    host = PluginHost(tmp_path / "local", [spec])
    assert not call(host, "list")["plugins"][0]["enabled"]
    host.install(*OWNER, "test", io.BytesIO(package), len(package))
    yield host
    host.close()


def test_registration(tmp_path, fixture_plugin):
    spec, _ = fixture_plugin
    for plugins in ([spec, spec], [replace(spec, api_version=2)], [replace(spec, id="a/b")]):
        with pytest.raises(ValueError):
            PluginHost(tmp_path, plugins)


def test_local_task_scope_and_integrity(host):
    assert call(host, "list")["plugins"][0]["enabled"]
    for other in AUTH[:2]:
        assert not call(host, "list", other)["plugins"][0]["enabled"]
    with pytest.raises(PluginError):
        host.install(*OWNER, "test", io.BytesIO(DATA), len(DATA))
    key = create(host)
    for other in AUTH:
        with pytest.raises(PluginError):
            host.upload(*other, key, 0, io.BytesIO(DATA), len(DATA))
    with pytest.raises(PluginError):
        call(host, "start", selection=key)
    write(host, key)
    with pytest.raises(PluginError):
        write(host, key)
    job = finish(host, key)
    assert job["state"] == "done" and job["summary"] == {"n": 1}
    path = Path(job["directory"])
    assert not (path.parent / "inputs").exists()
    record = (path.parent / "run.json").read_text(encoding="utf-8")
    assert sha(DATA) in record and OWNER[2] not in record
    with pytest.raises(PluginError):
        call(host, "start", selection=key)
    for other in AUTH:
        assert not call(host, "list", other)["jobs"]
        for action in ("cancel", "status"):
            with pytest.raises(PluginError):
                call(host, action, other, job=key)
    with pytest.raises(PluginError):
        call(host, "openResult", job=key, output="../run.json")
    assert call(host, "openResult", job=key, output="txt")[0] == b"test"
    (path / "result.txt").write_bytes(DATA)
    with pytest.raises(PluginError):
        call(host, "openResult", job=key, output="txt")


@pytest.mark.parametrize(
    "name",
    [
        "../file.csv",
        "a//x.csv",
        "NUL.csv",
        "x.exe",
        r"X:\s.csv",
        ".tmp/a.csv",
        "foo:bar.csv",
        "x../a.csv",
        "a/../b.csv",
    ],
)
def test_reject_name(host, name):
    with pytest.raises(PluginError):
        create(host, name)


def test_reject_untrusted_options(host):
    for data in [
        {"action": "run", "command": "anything"},
        {"action": "list", "member": "alice"},
        {"action": "enable", "plugin": "test", "version": "2", "enabled": True},
        {
            "action": "prepare",
            "files": [{"name": "a.csv", "size": 1}],
            "remote": [],
            "plugin": "test",
            "options": {"command": "anything"},
        },
        {
            "action": "prepare",
            "files": [{"name": "a.csv", "size": 1}, {"name": "A.csv", "size": 1}],
            "remote": [],
            "plugin": "test",
            "options": {},
        },
    ]:
        with pytest.raises(PluginError):
            host.request(*OWNER, data, None)


def test_short_upload_changed_input_and_discard(host):
    key = create(host)
    with pytest.raises(PluginError):
        host.upload(*OWNER, key, 0, io.BytesIO(b"a"), len(DATA))
    assert key not in host.pending
    key = create(host)
    write(host, key)
    (host.pending[key].folder / "inputs/unconfirmed.csv").write_bytes(DATA)
    assert finish(host, key)["state"] == "failed"
    key = create(host)
    folder = host.pending[key].folder
    call(host, "discard", selection=key)
    assert not folder.exists()


def test_cancel_and_disable(host):
    entered = threading.Event()

    def slow(run):
        entered.set()
        assert run.cancel.wait(5)
        return adapter(run)

    host.registry["test"] = replace(host.registry["test"], run=slow)
    for action in ("cancel", "disable"):
        entered.clear()
        key = create(host)
        write(host, key)
        call(host, "start", selection=key)
        assert entered.wait(3)
        if action == "cancel":
            call(host, "cancel", job=key)
        else:
            call(host, "enable", plugin="test", version="1", enabled=False)
        host.jobs[key].worker.join(timeout=3)
        job = call(host, "status", job=key)
        assert job["state"] == "cancelled" and not job["outputs"]
    with pytest.raises(PluginError):
        create(host)


def test_logout_cancels_only_matching_session_across_projects(host):
    other = ("alice", "lab", "independent")
    second = ("alice", "second", OWNER[2])
    call(host, "enable", second, plugin="test", version="1", enabled=True)
    done = create(host)
    write(host, done)
    report = Path(finish(host, done)["directory"]) / "result.txt"
    entered = threading.Event()

    def slow(run):
        entered.set()
        assert run.cancel.wait(5)
        return adapter(run)

    spec = host.registry["test"]
    host.registry["test"] = replace(spec, run=slow)
    key = create(host)
    write(host, key)
    call(host, "start", selection=key)
    assert entered.wait(3)
    task = host.jobs[key]
    host.registry["test"] = spec
    pending = create(host, owner=second)
    folder = host.pending[pending].folder
    host.upload(*second, pending, 0, io.BytesIO(DATA), len(DATA))
    independent = create(host, owner=other)
    host.upload(*other, independent, 0, io.BytesIO(DATA), len(DATA))
    host.logout("unrelated")
    assert not task.cancel.is_set() and folder.exists()
    host.logout(OWNER[2])
    task.worker.join(timeout=3)
    assert task.state == "cancelled" and task.outputs == {}
    assert not (task.folder / "inputs").exists() and not (task.folder / "reports").exists()
    assert json.loads((task.folder / "run.json").read_text(encoding="utf-8"))["state"] == "cancelled"
    assert not folder.exists() and set(host.pending) == {independent}
    assert report.read_text() == "test"
    with pytest.raises(PluginError) as inactive:
        call(host, "list")
    assert inactive.value.status == 401
    call(host, "start", other, selection=independent)
    host.jobs[independent].worker.join(timeout=3)
    assert call(host, "status", other, job=independent)["state"] == "done"


def test_logout_during_validation_or_upload_never_leaves_pending_files(host):
    key = create(host)
    folder = host.pending[key].folder

    class Disconnect(io.BytesIO):
        def read(self, n=-1):
            host.logout(OWNER[2])
            return super().read(n)

    with pytest.raises(PluginError):
        host.upload(*OWNER, key, 0, Disconnect(DATA), len(DATA))
    assert not folder.exists()
    other = ("alice", "lab", "new-session")
    host.registry["test"] = replace(host.registry["test"], validate=lambda *_: host.logout(other[2]))
    with pytest.raises(PluginError) as late:
        create(host, owner=other)
    assert late.value.status == 401 and not host.pending


class Team:
    visible = True
    data = DATA

    def connect(self):
        return self

    def close(self):
        pass

    def request(self, method, path, headers):
        assert method == "GET" and headers == {"Authorization": "Bearer token"}
        if path == "/api/projects/lab/datasets":
            files = [{"id": FID, "name": "sample.csv", "sha256": sha(DATA), "size": len(DATA)}]
            rows = [{"id": SOURCE, "version": "v3", "files": files}] if self.visible else []
            self.content = json.dumps(rows).encode()
        else:
            assert path == "/api/projects/lab/files/" + FID
            self.content = self.data

    def getresponse(self):
        stream = io.BytesIO(self.content)
        stream.status = 200
        stream.length = len(self.content)
        return stream


def test_team_file_verification_and_revocation(host):
    team = Team()
    key = create(host, upstream=team)
    team.data = b"wrong"
    assert finish(host, key, team)["state"] == "failed"
    team.data = DATA
    key = create(host, upstream=team)
    assert finish(host, key, team)["sources"] == [SOURCE]
    team.visible = False
    assert call(host, "list", upstream=team)["jobs"] == []
    with pytest.raises(PluginError):
        call(host, "openResult", upstream=team, job=key, output="txt")
    with pytest.raises(PluginError):
        create(host, upstream=team)


def test_corrupt_settings_fail_disabled(host):
    (config,) = host.root.glob("plugin-work/*/test.json")
    config.write_text("{")
    assert not call(host, "list")["plugins"][0]["enabled"]
    call(host, "enable", plugin="test", enabled=True, version="1")
    assert call(host, "list")["plugins"][0]["enabled"]


def test_slow_stream_allows_discard(host):
    key = create(host)
    folder = host.pending[key].folder

    class Interrupt(io.BytesIO):
        def read(self, n=-1):
            call(host, "discard", selection=key)
            return super().read(n)

    with pytest.raises(PluginError):
        host.upload(*OWNER, key, 0, Interrupt(DATA), len(DATA))
    assert not folder.exists()
