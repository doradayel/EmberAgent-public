"""A fresh synthetic Ember service, bound only to loopback."""

import socket
import threading
import time
from contextlib import contextmanager

import uvicorn
from fastapi.testclient import TestClient

from ember.app import create_app
from ember.demo import provision, sample


@contextmanager
def fixture(root, password=None, *, provider=None):
    app = create_app(root, frame_origin="http://127.0.0.1:*", web_model_config=provider)
    passwords = provision(root, password=password)
    with TestClient(app) as client:
        sample(client, passwords)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(
            uvicorn.Config(app, log_level="warning", access_log=False, proxy_headers=False)
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            if not server.started:
                raise RuntimeError("Local fixture startup failed")
            yield sock.getsockname()[1], {k: passwords[k] for k in ("alice", "bob", "mentor")}
        finally:
            server.should_exit = True
            thread.join(timeout=10)
