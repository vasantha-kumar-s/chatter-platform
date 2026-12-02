"""
Controlled WebSocket concurrency, message throughput, sustained load, and
recovery test suite for Chatter.

Measures monotonic sender-echo latency, receiver-delivery latency, connection
success/drop counts, duplicate/missing messages, and MongoDB persistence.
"""

import argparse
import asyncio
import csv
import json
import math
import statistics
import time
from pathlib import Path
from typing import Any

import httpx
import websockets

from monitor import capture_full_snapshot

RESULTS_DIR = Path(__file__).resolve().parent / "results"
DEFAULT_WS_URL = "ws://127.0.0.1:8000/api/v1/chat/ws"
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


async def run_ws_stage(
    users: list[dict[str, Any]],
    concurrency: int,
    duration_sec: int,
    ramp_up_sec: float,
    msg_interval_sec: float,
    stage_name: str,
) -> dict[str, Any]:
    if concurrency % 2 != 0:
        raise ValueError("Concurrency must be even so users form clean sender/receiver pairs.")
    if len(users) < concurrency:
        raise ValueError(f"Requested {concurrency} users, only {len(users)} available.")

    active_users = users[:concurrency]
    tag_prefix = f"LT|{stage_name}|{int(time.time())}"

    sent_records: dict[str, dict[str, Any]] = {}
    echo_latencies_ms: list[float] = []
    delivery_latencies_ms: list[float] = []
    received_msg_ids: list[str] = []
    seen_receiver_tags: dict[str, int] = {}

    stats = {
        "connections_attempted": concurrency,
        "connections_succeeded": 0,
        "connections_failed": 0,
        "unexpected_disconnects": 0,
        "messages_sent": 0,
        "send_errors": 0,
        "echoes_received": 0,
        "deliveries_received": 0,
        "duplicate_deliveries": 0,
    }

    connection_error_samples: list[str] = []

    stop_event = asyncio.Event()
    start_sending_event = asyncio.Event()
    ramp_delay = ramp_up_sec / max(concurrency, 1)

    async def virtual_client(idx: int, user: dict[str, Any], partner: dict[str, Any]):
        await asyncio.sleep(idx * ramp_delay)
        ws_url = f"{DEFAULT_WS_URL}?token={user['token']}"
        try:
            ws = await websockets.connect(ws_url, open_timeout=15, close_timeout=5)
        except Exception as exc:
            stats["connections_failed"] += 1
            err_str = f"{type(exc).__name__}: {exc}"
            if err_str not in connection_error_samples and len(connection_error_samples) < 5:
                connection_error_samples.append(err_str)
            return

        stats["connections_succeeded"] += 1

        async def receiver_loop():
            try:
                async for raw in ws:
                    recv_t = time.perf_counter()
                    try:
                        data = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    content = data.get("content", "")
                    if not content.startswith(tag_prefix):
                        continue
                    rec = sent_records.get(content)
                    if not rec:
                        continue
                    lat_ms = (recv_t - rec["sent_at"]) * 1000.0
                    if data.get("sender_id") == user["id"]:
                        stats["echoes_received"] += 1
                        echo_latencies_ms.append(lat_ms)
                    elif data.get("receiver_id") == user["id"]:
                        count = seen_receiver_tags.get(content, 0) + 1
                        seen_receiver_tags[content] = count
                        if count == 1:
                            stats["deliveries_received"] += 1
                            delivery_latencies_ms.append(lat_ms)
                            if data.get("id"):
                                received_msg_ids.append(data["id"])
                        else:
                            stats["duplicate_deliveries"] += 1
            except asyncio.CancelledError:
                pass
            except Exception:
                if not stop_event.is_set():
                    stats["unexpected_disconnects"] += 1

        async def sender_loop():
            # Wait until all paired users finish ramp-up before sending
            await start_sending_event.wait()
            seq = 0
            # Stagger initial send across users so sends don't align on identical ms
            await asyncio.sleep((idx % 10) * (msg_interval_sec / 10.0))
            while not stop_event.is_set():
                seq += 1
                tag = f"{tag_prefix}|{user['id']}|{seq}"
                payload = {
                    "receiver_id": partner["id"],
                    "content": tag,
                    "type": "text",
                    "file_url": None,
                }
                sent_records[tag] = {"sent_at": time.perf_counter(), "sender_id": user["id"], "receiver_id": partner["id"]}
                try:
                    await ws.send(json.dumps(payload))
                    stats["messages_sent"] += 1
                except Exception:
                    stats["send_errors"] += 1
                    sent_records.pop(tag, None)
                    break

                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=msg_interval_sec)
                except asyncio.TimeoutError:
                    pass

        recv_task = asyncio.create_task(receiver_loop())
        send_task = asyncio.create_task(sender_loop())

        await stop_event.wait()
        # Allow a short drain window for in-flight echoes/deliveries before closing
        await asyncio.sleep(1.5)
        send_task.cancel()
        recv_task.cancel()
        await asyncio.gather(send_task, recv_task, return_exceptions=True)
        try:
            await ws.close()
        except Exception:
            pass

    tasks = []
    for i in range(0, concurrency, 2):
        u_a = active_users[i]
        u_b = active_users[i + 1]
        tasks.append(asyncio.create_task(virtual_client(i, u_a, u_b)))
        tasks.append(asyncio.create_task(virtual_client(i + 1, u_b, u_a)))

    await asyncio.sleep(ramp_up_sec + 1.0)
    start_sending_event.set()
    steady_start = time.perf_counter()

    # Sample Docker stats mid-run if duration >= 15s
    mid_snapshot = None
    if duration_sec >= 15:
        await asyncio.sleep(duration_sec / 2.0)
        mid_snapshot = capture_full_snapshot(f"{stage_name}_during")
        remaining = max(0.0, (steady_start + duration_sec) - time.perf_counter())
        if remaining > 0:
            await asyncio.sleep(remaining)
    else:
        await asyncio.sleep(duration_sec)

    stop_event.set()
    await asyncio.gather(*tasks, return_exceptions=True)
    total_elapsed = time.perf_counter() - steady_start

    # Verify persistence on sampled pairs (up to 5 pairs)
    sample_pairs = min(5, concurrency // 2)
    persisted_checked = 0
    persisted_matched = 0
    async with httpx.AsyncClient(timeout=15.0) as client:
        for pair_idx in range(sample_pairs):
            u_a = active_users[pair_idx * 2]
            u_b = active_users[pair_idx * 2 + 1]
            expected_tags = {
                t
                for t, rec in sent_records.items()
                if (rec["sender_id"] == u_a["id"] and rec["receiver_id"] == u_b["id"])
                or (rec["sender_id"] == u_b["id"] and rec["receiver_id"] == u_a["id"])
            }
            if not expected_tags:
                continue
            r = await client.get(
                f"{DEFAULT_HTTP_URL}/chat/history/{u_b['id']}",
                headers={"Authorization": f"Bearer {u_a['token']}"},
            )
            if r.status_code == 200:
                hist_contents = {m.get("content") for m in r.json()}
                persisted_checked += len(expected_tags)
                persisted_matched += len(expected_tags & hist_contents)

    echo_sorted = sorted(echo_latencies_ms)
    deliv_sorted = sorted(delivery_latencies_ms)
    missing_deliveries = max(0, stats["messages_sent"] - stats["deliveries_received"])
    total_errors = stats["connections_failed"] + stats["unexpected_disconnects"] + stats["send_errors"] + missing_deliveries
    total_ops = max(stats["connections_attempted"] + stats["messages_sent"], 1)

    result = {
        "stage": stage_name,
        "concurrency": concurrency,
        "ramp_up_sec": ramp_up_sec,
        "duration_sec": duration_sec,
        "msg_interval_sec": msg_interval_sec,
        "elapsed_steady_sec": round(total_elapsed, 2),
        "stats": stats,
        "connection_error_samples": connection_error_samples,
        "missing_deliveries": missing_deliveries,
        "delivery_rate_pct": round((stats["deliveries_received"] / max(stats["messages_sent"], 1)) * 100.0, 2),
        "persistence_sample_checked": persisted_checked,
        "persistence_sample_matched": persisted_matched,
        "persistence_rate_pct": round((persisted_matched / max(persisted_checked, 1)) * 100.0, 2) if persisted_checked else 0.0,
        "messages_sent_per_sec": round(stats["messages_sent"] / max(total_elapsed, 0.001), 2),
        "messages_delivered_per_sec": round(stats["deliveries_received"] / max(total_elapsed, 0.001), 2),
        "error_rate_pct": round((total_errors / total_ops) * 100.0, 2),
        "echo_latency_ms": {
            "count": len(echo_sorted),
            "min": round(echo_sorted[0], 2) if echo_sorted else 0.0,
            "p50": percentile(echo_sorted, 50),
            "p95": percentile(echo_sorted, 95),
            "p99": percentile(echo_sorted, 99),
            "max": round(echo_sorted[-1], 2) if echo_sorted else 0.0,
            "mean": round(statistics.mean(echo_sorted), 2) if echo_sorted else 0.0,
        },
        "delivery_latency_ms": {
            "count": len(deliv_sorted),
            "min": round(deliv_sorted[0], 2) if deliv_sorted else 0.0,
            "p50": percentile(deliv_sorted, 50),
            "p95": percentile(deliv_sorted, 95),
            "p99": percentile(deliv_sorted, 99),
            "max": round(deliv_sorted[-1], 2) if deliv_sorted else 0.0,
            "mean": round(statistics.mean(deliv_sorted), 2) if deliv_sorted else 0.0,
        },
        "mid_snapshot": mid_snapshot,
    }
    return result


def main():
    parser = argparse.ArgumentParser(description="Chatter WebSocket Concurrency & Throughput Test")
    parser.add_argument("--users", type=int, required=True, help="Even number of concurrent WS users")
    parser.add_argument("--duration", type=int, default=30, help="Steady-state duration in seconds")
    parser.add_argument("--ramp-up", type=float, default=5.0, help="Ramp-up duration in seconds")
    parser.add_argument("--msg-interval", type=float, default=1.0, help="Seconds between messages per user")
    parser.add_argument("--stage-name", type=str, default=None, help="Label for results file")
    args = parser.parse_args()

    stage_name = args.stage_name or f"ws_{args.users}"
    users_file = RESULTS_DIR / "test_users.json"
    if not users_file.exists():
        raise SystemExit(f"Missing {users_file}. Run prepare_users.py first.")
    users = json.loads(users_file.read_text(encoding="utf-8"))

    before_snap = capture_full_snapshot(f"{stage_name}_before")
    stage_result = asyncio.run(
        run_ws_stage(
            users=users,
            concurrency=args.users,
            duration_sec=args.duration,
            ramp_up_sec=args.ramp_up,
            msg_interval_sec=args.msg_interval,
            stage_name=stage_name,
        )
    )
    # Wait briefly for Redis cleanup after disconnect (Test E recovery verification)
    time.sleep(2.0)
    after_snap = capture_full_snapshot(f"{stage_name}_after")

    full_output = {
        "test": stage_result,
        "before_snapshot": before_snap,
        "after_snapshot": after_snap,
    }

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    json_path = RESULTS_DIR / f"{stage_name}.json"
    json_path.write_text(json.dumps(full_output, indent=2), encoding="utf-8")

    csv_path = RESULTS_DIR / "ws_summary.csv"
    write_header = not csv_path.exists()
    with csv_path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if write_header:
            writer.writerow(
                [
                    "stage",
                    "concurrency",
                    "conn_ok",
                    "conn_fail",
                    "unexpected_drops",
                    "msgs_sent",
                    "msgs_delivered",
                    "duplicates",
                    "missing",
                    "delivery_rate_pct",
                    "persistence_rate_pct",
                    "msgs_sent_per_sec",
                    "msgs_delivered_per_sec",
                    "deliv_p50_ms",
                    "deliv_p95_ms",
                    "deliv_p99_ms",
                    "echo_p95_ms",
                    "error_rate_pct",
                ]
            )
        s = stage_result["stats"]
        d = stage_result["delivery_latency_ms"]
        e = stage_result["echo_latency_ms"]
        writer.writerow(
            [
                stage_name,
                args.users,
                s["connections_succeeded"],
                s["connections_failed"],
                s["unexpected_disconnects"],
                s["messages_sent"],
                s["deliveries_received"],
                s["duplicate_deliveries"],
                stage_result["missing_deliveries"],
                stage_result["delivery_rate_pct"],
                stage_result["persistence_rate_pct"],
                stage_result["messages_sent_per_sec"],
                stage_result["messages_delivered_per_sec"],
                d["p50"],
                d["p95"],
                d["p99"],
                e["p95"],
                stage_result["error_rate_pct"],
            ]
        )

    print(json.dumps(stage_result, indent=2))


if __name__ == "__main__":
    main()
