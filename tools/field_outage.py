"""Manual VPN outage in a disposable fixture. Does not start or stop anyone's VPN."""

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path

import psutil

from .dsh_client import session
from .field_probe import ROOT, fixture


def adapter():
    name = os.getenv("EMBER_VPN_ADAPTER", "")
    prefix = os.getenv("EMBER_VPN_PREFIX", "")
    if not name.strip() or not prefix:
        return None
    if not re.fullmatch(r"(?:0|[1-9][0-9]{0,2})(?:\.(?:0|[1-9][0-9]{0,2})){2}", prefix) or any(
        int(part) > 255 for part in prefix.split(".")
    ):
        raise ValueError("EMBER_VPN_PREFIX must contain three IPv4 octets")
    return next(
        (
            row.address
            for row in psutil.net_if_addrs().get(name, [])
            if row.family == socket.AF_INET and row.address.startswith(prefix + ".")
        ),
        None,
    )


def wait(child, condition, seconds=100):
    for _ in range(seconds * 5):
        if condition():
            return
        if child.poll() is not None:
            raise RuntimeError("Browser stopped early")
        time.sleep(0.2)
    raise TimeoutError("Stage timeout")


def run(parent, tunnel_only=False):
    source = adapter()
    if not source:
        raise RuntimeError("Configure a dedicated test connection as described in docs/campus.md")
    directory = Path(tempfile.mkdtemp(dir=ROOT / ".tmp", prefix="outage-"))
    work = directory / "work"
    print(directory.name, flush=True)
    with fixture(parent, directory, False, source, outage=True) as (info, up, initial, connection):
        args, env, remote = connection
        with browser(up, work, info["accounts"]["alice"]) as child:
            wait(child, lambda: (work / "accepted").is_file())
            if tunnel_only:
                print("SSH tunnel interruption only; VPN remains connected", flush=True)
            else:
                print("请断开本次专用 VPN。", flush=True)
                wait(child, lambda: not adapter(), 65)
            if initial.poll() is None:
                initial.terminate()
            initial.wait(10)
            (work / "down").touch()
            wait(child, lambda: (work / "offline-verified").is_file())
            if not tunnel_only:
                print("请重新连接本次专用 VPN。", flush=True)
                wait(child, adapter)
                time.sleep(4)
            args[args.index("-b") + 1] = adapter()
            args[-1] = (
                "cd "
                + remote
                + ' && echo READY && read command && test "$command" = finish && touch finish'
            )
            with subprocess.Popen(
                args,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            ) as again:
                try:
                    if again.stdout.readline().strip() != b"READY":
                        raise RuntimeError("Cannot restore tunnel")
                    up.check()
                    (work / "up").touch()
                    if child.wait(75):
                        raise RuntimeError("Outage test failed")
                finally:
                    if again.poll() is None:
                        again.communicate(input=b"finish\n", timeout=20)
            check = subprocess.run(
                [
                    *args[: args.index("-L")],
                    "-b",
                    adapter(),
                    args[-2],
                    "sleep 3 && test ! -d " + remote,
                ],
                env=env,
                timeout=25,
                check=False,
                capture_output=True,
            )
            if check.returncode:
                raise RuntimeError("Check temporary service shutdown")
            print("PASS temporary fixture removed")


@contextmanager
def browser(up, work, secret):
    directory = work.parent
    with session(up, work) as (address, origin, _):
        data = {
            "address": address,
            "origin": origin,
            "workspace": str(work),
            "password": secret,
            "outage": True,
        }
        with subprocess.Popen(
            [shutil.which("node"), ROOT / "tests/dsh-personal.mjs"],
            stdin=subprocess.PIPE,
            env=dict(os.environ, TEMP=str(directory), TMP=str(directory), TMPDIR=str(directory)),
        ) as child:
            try:
                child.stdin.write(json.dumps(data).encode())
                child.stdin.close()
                yield child
            finally:
                if child.poll() is None:
                    child.terminate()


def simulate():
    from .verify_ui import fixture as local_fixture

    directory = Path(tempfile.mkdtemp(dir=ROOT / ".tmp", prefix="outage-local-"))
    work = directory / "work"

    class Local:
        offline = False

        def connect(self):
            if self.offline:
                raise ConnectionError
            return HTTPConnection("127.0.0.1", port, timeout=10)

    up = Local()
    print("Local simulation only", flush=True)
    with (
        local_fixture(directory / "service") as (port, accounts),
        browser(up, work, accounts["alice"]) as child,
    ):
        wait(child, lambda: (work / "accepted").is_file())
        up.offline = True
        (work / "down").touch()
        wait(child, lambda: (work / "offline-verified").is_file())
        up.offline = False
        (work / "up").touch()
        if child.wait(60):
            raise RuntimeError("Local outage test failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--parent")
    mode.add_argument("--local", action="store_true")
    parser.add_argument("--tunnel-only", action="store_true")
    args = parser.parse_args()
    if args.local:
        simulate()
    else:
        run(args.parent, args.tunnel_only)
