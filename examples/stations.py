"""Reproduce the synthetic v3 station summary offline. The input stays unchanged."""

import argparse
import csv
import math
from pathlib import Path
from statistics import fmean


def summarize(source: Path, output: Path):
    values = []
    missing = 0
    with source.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != ["station", "rain_mm"]:
            raise ValueError("请选取测站演示文件 rain.csv")
        for row in reader:
            value = float(row["rain_mm"])
            if value == -999:
                missing += 1
            elif not math.isfinite(value) or value < 0:
                raise ValueError("请核对异常降雨量")
            else:
                values.append(value)
    if not values:
        raise ValueError("没有有效记录")
    with output.open("x", encoding="utf-8", newline="") as stream:
        table = csv.writer(stream)
        table.writerow(["valid_stations", "missing_stations", "mean_mm", "max_mm"])
        table.writerow([len(values), missing, fmean(values), max(values)])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="复算测站样例，生成可选择分享的结果表")
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    summarize(args.source, args.output)
