"""Run the browser and (optionally) installed DSH on a fresh synthetic loopback server."""

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ember.web_model import Provider

from .demo_fixture import fixture


@contextmanager
def model_fixture():
    """A real loopback HTTP exchange with a deterministic test double, no external traffic."""
    received = []

    class Model(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if (
                self.path != "/v1/chat/completions"
                or self.headers.get("Authorization") != "Bearer test-private-key"
            ):
                return self.send_error(403)
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append(payload)
            messages = payload["messages"]
            question = messages[-1]["content"]
            if question == "test-redirect":
                self.send_response(307)
                self.send_header("Location", "/provider-private")
                self.end_headers()
                return
            answer = f"模拟回复 {len(messages) // 2} <b>纯文本</b>"
            data = json.dumps({"choices": [{"message": {"content": answer}}]}).encode()
            if question == "test-bad-response":
                data = b"provider-private"
            if question == "test-large":
                data = b"x" * 270000
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with ThreadingHTTPServer(("127.0.0.1", 0), Model) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield (
                Provider(
                    endpoint=f"http://127.0.0.1:{server.server_port}/v1/chat/completions",
                    model="fixture-model",
                    api_key="test-private-key",
                ),
                received,
            )
        finally:
            server.shutdown()
            thread.join(timeout=5)


def main():
    args = argparse.ArgumentParser()
    args.add_argument("--dsh", action="store_true", help="Windows DSH Web, Chrome and MCP")
    dsh = args.parse_args().dsh
    tmp = Path(".tmp").resolve()
    tmp.mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(dir=tmp, prefix="ui-"))
    with fixture(root, "Test-pass-1234") as (port, passwords):
        env = dict(
            os.environ,
            EMBER_TEST_ORIGIN=f"http://127.0.0.1:{port}",
            TEMP=str(tmp),
            TMP=str(tmp),
            TMPDIR=str(tmp),
        )
        verify_web(env, passwords, False)
        if dsh:
            subprocess.run(
                [shutil.which("pwsh"), "-NoProfile", "-File", "tools/dsh-profile.ps1", "-PrepareOnly"],
                check=True,
                env=env,
                timeout=60,
            )
        for name in ["dsh", "dsh-mcp", "panel"] if dsh else ["panel"]:
            subprocess.run([shutil.which("node"), f"tests/{name}.mjs"], check=True, env=env, timeout=160)
    with (
        model_fixture() as (provider, received),
        fixture(root / "web", provider=provider) as (port, users),
    ):
        verify_web(dict(env, EMBER_TEST_ORIGIN=f"http://127.0.0.1:{port}"), users, True)
        assert len(received) == 3 and "提纲" in received[-1]["messages"][0]["content"]
        assert all("rain.csv" not in str(req) and "rain_mm" not in str(req) for req in received)


def verify_web(env, users, model):
    sample = {"alice": users["alice"], "bob": users["bob"], "model": model}
    subprocess.run(
        [shutil.which("node"), "tests/web.mjs"],
        check=True,
        env=env,
        timeout=120,
        input=json.dumps(sample).encode(),
    )


if __name__ == "__main__":
    main()
