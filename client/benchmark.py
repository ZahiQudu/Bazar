"""Measure Lab 2 query, cache, and purchase latency."""

import argparse
import csv
import statistics
import time
from pathlib import Path

import requests


TIMEOUT = 15


def timed_request(method, url, **kwargs):
    started = time.perf_counter()
    response = requests.request(method, url, timeout=TIMEOUT, **kwargs)
    elapsed_ms = (time.perf_counter() - started) * 1000
    response.raise_for_status()
    return elapsed_ms, response.json()


def percentile(values, fraction):
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, round((len(ordered) - 1) * fraction))
    return ordered[index]


def summary(name, cache_mode, values):
    return {
        "scenario": name,
        "cache_mode": cache_mode,
        "iterations": len(values),
        "average_ms": round(statistics.fmean(values), 3),
        "p50_ms": round(percentile(values, 0.50), 3),
        "p95_ms": round(percentile(values, 0.95), 3),
    }


def measure(frontend_url, catalog_url, iterations, cache_mode):
    frontend_url = frontend_url.rstrip("/")
    catalog_url = catalog_url.rstrip("/")
    cold = []
    warm = []
    invalidations = []
    purchases = []

    timed_request(
        "PUT",
        f"{catalog_url}/update/2",
        json={"quantity": iterations + 100},
    )

    for _ in range(iterations):
        if cache_mode == "enabled":
            invalidation_ms, _ = timed_request(
                "POST",
                f"{frontend_url}/internal/invalidate/2",
            )
            invalidations.append(invalidation_ms)
        cold_ms, _ = timed_request("GET", f"{frontend_url}/info/2")
        cold.append(cold_ms)
        if cache_mode == "enabled":
            warm_ms, _ = timed_request("GET", f"{frontend_url}/info/2")
            warm.append(warm_ms)

    for _ in range(iterations):
        purchase_ms, body = timed_request("POST", f"{frontend_url}/purchase/2")
        if not body.get("success"):
            raise RuntimeError(f"purchase failed: {body}")
        purchases.append(purchase_ms)

    rows = [
        summary("query-cold", cache_mode, cold),
        summary("purchase", cache_mode, purchases),
    ]
    if cache_mode == "enabled":
        rows.insert(1, summary("query-warm", cache_mode, warm))
        rows.insert(2, summary("cache-invalidation", cache_mode, invalidations))
    return rows


def write_csv(path, rows):
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    fields = ["scenario", "cache_mode", "iterations", "average_ms", "p50_ms", "p95_ms"]
    with output.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend", default="http://127.0.0.1:5000")
    parser.add_argument("--catalog", default="http://127.0.0.1:5001")
    parser.add_argument("--iterations", type=int, default=100)
    parser.add_argument("--cache-mode", choices=("enabled", "disabled"), default="enabled")
    parser.add_argument("--output", default="docs/performance.csv")
    args = parser.parse_args()

    if args.iterations < 1:
        parser.error("--iterations must be at least 1")
    rows = measure(args.frontend, args.catalog, args.iterations, args.cache_mode)
    write_csv(args.output, rows)
    for row in rows:
        print(
            f"{row['scenario']:<20} {row['cache_mode']:<8} "
            f"avg={row['average_ms']:.3f} ms "
            f"p50={row['p50_ms']:.3f} ms "
            f"p95={row['p95_ms']:.3f} ms"
        )


if __name__ == "__main__":
    main()
