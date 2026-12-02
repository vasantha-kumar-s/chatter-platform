"""
Controlled HTTP load test for Chatter REST endpoints through API Gateway:
- POST /api/v1/auth/login
- GET  /api/v1/auth/users/search
- GET  /api/v1/chat/history/{user_id}
- GET  /api/v1/chat/conversations
- GET  /api/v1/chat/presence/{user_id}
"""

import argparse
import asyncio
import csv
import json
import math
import statistics
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx

from monitor import capture_full_snapshot

RESULTS_DIR = Path(__file__).resolve().parent / "results"
DEFAULT_HTTP_URL = "http://127.0.0.1:8000/api/v1"


def percentile(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    k = (len(sorted_vals) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(sorted_vals[int(k)], 2)
    return round(sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f), 2)


async def run_http_load(users: list[dict[str, Any]], workers: int, duration_sec: int) -> dict[str, Any]:
    active_users = users[:workers]
    stop_event = asyncio.Event()

    latencies: dict[str, list[float]] = defaultdict(list)
    counts: dict[str, int] = defaultdict(int)
    errors: dict[str, int] = defaultdict(int)

    limits = httpx.Limits(max_connections=workers * 2, max_keepalive_connections=workers)
    async with httpx.AsyncClient(timeout=20.0, limits=limits) as client:
        async def worker(idx: int):
            u = active_users[idx % len(active_users)]
            partner = active_users[(idx + 1) % len(active_users)]
            headers = {"Authorization": f"Bearer {u['token']}"}

            step = idx
            while not stop_event.is_set():
                step += 1
                # Weighted realistic mix: login (10%), search (20%), history (30%), conversations (20%), presence (20%)
                mod = step % 10
                if mod == 0:
                    name = "POST /auth/login"
                    coro = client.post(
                        f"{DEFAULT_HTTP_URL}/auth/login",
                        json={"email": u["email"], "password": u["password"]},
                    )
                elif mod in (1, 2):
                    name = "GET /auth/users/search"
                    coro = client.get(
                        f"{DEFAULT_HTTP_URL}/auth/users/search?email=loadtest_user_001",
                        headers=headers,
                    )
                elif mod in (3, 4, 5):
                    name = "GET /chat/history/{id}"
                    coro = client.get(
                        f"{DEFAULT_HTTP_URL}/chat/history/{partner['id']}",
                        headers=headers,
                    )
                elif mod in (6, 7):
                    name = "GET /chat/conversations"
                    coro = client.get(
                        f"{DEFAULT_HTTP_URL}/chat/conversations",
                        headers=headers,
                    )
                else:
                    name = "GET /chat/presence/{id}"
                    coro = client.get(
                        f"{DEFAULT_HTTP_URL}/chat/presence/{partner['id']}",
                        headers=headers,
                    )

                t0 = time.perf_counter()
                try:
                    resp = await coro
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    counts[name] += 1
                    latencies[name].append(elapsed_ms)
                    if resp.status_code >= 400:
                        errors[name] += 1
                except Exception:
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    counts[name] += 1
                    latencies[name].append(elapsed_ms)
                    errors[name] += 1

                await asyncio.sleep(0.05)

        tasks = [asyncio.create_task(worker(i)) for i in range(workers)]
        start_t = time.perf_counter()
        await asyncio.sleep(duration_sec)
        stop_event.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        elapsed_sec = time.perf_counter() - start_t

    endpoints_summary = {}
    total_reqs = 0
    total_errs = 0
    all_lats: list[float] = []

    for name, lats in sorted(latencies.items()):
        s_lats = sorted(lats)
        req_cnt = counts[name]
        err_cnt = errors[name]
        total_reqs += req_cnt
        total_errs += err_cnt
        all_lats.extend(s_lats)
        endpoints_summary[name] = {
            "requests": req_cnt,
            "errors": err_cnt,
            "error_rate_pct": round((err_cnt / max(req_cnt, 1)) * 100.0, 2),
            "rps": round(req_cnt / max(elapsed_sec, 0.001), 2),
            "p50_ms": percentile(s_lats, 50),
            "p95_ms": percentile(s_lats, 95),
            "p99_ms": percentile(s_lats, 99),
            "max_ms": round(s_lats[-1], 2) if s_lats else 0.0,
        }

    all_sorted = sorted(all_lats)
    return {
        "workers": workers,
        "duration_sec": round(elapsed_sec, 2),
        "total_requests": total_reqs,
        "total_errors": total_errs,
        "overall_rps": round(total_reqs / max(elapsed_sec, 0.001), 2),
        "overall_error_rate_pct": round((total_errs / max(total_reqs, 1)) * 100.0, 2),
        "overall_latency_ms": {
            "p50": percentile(all_sorted, 50),
            "p95": percentile(all_sorted, 95),
            "p99": percentile(all_sorted, 99),
            "mean": round(statistics.mean(all_sorted), 2) if all_sorted else 0.0,
        },
        "endpoints": endpoints_summary,
    }


def main():
    parser = argparse.ArgumentParser(description="Chatter HTTP Endpoint Load Test")
    parser.add_argument("--workers", type=int, default=50, help="Concurrent HTTP workers")
    parser.add_argument("--duration", type=int, default=30, help="Test duration in seconds")
    args = parser.parse_args()

    users_file = RESULTS_DIR / "test_users.json"
    if not users_file.exists():
        raise SystemExit(f"Missing {users_file}. Run prepare_users.py first.")
    users = json.loads(users_file.read_text(encoding="utf-8"))

    before_snap = capture_full_snapshot(f"http_{args.workers}_before")
    result = asyncio.run(run_http_load(users=users, workers=args.workers, duration_sec=args.duration))
    after_snap = capture_full_snapshot(f"http_{args.workers}_after")

    out_json = RESULTS_DIR / f"http_{args.workers}.json"
    out_json.write_text(
        json.dumps({"test": result, "before_snapshot": before_snap, "after_snapshot": after_snap}, indent=2),
        encoding="utf-8",
    )

    csv_path = RESULTS_DIR / "http_summary.csv"
    write_header = not csv_path.exists()
    with csv_path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if write_header:
            writer.writerow(["workers", "endpoint", "requests", "errors", "error_rate_pct", "rps", "p50_ms", "p95_ms", "p99_ms", "max_ms"])
        for ep, metrics in result["endpoints"].items():
            writer.writerow(
                [
                    args.workers,
                    ep,
                    metrics["requests"],
                    metrics["errors"],
                    metrics["error_rate_pct"],
                    metrics["rps"],
                    metrics["p50_ms"],
                    metrics["p95_ms"],
                    metrics["p99_ms"],
                    metrics["max_ms"],
                ]
            )

    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
