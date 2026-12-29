"""Deterministic reference for the project-scoped rainfall example."""

import csv
import json
import math
import random
from pathlib import Path
from statistics import fmean, stdev


def calculate():
    valid = []
    with Path(__file__).with_name("sample.csv").open(encoding="utf-8", newline="") as source:
        for row in csv.DictReader(source):
            try:
                value = float(row["rain_mm"])
            except (ValueError, TypeError):
                continue
            if math.isfinite(value) and 0 <= value <= 250:
                valid.append(value)
    rng = random.Random(42)
    means = [fmean(rng.choices(valid, k=len(valid))) for _ in range(1000)] if valid else []
    return {
        "rows": len(valid),
        "mean_mm": fmean(valid) if valid else None,
        "bootstrap_se_mm": stdev(means) if means else None,
        "seed": 42,
    }


if __name__ == "__main__":
    print(json.dumps(calculate()))
