"""
Collect real-time infrastructure metrics from Docker, Redis, Kafka,
PostgreSQL, MongoDB, and Prometheus before, during, and after load tests.
"""

import json
import os
import re
import subprocess
import time
from typing import Any

import httpx


def _run_cmd(args: list[str], timeout: int = 15) -> str:
    try:
        res = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return res.stdout.strip()
    except Exception as exc:
        return f"ERROR: {exc}"


def capture_docker_stats() -> list[dict[str, Any]]:
    raw = _run_cmd(["docker", "stats", "--no-stream", "--format", "{{json .}}"], timeout=25)
    rows = []
    for line in raw.splitlines():
        line = line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            item = json.loads(line)
            rows.append(item)
        except json.JSONDecodeError:
            pass

    inspect_raw = _run_cmd(
        [
            "docker",
            "ps",
            "-a",
            "--format",
            "{{.Names}}|{{.Status}}",
        ],
        timeout=10,
    )
    status_map = {}
    for line in inspect_raw.splitlines():
        if "|" in line:
            name, st = line.split("|", 1)
            status_map[name.strip()] = st.strip()

    for row in rows:
        name = row.get("Name", "")
        row["status"] = status_map.get(name, "")
        restart_out = _run_cmd(["docker", "inspect", "-f", "{{.RestartCount}}", name], timeout=5)
        try:
            row["restart_count"] = int(restart_out)
        except ValueError:
            row["restart_count"] = -1
    return rows


def _parse_redis_info(raw: str) -> dict[str, str]:
    parsed = {}
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        k, v = line.split(":", 1)
        parsed[k.strip()] = v.strip()
    return parsed


def capture_redis_metrics() -> dict[str, Any]:
    mem = _parse_redis_info(_run_cmd(["docker", "exec", "chat_redis", "redis-cli", "INFO", "memory"]))
    clients = _parse_redis_info(_run_cmd(["docker", "exec", "chat_redis", "redis-cli", "INFO", "clients"]))
    stats = _parse_redis_info(_run_cmd(["docker", "exec", "chat_redis", "redis-cli", "INFO", "stats"]))
    keyspace = _parse_redis_info(_run_cmd(["docker", "exec", "chat_redis", "redis-cli", "INFO", "keyspace"]))
    dbsize_raw = _run_cmd(["docker", "exec", "chat_redis", "redis-cli", "DBSIZE"])
    presence_counts = _run_cmd(
        [
            "docker",
            "exec",
            "chat_redis",
            "redis-cli",
            "--raw",
            "EVAL",
            "local ks=redis.call('KEYS','presence:*'); local on=0; for _,k in ipairs(ks) do if redis.call('GET',k)=='online' then on=on+1 end end; return {#ks, on}",
            "0",
        ]
    ).splitlines()
    otp_count_raw = _run_cmd(
        [
            "docker",
            "exec",
            "chat_redis",
            "redis-cli",
            "--raw",
            "EVAL",
            "return #redis.call('KEYS','otp:*')",
            "0",
        ]
    )
    presence_key_count = int(presence_counts[0]) if len(presence_counts) >= 1 and presence_counts[0].strip().isdigit() else 0
    presence_online = int(presence_counts[1]) if len(presence_counts) >= 2 and presence_counts[1].strip().isdigit() else 0
    otp_key_count = int(otp_count_raw.strip()) if otp_count_raw.strip().isdigit() else 0

    return {
        "used_memory_human": mem.get("used_memory_human"),
        "used_memory_bytes": int(mem["used_memory"]) if mem.get("used_memory", "").isdigit() else None,
        "used_memory_peak_human": mem.get("used_memory_peak_human"),
        "connected_clients": int(clients["connected_clients"]) if clients.get("connected_clients", "").isdigit() else None,
        "total_commands_processed": int(stats["total_commands_processed"]) if stats.get("total_commands_processed", "").isdigit() else None,
        "instantaneous_ops_per_sec": int(stats["instantaneous_ops_per_sec"]) if stats.get("instantaneous_ops_per_sec", "").isdigit() else None,
        "keyspace_hits": int(stats["keyspace_hits"]) if stats.get("keyspace_hits", "").isdigit() else None,
        "keyspace_misses": int(stats["keyspace_misses"]) if stats.get("keyspace_misses", "").isdigit() else None,
        "db0": keyspace.get("db0"),
        "dbsize": dbsize_raw,
        "presence_key_count": presence_key_count,
        "presence_online_count": presence_online,
        "otp_key_count": otp_key_count,
    }


def capture_kafka_metrics() -> dict[str, Any]:
    topics_raw = _run_cmd(
        ["docker", "exec", "chat_kafka", "kafka-topics", "--bootstrap-server", "localhost:9092", "--describe"],
        timeout=15,
    )
    cg_raw = _run_cmd(
        [
            "docker",
            "exec",
            "chat_kafka",
            "kafka-consumer-groups",
            "--bootstrap-server",
            "localhost:9092",
            "--describe",
            "--group",
            "notification_group",
        ],
        timeout=15,
    )
    parsed_cg = []
    for line in cg_raw.splitlines():
        if line.startswith("notification_group"):
            parts = re.split(r"\s+", line.strip())
            if len(parts) >= 6:
                parsed_cg.append(
                    {
                        "group": parts[0],
                        "topic": parts[1],
                        "partition": parts[2],
                        "current_offset": parts[3],
                        "log_end_offset": parts[4],
                        "lag": parts[5],
                    }
                )
    return {
        "consumer_group": parsed_cg,
        "topics_describe": topics_raw,
    }


def capture_postgres_metrics() -> dict[str, Any]:
    db = os.getenv("POSTGRES_DB", "chat_db")
    user = os.getenv("POSTGRES_USER", "postgres")
    conn_raw = _run_cmd(
        [
            "docker",
            "exec",
            "chat_postgres",
            "psql",
            "-U",
            user,
            "-d",
            db,
            "-t",
            "-A",
            "-c",
            f"SELECT COALESCE(state, 'background') || '|' || count(*) FROM pg_stat_activity WHERE datname='{db}' GROUP BY state;",
        ]
    )
    user_count = _run_cmd(
        [
            "docker",
            "exec",
            "chat_postgres",
            "psql",
            "-U",
            user,
            "-d",
            db,
            "-t",
            "-A",
            "-c",
            "SELECT count(*) FROM users;",
        ]
    )
    states = {}
    for line in conn_raw.splitlines():
        if "|" in line:
            s, cnt = line.split("|", 1)
            states[s] = int(cnt) if cnt.isdigit() else cnt
    return {
        "connections_by_state": states,
        "total_users": int(user_count) if user_count.isdigit() else user_count,
    }


def capture_mongo_metrics() -> dict[str, Any]:
    js = (
        "const s = db.serverStatus();"
        "print(JSON.stringify({"
        "connections: s.connections,"
        "opcounters: s.opcounters,"
        "mem: s.mem,"
        "messages_count: db.messages.countDocuments()"
        "}));"
    )
    raw = _run_cmd(["docker", "exec", "chat_mongo", "mongosh", "chat_db", "--quiet", "--eval", js])
    try:
        return json.loads(raw.splitlines()[-1])
    except Exception:
        return {"raw": raw}


def capture_prometheus_snapshot() -> dict[str, Any]:
    queries = {
        "up": "up",
        "rss_bytes": "process_resident_memory_bytes",
        "cpu_rate_1m": "rate(process_cpu_seconds_total[1m])",
        "http_requests_total": "sum by (job, status) (http_requests_total)",
    }
    out: dict[str, Any] = {}
    try:
        with httpx.Client(timeout=5.0) as client:
            for key, q in queries.items():
                r = client.get("http://localhost:9090/api/v1/query", params={"query": q})
                if r.status_code == 200:
                    out[key] = r.json().get("data", {}).get("result", [])
    except Exception as exc:
        out["error"] = str(exc)
    return out


def capture_full_snapshot(label: str) -> dict[str, Any]:
    return {
        "label": label,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "docker": capture_docker_stats(),
        "redis": capture_redis_metrics(),
        "kafka": capture_kafka_metrics(),
        "postgres": capture_postgres_metrics(),
        "mongo": capture_mongo_metrics(),
        "prometheus": capture_prometheus_snapshot(),
    }


if __name__ == "__main__":
    snap = capture_full_snapshot("manual")
    print(json.dumps(snap, indent=2))
