"""Bounded, read-only CSV statistics. Never passes input or output to a model."""

import csv
import hashlib
import io
import math
from statistics import fmean, median
from threading import BoundedSemaphore
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import Field

from . import data, storage
from .core import Actor, access, audit

router = APIRouter(prefix="/projects/{project}/web")
workers = BoundedSemaphore(2)


class Options(data.Input):
    missing: str = Field(default="", max_length=64)
    export: bool = False


def summarize(raw, missing):
    try:
        text = raw.decode("utf-8-sig")
        if "\0" in text:
            raise ValueError
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        names = [name.strip() for name in next(reader, [])]
        if not 1 <= len(names) <= 32 or any(not name or len(name) > 128 for name in names):
            raise HTTPException(422, "首行应为 1 至 32 个列名，每个列名限 128 字。")
        values = [[] for _ in names]
        blanks = [0] * len(names)
        count = 0
        for row in reader:
            if not row:
                continue
            if len(row) != len(names):
                raise HTTPException(422, f"第 {reader.line_num} 行的列数与表头不一致。")
            count += 1
            if count > 10000 or count * len(names) > 100000:
                raise HTTPException(413, "最多统计 1 万行、10 万个单元格。")
            for i, cell in enumerate(row):
                cell = cell.strip()
                if not cell or cell == missing:
                    blanks[i] += 1
                    continue
                try:
                    number = float(cell)
                except ValueError:
                    continue
                if math.isfinite(number):
                    values[i].append(number)
        if not count:
            raise HTTPException(422, "表头下没有数据。")
    except (ValueError, csv.Error):
        raise HTTPException(422, "请选用带表头、逗号分隔的 UTF-8 CSV 文件。") from None
    columns = []
    for name, items, blank in zip(names, values, blanks, strict=True):
        column = {
            "name": name,
            "valid": len(items),
            "missing": blank,
            "other": count - blank - len(items),
        }
        if items:
            try:
                column.update(mean=fmean(items), median=median(items), min=min(items), max=max(items))
                if not math.isfinite(column["median"]):
                    raise OverflowError
            except OverflowError:
                raise HTTPException(422, "数值超出统计范围。") from None
        columns.append(column)
    return {"rows": count, "columns": columns}


def export_table(columns):
    output = io.StringIO(newline="")
    table = csv.writer(output)
    table.writerow(["列名", "有效数值", "缺测", "其他", "均值", "中位数", "最小值", "最大值"])
    keys = ("valid", "missing", "other", "mean", "median", "min", "max")
    for index, column in enumerate(columns, 1):
        # A fixed numeric prefix disambiguates duplicate headers and prevents formula interpretation.
        table.writerow([f"{index} · {column['name']}", *(column.get(k) for k in keys)])
    return Response(
        output.getvalue().encode("utf-8-sig"),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="statistics.csv"'},
    )


@router.post("/csv/{fid}")
def analyze(a: Annotated[Actor, Depends(access)], fid: str, body: Options):
    if not workers.acquire(blocking=False):
        raise HTTPException(429, "统计任务繁忙，请稍后再试。")
    try:
        with a.transaction():
            a.require("member")
            row, path = data.readable_file(a, fid)
            if row["kind"] != "dataset" or not row["filename"].lower().endswith(".csv"):
                raise HTTPException(422, "请选择已发布的 CSV 数据。")
            if row["length"] > storage.MIB:
                raise HTTPException(413, "网页统计仅支持 1 MiB 以内的 CSV 文件。")
            audit(a.db, a.id, a.project, "web.csv.read", fid, row["version"])
        with path.open("rb") as stream:
            raw = stream.read(storage.MIB + 1)
        if hashlib.sha256(raw).hexdigest() != row["sha256"]:
            raise HTTPException(409, "原件校验失败，请联系维护人。")
        result = summarize(raw, body.missing.strip())
        with a.transaction():
            a.require("member")
            data.readable_file(a, fid)
            action = "web.csv.export" if body.export else "web.csv.summary"
            audit(a.db, a.id, a.project, action, fid, row["version"])
        return export_table(result["columns"]) if body.export else result
    finally:
        workers.release()
