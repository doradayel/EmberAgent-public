"""The paper adapter must verify provenance and distinguish coverage from process success."""

import json
import threading
from dataclasses import replace
from pathlib import Path

import pytest

from tools.paper_check import ENGINE, MANIFEST, PAPER_CHECK, read_result, summary
from tools.plugin_catalog import PLUGINS
from tools.plugin_host import Run
from tools.plugin_inputs import Input, PluginError

FILE = "图/合成.csv"


def report():
    return {
        "version": ENGINE.version,
        "files": [{"file": FILE, "sha256": "a" * 64}],
        "ignored": [],
        "matches": [],
        "duplicates": [],
        "checks": [],
        "errors": [],
        "sheets": [{"numbers": 2, "covered": 0, "rand_count": 0}],
    }


@pytest.fixture
def job(tmp_path):
    return Run(
        tmp_path,
        ENGINE.version,
        tmp_path,
        tmp_path,
        {FILE: "a" * 64},
        {"label": "student-v1"},
        threading.Event(),
    )


def save(job, payload):
    path = job.output / "核对.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    path.with_suffix(".html").write_text("ok")


def test_registration_and_manifest():
    assert PAPER_CHECK in PLUGINS
    files = [Input(FILE, 10)]
    PAPER_CHECK.validate({"label": "v1"}, files + [Input(MANIFEST, 100)])
    for opts, batch in [
        ({"path": "arbitrary"}, files),
        ({"label": "a\nb"}, files),
        ({"label": "x" * 121}, files),
        ({}, [Input(MANIFEST, 1)]),
        ({}, [Input("other/" + MANIFEST, 1)]),
    ]:
        with pytest.raises(PluginError):
            PAPER_CHECK.validate(opts, batch)


def test_coverage_and_errors(job):
    payload = report()
    save(job, payload)
    result = read_result(job, 0)
    assert (
        result.state == "done"
        and "没有数值" in result.message
        and result.summary["label"] == "student-v1"
    )
    payload["errors"] = [r"D:\sensitive-data"]
    save(job, payload)
    partial = read_result(job, 2)
    assert partial.state == "partial" and "sensitive-data" not in str(partial.summary)
    payload.update(files=[], sheets=[])
    save(job, payload)
    failure = read_result(job, 2)
    assert failure.state == "failed" and failure.outputs.keys() == {"html", "json"}


def test_no_unverified_results(job):
    payload = report()
    with pytest.raises(PluginError):
        read_result(job, 0)
    save(job, payload)
    for rc in [1, 2, 3]:
        with pytest.raises(PluginError):
            read_result(job, rc)
    for change in [
        {"version": "other"},
        {"files": []},
        {"files": payload["files"] * 2},
        {"files": [{"file": FILE, "sha256": "z" * 64}]},
        {"manifest_sha256": "c" * 64},
        {"errors": ["error"]},
        {"ignored": ["x"]},
    ]:
        save(job, payload | change)
        with pytest.raises(PluginError):
            read_result(job, 0)
    job = replace(job, hashes=job.hashes | {MANIFEST: "c" * 64})
    save(job, payload)
    with pytest.raises(PluginError):
        read_result(job, 0)
    save(job, payload | {"manifest_sha256": "c" * 64})
    assert read_result(job, 0).state == "done"
    Path(job.output, "extra.json").write_text("{}")
    with pytest.raises(PluginError):
        read_result(job, 0)


def test_unchecked_pdf_and_rounding():
    payload = report()
    payload["pdf"] = {
        "documents": [
            {
                "file": "p.pdf",
                "pages": [{"source": "文本层"}],
                "checks": {},
                "findings": [],
                "notes": [],
                "tables": [{"name": "表1", "headers": ["4.00", "2.00", "1.50"]}],
            }
        ]
    }
    payload["checks"] = [
        {
            "file": FILE,
            "sheet": "数据",
            "address": "B2:B5",
            "source": "清单",
            "issues": ["均值不一致"],
            "reported": {"mean": "1.00000000", "sd": "", "n": ""},
            "actual": {"mean": 1.00000001},
        }
    ] * 31
    s = summary(payload, "")
    assert s["unchecked"] == 1 and s["tests"] == 0 and "4.00" in s["headers"][0]
    assert s["issues"] == 31 and s["truncated"] and len(s["items"]) == 30
    assert "1.00000001" in s["items"][0]["message"]
