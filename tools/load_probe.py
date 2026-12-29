"""Local, disposable three-member HTTP run. No personal or production endpoints."""

import argparse
import json
import math
import socket
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx2 as httpx
import psutil
import uvicorn
from fastapi.testclient import TestClient

from ember.app import create_app
from ember.demo import SAMPLE, authenticate, provision, sample

MEMBERS = ("alice", "bob", "mentor")
PROJECT = "/api/projects/lab"


def size(root):
    return sum(p.stat().st_size for p in root.rglob("*") if p.is_file())


def measure(url, passwords, dataset, duration, root, *, verify=True):
    proc = psutil.Process()
    peak, available, start_size = 0, psutil.virtual_memory().available, size(root) if root else 0
    barrier = threading.Barrier(3, timeout=10)
    start = time.monotonic()

    def worker(name, assignee):
        measurements = {"list": [], "detail": [], "file": [], "task": []}
        errors = Counter()
        with httpx.Client(base_url=url, verify=verify, trust_env=False, timeout=10) as client:
            client.headers.update(authenticate(client, name, passwords[name]))
            barrier.wait()
            end = time.monotonic() + duration
            i = 0
            while time.monotonic() < end:
                calls = [
                    ("list", "GET", "/datasets?q=rain", None),
                    ("detail", "GET", "/evidence/" + dataset["evidence"], None),
                    ("file", "GET", "/files/" + dataset["files"][0]["id"], None),
                ]
                if i % 10 == 0:
                    calls.append(
                        (
                            "task",
                            "POST",
                            "/tasks",
                            {"title": "合成样例验证", "body": "请复核缺测值", "assignee": assignee},
                        )
                    )
                for kind, method, path, payload in calls:
                    before = time.monotonic()
                    try:
                        response = client.request(method, PROJECT + path, json=payload)
                        response.raise_for_status()
                        measurements[kind].append((time.monotonic() - before) * 1000)
                        if (
                            kind == "file"
                            and response.content != SAMPLE
                            or kind == "task"
                            and response.json()["assignee"] != assignee
                            or kind == "list"
                            and not response.json()
                            or kind == "detail"
                            and response.json()["object"]["id"] != dataset["id"]
                        ):
                            errors["mismatch_" + kind] += 1
                    except httpx.HTTPStatusError as exc:
                        errors[str(exc.response.status_code)] += 1
                    except httpx.RequestError:
                        errors["network"] += 1
                i += 1
                time.sleep(min(1, max(0, end - time.monotonic())))
            client.post("/api/logout")
        return measurements, errors, round(time.monotonic() - end + duration, 2)

    with ThreadPoolExecutor(3) as pool:
        jobs = [pool.submit(worker, m, MEMBERS[(i + 1) % 3]) for i, m in enumerate(MEMBERS)]
        while not all(job.done() for job in jobs):
            peak = max(peak, proc.memory_info().rss)
            available = min(available, psutil.virtual_memory().available)
            time.sleep(0.25)
    runs = [j.result() for j in jobs]
    summary = {}
    for kind in runs[0][0]:
        values = sorted(v for measurements, _, _ in runs for v in measurements[kind])
        summary[kind] = {
            "count": len(values),
            "p95_ms": round(values[math.ceil(len(values) * 0.95) - 1], 2) if values else None,
        }
    return {
        "loopback_seconds" if root else "client_seconds": round(time.monotonic() - start, 1),
        "peak_process_rss": peak,
        "min_system_available": available,
        "disk_growth_bytes": size(root) - start_size if root else None,
        "requests": summary,
        "members": {
            name: {"elapsed": elapsed, "requests": {k: len(v) for k, v in counts.items()}}
            for name, (counts, _, elapsed) in zip(MEMBERS, runs)
        },
        "errors": sum((errors for _, errors, _ in runs), Counter()),
    }


def run(duration):
    tmp = Path(".tmp")
    tmp.mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(dir=tmp, prefix="load-"))
    app = create_app(root)
    passwords = provision(root)
    with TestClient(app) as client:
        dataset = sample(client, passwords)
        owner = authenticate(client, "mentor", passwords["mentor"])
        for member in MEMBERS[1:]:
            client.put(
                f"{PROJECT}/datasets/{dataset['id']}/grants/{member}", headers=owner, json={"read": True}
            ).raise_for_status()
        client.post("/api/logout", headers=owner)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = "http://127.0.0.1:" + str(sock.getsockname()[1])
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            result = measure(url, passwords, dataset, duration, root)
        finally:
            server.should_exit = True
            thread.join(timeout=10)
    print(root)
    (root / "metrics.json").write_text(json.dumps(result, indent=2))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=1800)
    result = run(parser.parse_args().seconds)
    print(json.dumps(result, indent=2))
    if result["errors"] or any(
        (result["requests"][k]["p95_ms"] or 9999) >= 2000 for k in ("list", "detail")
    ):
        raise SystemExit(1)
