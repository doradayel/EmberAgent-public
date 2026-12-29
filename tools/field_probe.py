"""Run only against a newly provisioned Linux fixture via verified SSH and ephemeral TLS."""

import argparse
import json
import os
import re
import secrets
import shlex
import socket
import ssl
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from .campus_bridge import Upstream
from .load_probe import measure

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def fixture(parent, directory, load, source=None, *, outage=False):
    if not re.fullmatch(r"/opt/ember-demo/\.tmp-field-[a-f0-9]{16}", parent):
        raise ValueError("Use only a new, private field test directory")
    config = json.loads((ROOT / "local/campus/admin.json").read_text(encoding="utf-8-sig"))
    if not all(re.fullmatch(r"[a-zA-Z0-9-]+", config[k]) for k in ("user", "hostName")):
        raise ValueError("Bad host config")
    import ipaddress

    host = ipaddress.IPv4Address(config["hostIp"])
    if not host.is_private:
        raise ValueError("Expected campus address")
    vpn = ROOT / "local/vpn"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    remote_port = 40000 + secrets.randbelow(18000)
    env = dict(
        os.environ, SSH_ASKPASS=str(vpn / "ask.exe"), SSH_ASKPASS_REQUIRE="force", DISPLAY="localhost:0"
    )
    linux = (ROOT / "tools/field_host.py").read_text(encoding="utf-8-sig")
    remote = (
        'test "$(hostname)" = '
        + config["hostName"]
        + " && cd "
        + parent
        + " && /opt/ember-demo/app/.venv/bin/python -IB -c "
        + shlex.quote(linux)
    )
    args = [
        str(Path(os.environ["WINDIR"]) / "System32/OpenSSH/ssh.exe"),
        "-T",
        "-F",
        "none",
        "-p",
        str(int(config["port"])),
        "-o",
        "ConnectTimeout=10",
        "-o",
        "PreferredAuthentications=password",
        "-o",
        "NumberOfPasswordPrompts=1",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "UserKnownHostsFile=" + str(vpn / "known_hosts"),
        "-o",
        "GlobalKnownHostsFile=none",
        "-o",
        "HostKeyAlgorithms=ssh-ed25519",
        "-o",
        "ExitOnForwardFailure=yes",
        "-o",
        "ServerAliveInterval=15",
        "-L",
        f"127.0.0.1:{port}:127.0.0.1:{remote_port}",
    ]
    if source:
        args += ["-b", str(ipaddress.IPv4Address(source))]
    args += [config["user"] + "@" + str(host), remote]
    files = {
        p.relative_to(ROOT).as_posix(): p.read_text(encoding="utf-8-sig")
        for pattern in ("*.py", "static/*.html", "static/*.css", "static/*.js")
        for p in (ROOT / "ember").glob(pattern)
    }
    with subprocess.Popen(
        args, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ) as proc:

        def call(payload):
            if payload is not None:
                proc.stdin.write(
                    (payload if isinstance(payload, str) else json.dumps(payload)).encode() + b"\n"
                )
                proc.stdin.flush()
                if payload == "reference":
                    info["frozen"] = True
                if payload in ("stop", "reference"):
                    proc.stdin.close()
            line = proc.stdout.readline()
            if not line:
                failures = re.findall(
                    rb"\b\w+Error\b|forwarding failed|refused|denied|timed out|not found|Freeze failed|Server did not stop|Invalid control|Resource guard|line \d+",
                    proc.stderr.read(),
                )
                raise RuntimeError(f"Remote failure: {failures[-4:]}")
            return json.loads(line)

        try:
            info = call({"load": load, "port": remote_port, "source": files, "outage": outage})
            pem = directory / "public.pem"
            pem.write_text(info["cert"], encoding="ascii")
            up = Upstream("127.0.0.1", port, pem)
            for i in range(30):
                try:
                    up.check()
                    break
                except ssl.SSLCertVerificationError as exc:
                    if exc.verify_code != 9 or i == 29:
                        raise
                    time.sleep(1)
            print("PASS verified fresh isolated TLS fixture", flush=True)
            if outage:
                if not re.fullmatch(r"tmp[0-9a-z_]+", info["temp"]):
                    raise RuntimeError("Bad fixture")
                yield info, up, proc, (args, env, parent + "/" + info["temp"])
                return
            stats = {}
            yield info, up, call, stats
            stats.update(call("stop" if load or not info.get("frozen") else None))
        finally:
            proc.stdin.close()
            if outage and proc.poll() is None:
                proc.terminate()
            if proc.wait(timeout=40) and not outage:
                raise RuntimeError("SSH fixture did not exit normally")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--parent", required=True)
    parser.add_argument("--seconds", type=int, default=1800, choices=range(1, 2101), metavar="1..2100")
    parser.add_argument("--source")
    args = parser.parse_args()
    directory = Path(tempfile.mkdtemp(dir=ROOT / ".tmp", prefix="field-"))
    print(directory.name, flush=True)
    with fixture(args.parent, directory, True, args.source) as (info, up, _call, stats):
        result = measure(
            f"https://127.0.0.1:{up.port}",
            info["accounts"],
            info["dataset"],
            args.seconds,
            None,
            verify=up.context,
        )
    result["server"] = stats
    result["transport"] = "SSH + TLS"
    expected = {
        action: result["requests"][kind]["count"]
        for kind, action in zip(
            ("list", "detail", "file", "task"),
            ("dataset.search", "evidence.open", "file.download", "task.assign"),
        )
    }
    result["reconciled"] = (
        all(stats["audit"].get(action) == n for action, n in expected.items())
        and stats["counts"]["tasks"] == expected["task.assign"]
    )
    (directory / "metrics.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))
    if (
        not result["reconciled"]
        or stats["integrity"] != "ok"
        or stats["counts"]["sessions"]
        or result["errors"]
        or any((result["requests"][k]["p95_ms"] or 9999) >= 2000 for k in ("list", "detail"))
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
