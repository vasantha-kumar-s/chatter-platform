# Performance & Load Testing

Controlled HTTP and WebSocket benchmarks were executed on a single Windows 11 development machine (`12th Gen Intel Core i5-12500H`, `15.69 GB` RAM, Docker Engine `29.1.3`, WSL2 limit `7.602 GiB`) running all 12 containers simultaneously with 1 Uvicorn worker per FastAPI service.

Raw JSON and CSV outputs are stored in [../benchmark-results/](../benchmark-results/README.md).

---

## 1. WebSocket Concurrency, Throughput & Persistence

| Scenario | Concurrency | Connected (Ok / Fail) | Sent / Delivered | Full MongoDB Persisted | Throughput | P50 / P95 / P99 Delivery Latency | Error Rate |
|---|---:|---:|---:|---:|---:|---:|---:|
| **500-User Benchmark** | `500` | `500 / 0` | `11,450 / 11,450` (`100.0%`) | `11,450` (`100.0%`) | `361.03 msg/s` | `28.50 / 250.74 / 415.10 ms` | `0.0%` |
| **1,000-User Final (Post-TTL Fix)** | `1,000` | `1,000 / 0` | `11,500 / 11,500` (`100.0%`) | `11,500` (`100.0%`) | `361.56 msg/s` | `54.33 / 587.27 / 630.10 ms` | `0.0%` |
| **100-User 10-Min Sustained** | `100` | `100 / 0` | `58,760 / 58,760` (`100.0%`) | `58,760` (`100.0%`) | `97.68 msg/s` | `15.33 / 54.39 / 76.70 ms` | `0.0%` |
| **10,000-User Stress Limit** *(failure)* | `10,000` | `7,884 / 2,116` | `7,882 / 1,190` (`15.10%`) | `7,882` of received (`100.0%`) | `21.58 msg/s` delivered | `50,909.65 / 52,195.53 / 52,217.33 ms` | `49.27%` |

### Key Observations
- **Delivery vs. Persistence**: `chat_service` inserts each message into MongoDB (`await new_message.insert()`) before attempting WebSocket delivery. Under the `10,000`-user stress failure, only `15.10%` of messages were delivered over WebSockets, while `100%` of the `7,882` messages received by `chat_service` were persisted to MongoDB (verified directly via `db.messages.countDocuments()`).
- **10,000-User Breaking Point**: Single-worker `api_gateway` (`~15,768` concurrent client + upstream sockets) hit `101.27%` CPU and `1.128 GiB` RAM, `chat_service` hit `697.6 MiB` RAM, `2,116` handshakes failed (`TimeoutError` / `HTTP 403`), and Prometheus scrapes timed out (`up = 0`) until load ended.

---

## 2. HTTP Endpoint Load (`127.0.0.1:8000`)

Weighted mix across `25`, `50`, and `100` concurrent workers (`30s` each; `0.0%` error rate across all three levels):
- `25` workers: **`37.91 RPS`** (`1,268` requests, P50 `173.20 ms`, P95 `3,056.33 ms`)
- `50` workers: **`42.09 RPS`** peak (`1,479` requests, P50 `190.77 ms`, P95 `4,974.64 ms`)
- `100` workers: **`38.39 RPS`** (`1,250` requests, P50 `934.83 ms`, P95 `10,226.07 ms`)

**HTTP Bottleneck**: Synchronous `bcrypt` verification in `POST /auth/login` (`~213–241 ms` per request) blocks `auth_service`'s single `asyncio` event loop, capping logins at `~4.07–4.70 RPS` and delaying concurrent `GET /auth/users/search` calls (`7.9 ms` isolated vs. `2,342–3,670 ms` P50 under mixed login load).

---

## 3. Presence & Resource Recovery

- **Before Redis TTL Fix**: After the `10,000`-user stress test, `7,176` Redis `presence:*` keys remained stuck `"online"` ~6 minutes post-test despite all WebSocket sockets closing (`open_fds`: gateway `18`, chat_service `186`).
- **After Redis TTL (`120s`) & Batch Refresher (`45s`) Fix**:
  - Normal connect/disconnect, two-tab disconnect, and abrupt TCP termination (`transport.abort()`) all cleaned up to `"offline"` with `118–119s` TTL.
  - On `1,000` simultaneous disconnects (`presence_fix_1000`), `566` keys turned `"offline"` immediately while `437` overflowed `redis.asyncio.ConnectionPool(max_connections=100)` (`Too many connections`); after `120s` elapsed, **all `1,003` keys expired automatically (`dbsize: 0`, `presence_online_count: 0`)**.
- **Container Stability**: `0` container restarts across all tests.

---

## 4. Reproducing Benchmarks

```powershell
# 1. Seed isolated load-test users (never triggers Gmail SMTP)
python tests/load/prepare_users.py --count 1000

# 2. Run WebSocket concurrency benchmark
python tests/load/ws_load_test.py --users 1000 --duration 30 --ramp-up 40 --msg-interval 2.0

# 3. Run HTTP endpoint benchmark
python tests/load/http_load_test.py --workers 50 --duration 30
```
