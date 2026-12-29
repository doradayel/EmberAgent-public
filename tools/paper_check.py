"""Adapter for the approved PaperDataCheck Windows portable release."""

import json
import re
import sys
import sysconfig
from pathlib import Path

from .plugin_engines import Engine, run_process
from .plugin_host import Plugin, Result, Run
from .plugin_inputs import regular, require

ENGINE = Engine(
    "0.2.0",
    "303c3e86684c6af2853684e3df707f5555b20bb5038497deef73f29b34961dff",
    "PaperDataCheck",
    "c18893b16282dfe258b5caf84d8d574e49ee9213e1e30fbf4c37acc59e6bdca6",
)
MANIFEST = "核对清单.csv"


def validate(options, files):
    label = options.get("label", "")
    require(
        options.keys() <= {"label"}
        and isinstance(label, str)
        and len(label) <= 120
        and not re.search(r"[\x00-\x1f\ud800-\udfff]", label),
        "请核对送审版本标签。",
    )
    require(any(item.name != MANIFEST for item in files), "请选择论文或数据表，不能只核对清单。")
    for item in files:
        if Path(item.name).name.casefold() == MANIFEST:
            require(item.name == MANIFEST, "核对清单.csv 必须放在所选文件夹根目录。")


def _details(report, docs):
    for doc in docs:
        for row in doc["findings"]:
            yield (
                row["priority"] + " · " + row["kind"],
                row["reason"],
                (doc["file"], row.get("table"), row.get("where")),
            )
    for row in report["checks"]:
        if not row["issues"]:
            continue
        values = []
        for key, label in (("n", "样本量"), ("mean", "均值"), ("sd", "样本标准差")):
            if row["reported"][key] and any(s.startswith(label) for s in row["issues"]):
                actual = row["actual"][key]
                values.append(
                    f"{label}报值 {row['reported'][key]}，复算 {actual if actual is not None else '不可用'}"
                )
        yield (
            "、".join(row["issues"]),
            "。".join(values) or "请对照原始选区。",
            (row["file"], row["sheet"], row["address"], row.get("figure"), row["source"]),
        )
    for row in report["matches"]:
        yield (
            "核实数据用途",
            f"{row['n']} 个值匹配 {row['generator']} 参考序列，种子 {row['seed']}。",
            (row["file"], row["sheet"], row["address"], row.get("role")),
        )
    for sheet in report["sheets"]:
        if sheet["rand_count"]:
            yield (
                "核实公式",
                f"检测到 {sheet['rand_count']} 个随机公式单元格。",
                (sheet["file"], sheet["sheet"], "、".join(sheet["rand_examples"])),
            )


def summary(report, label):
    """Keep raw errors (including absolute paths) and PDF crops inside the original report."""
    pdf = report.get("pdf", {})
    docs = pdf.get("documents", [])
    sheets = report["sheets"]
    tests = [sum(d["checks"].values()) for d in docs]
    headers = []
    truncated = sum(len(d["tables"]) for d in docs) > 5
    for d in docs:
        for table in d["tables"][: 5 - len(headers)]:
            fields = " / ".join(table["headers"])
            header = f"{d['file']} · {table['name']} · {fields}"
            truncated |= len(header) > 480
            headers.append(header[:480])
    items = []
    for title, text, location in _details(report, docs):
        if len(items) == 30:
            truncated = True
            break
        where = " · ".join(filter(None, location))
        truncated |= len(title) > 120 or len(text) > 500 or len(where) > 300
        items.append({"label": title[:120], "message": text[:500], "where": where[:300]})
    return {
        "label": label,
        "files": len(report["files"]),
        "errors": len(report["errors"]),
        "ignored": len(report["ignored"]),
        "numbers": sum(s["numbers"] for s in sheets),
        "covered": sum(s["covered"] for s in sheets),
        "documents": len(docs),
        "pages": sum(len(d["pages"]) for d in docs),
        "tables": sum(len(d["tables"]) for d in docs),
        "tests": sum(tests),
        "unchecked": tests.count(0),
        "unread": sum(p["source"] == "无可读文字" for d in docs for p in d["pages"]),
        "issues": sum(bool(c["issues"]) for c in report["checks"]),
        "checks": len(report["checks"]),
        "findings": sum(len(d["findings"]) for d in docs),
        "matches": len(report["matches"]),
        "formulas": sum(s["rand_count"] for s in sheets),
        "duplicates": len(report["duplicates"]),
        "images": len(pdf.get("image_pairs", [])),
        "reuse": len(pdf.get("reuse", [])),
        "plots": len(pdf.get("plot_matches", [])),
        "notes": len(pdf.get("notes", [])) + sum(len(d["notes"]) for d in docs),
        "headers": headers,
        "items": items,
        "truncated": truncated,
    }


def read_result(job: Run, rc: int):
    require(rc in (0, 2), "核对程序异常退出，未生成可用结果。")
    reports = list(job.output.glob("*.json"))
    require(len(reports) == 1, "没有找到唯一的新报告。")
    raw = reports[0]
    page = raw.with_suffix(".html")
    require(
        0 < regular(raw).st_size <= 128 * 1024 * 1024 and regular(page).st_size > 0,
        "报告为空或过大，请分批核对。",
    )
    report = json.loads(raw.read_bytes())
    require(report["version"] == job.version, "报告版本与运行版本不符。")
    require(
        isinstance(report["errors"], list) and bool(report["errors"]) == (rc == 2),
        "程序状态与报告不一致。",
    )
    expected = job.hashes.copy()
    manifest = expected.pop(MANIFEST, None)
    actual = {f["file"]: f["sha256"] for f in report["files"]}
    require(
        len(actual) == len(report["files"]) and actual.items() <= expected.items(),
        "报告来源与确认的输入不符。",
    )
    if rc == 0:
        require(actual == expected and not report["ignored"], "报告未覆盖全部已确认文件。")
    if rc == 0 or "manifest_sha256" in report:
        require(report.get("manifest_sha256") == manifest, "核对清单的摘要不一致。")
    info = summary(report, job.options.get("label", ""))
    state, message = "done", "扫描结束，请先核对覆盖范围，再查看复核线索。"
    if not actual:
        state, message = "failed", "没有成功读取的文件，请在本机报告中检查原因。"
    elif rc == 2:
        state, message = "partial", "部分完成，请在原报告中核实错误并补查。"
    elif info["unchecked"]:
        message = "有论文未执行数值检查，请检查表头和识别结果。"
    elif not info["covered"]:
        message = "没有数值进入严格序列比对，请核对覆盖范围。"
    return Result(state, message, info, {"html": page, "json": raw})


def run(job: Run):
    app = job.engine / "app"
    argv = [
        str(app / "python/python.exe"),
        "-I",
        "-B",
        "-X",
        "utf8",
        str(app / "portable_entry.py"),
        "--no-open",
        "--output",
        str(job.output),
        "--",
        str(job.source),
    ]
    rc = run_process(argv, job.output, job.cancel, timeout=1800)
    return read_result(job, rc)


PAPER_CHECK = Plugin(
    id="paper-data-check",
    engines=(ENGINE,),
    extensions=(".pdf", ".xlsx", ".csv", ".tsv"),
    available=sys.platform == "win32" and sysconfig.get_platform() == "win-amd64",
    validate=validate,
    run=run,
)
