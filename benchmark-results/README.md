# Benchmark Results

Raw JSON and CSV evidence from controlled HTTP and WebSocket load tests executed against the local 12-container Docker Compose stack.

---

## Test Environment

- **Host Machine**: Windows 11 laptop (`12th Gen Intel Core i5-12500H`, 12 cores / 16 threads, `15.69 GB` system RAM)
- **Docker / WSL2**: Docker Engine `29.1.3`, Docker Compose `v5.0.1` (WSL2 VM memory limit `7.602 GiB`)
- **Service Topology**: Single Uvicorn worker per FastAPI service (`api_gateway`, `auth_service`, `chat_service`, `file_service`) + `notification_service`, PostgreSQL `15.20`, MongoDB `6.0.28`, Redis `7.4.12`, Kafka + Zookeeper (`7.3.0`), Prometheus, Grafana
- **Load Tooling**: Custom Python `3.11` `asyncio` (`websockets` + `httpx`) harness under [../tests/load/](../tests/load/)

---

## Methodology & Key Distinctions

- **Registered Users vs. Concurrent Users**: `10,006` total accounts existed in PostgreSQL by the end of stress testing. Concurrent WebSocket users represent simultaneously connected, active clients sending/receiving messages in real time.
- **Isolated Test Accounts**: Load tests used dedicated `@loadtest.example.com` accounts pre-seeded in PostgreSQL so tests never triggered Gmail SMTP or Supabase external quotas.
- **Message Delivery vs. Database Persistence**: `chat_service` persists every incoming WebSocket message to MongoDB (`await new_message.insert()`) before attempting WebSocket delivery. Under severe saturation (`10,000` users), MongoDB persisted `100%` of messages received by `chat_service` even when WebSocket delivery failed.

---

## Verified Benchmark Files

### WebSocket Tests ([websocket/](websocket/))

| File | Scenario | Connections (Ok / Fail) | Sent / Delivered | MongoDB Persisted | Throughput | P50 / P95 / P99 Latency | Error Rate |
|---|---|---:|---:|---:|---:|---:|---:|
| [500-concurrent-users.json](websocket/500-concurrent-users.json) | `500` users, `25s` ramp, `30s` steady, `1s` interval | `500 / 0` | `11,450 / 11,450` (`100.0%`) | `11,450` (`100.0%`) | `361.03 msg/s` | `28.50 / 250.74 / 415.10 ms` | `0.0%` |
| [1000-concurrent-users-final.json](websocket/1000-concurrent-users-final.json) | `1,000` users, `40s` ramp, `30s` steady, `2s` interval (post-TTL fix) | `1,000 / 0` | `11,500 / 11,500` (`100.0%`) | `11,500` (`100.0%`) | `361.56 msg/s` | `54.33 / 587.27 / 630.10 ms` | `0.0%` |
| [100-users-10-minute-sustained.json](websocket/100-users-10-minute-sustained.json) | `100` users, `10s` ramp, `600s` (`10m`) steady, `1s` interval | `100 / 0` | `58,760 / 58,760` (`100.0%`) | `58,760` (`100.0%`) | `97.68 msg/s` | `15.33 / 54.39 / 76.70 ms` | `0.0%` |
| [10000-users-stress-limit.json](websocket/10000-users-stress-limit.json) | `10,000` users, `100s` ramp, `20s` steady, `10s` interval (stress limit) | `7,884 / 2,116` | `7,882 / 1,190` (`15.10%`) | `7,882` of received (`100.0%`) | `21.58 msg/s` delivered | `50,909.65 / 52,195.53 / 52,217.33 ms` | `49.27%` |

### 10,000-User Stress Test Breakdown (Not Supported Capacity)

At `10,000` attempted connections, the single-worker `api_gateway` proxy (`~15,768` concurrent client + upstream sockets) pegged `101.27%` CPU and `1.128 GiB` RAM, `chat_service` reached `697.6 MiB` RAM, `2,116` handshakes failed (`TimeoutError` / `HTTP 403`), delivery dropped to `15.10%`, P95 latency degraded to `52.2s`, and Prometheus scrapes timed out (`up = 0`) until the test ended.

### HTTP Load Summary ([http/http-load-summary.csv](http/http-load-summary.csv))

Tested at `25`, `50`, and `100` concurrent workers (`30s` each) across a weighted mix (`10%` login, `20%` search, `30%` history, `20%` conversations, `20%` presence):
- Peak throughput: **`42.09 req/s`** (`0.0%` errors) at `50` workers.
- Primary HTTP bottleneck: `POST /auth/login` (`4.07–4.70 req/s`, `213–241 ms` isolated) due to synchronous CPU-bound `bcrypt` verification on `auth_service`'s single `asyncio` event loop.

---

## Local Benchmark Limitations

These measurements reflect a single local development machine running both the load generator and all 12 Docker containers simultaneously over loopback networking. They are **not** production capacity guarantees; real-world capacity depends on network topology, multi-worker/multi-node scaling, and external database tiers.
