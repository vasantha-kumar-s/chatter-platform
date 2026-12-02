# Architecture & Observability

Chatter is a multi-service real-time chat application built with a Next.js frontend and five Python/FastAPI backend services coordinated through Docker Compose.

## High-Level Topology

```text
Browser (Next.js 16 / React 19 / Redux Toolkit :3000)
   │
   ├── HTTP (Axios + Bearer JWT) ──► API Gateway (:8000)
   └── WebSocket (?token=JWT)    ──►   ├── /api/v1/auth/*  ──► auth_service (:8001) ──► PostgreSQL (:5432)
                                       │                                            ├── Redis (:6379) [OTP TTL]
                                       │                                            └── Kafka (:9092) [otp_requested]
                                       │
                                       ├── /api/v1/chat/*  ──► chat_service (:8002) ──► MongoDB (:27017) [messages]
                                       │                                            ├── Redis (:6379) [presence TTL]
                                       │                                            └── Kafka (:9092) [message_sent]
                                       │
                                       └── /api/v1/files/* ──► file_service (:8003) ──► Supabase Storage

notification_service (headless worker) ◄── Kafka [otp_requested] ──► SMTP Server (Gmail)

Prometheus (:9090) ──scrapes /metrics──► api_gateway, auth_service, chat_service, file_service
Grafana (:3001)    ──queries──► Prometheus (:9090)
```

## Service Responsibilities

1. **API Gateway (`api_gateway/`, port `8000`)**
   - Central HTTP and WebSocket reverse proxy for the frontend.
   - Strips `/api/v1` and forwards requests to `auth_service`, `chat_service`, and `file_service` over the Docker network.
   - Configures CORS for `http://localhost:3000`, manages a `lifespan`-scoped `httpx.AsyncClient` (`30s` timeout), filters hop-by-hop response headers, and awaits pending WS task cancellation on disconnect.
2. **Auth Service (`auth_service/`, port `8001`)**
   - Manages `users` and `profiles` tables in PostgreSQL via async SQLAlchemy.
   - Hashes passwords with bcrypt (`passlib`), generates 6-digit OTPs (`secrets.randbelow`), stores OTPs in Redis (`300s` TTL), and publishes `otp_requested` events to Kafka.
   - Issues HS256 JWTs on login and exposes JWT-protected user search and batch lookup endpoints.
3. **Chat Service (`chat_service/`, port `8002`)**
   - Authenticates WebSocket connections via JWT query token and supports multiple open tabs per user (`Dict[int, Set[WebSocket]]` in `ConnectionManager`).
   - Persists 1-to-1 text and attachment messages in MongoDB via Beanie ODM before attempting WebSocket delivery.
   - Tracks Redis online/offline presence (`presence:{user_id}`) with a `120s` TTL and a single background batch refresher (`45s` interval) in `lifespan`.
   - Exposes JWT-protected history, conversation partner, and presence endpoints.
4. **File Service (`file_service/`, port `8003`)**
   - JWT-protected multipart upload endpoint validating file size (`<= 10 MB`), extension, and MIME type before offloading uploads to Supabase Storage via `asyncio.to_thread`.
5. **Notification Service (`notification_service/`, headless)**
   - Background Kafka consumer (`group_id="notification_group"`) with startup connection retries, listening to `otp_requested` and sending HTML verification emails via SMTP offloaded with `asyncio.to_thread`.

---

## Observability & Infrastructure Inspection

### Prometheus & Grafana
Prometheus ([../prometheus/prometheus.yml](../prometheus/prometheus.yml)) scrapes `/metrics` from `api_gateway:8000`, `auth_service:8001`, `chat_service:8002`, and `file_service:8003`. Redis, Kafka, PostgreSQL, MongoDB, and `notification_service` do not export Prometheus metrics and are inspected via container CLIs.

Verified PromQL queries (Prometheus `http://localhost:9090` or Grafana Explore `http://localhost:3001`):
- Service status: `up`
- Resident memory (MB): `process_resident_memory_bytes / 1024 / 1024`
- CPU usage (1m rate): `rate(process_cpu_seconds_total[1m])`
- HTTP request rate: `sum by (job, status) (rate(http_requests_total[1m]))`
- HTTP P95 latency (s): `histogram_quantile(0.95, sum by (le, job) (rate(http_request_duration_seconds_bucket[1m])))`
- Open file descriptors: `process_open_fds`

### Direct Container Inspection Commands

```powershell
# Container health & resources
docker compose ps
docker stats --no-stream

# Redis memory, clients, keys, and presence
docker exec -it chat_redis redis-cli INFO memory
docker exec -it chat_redis redis-cli INFO stats
docker exec -it chat_redis redis-cli DBSIZE
docker exec -it chat_redis redis-cli KEYS "presence:*"

# Kafka topics & consumer lag
docker exec -it chat_kafka kafka-topics --bootstrap-server localhost:9092 --list
docker exec -it chat_kafka kafka-consumer-groups --bootstrap-server localhost:9092 --describe --group notification_group

# PostgreSQL active connections & users
docker exec -it chat_postgres psql -U postgres -d chat_db -c "SELECT state, count(*) FROM pg_stat_activity WHERE datname='chat_db' GROUP BY state;"
docker exec -it chat_postgres psql -U postgres -d chat_db -c "SELECT is_verified, count(*) FROM users GROUP BY is_verified;"

# MongoDB connections & message count
docker exec -it chat_mongo mongosh chat_db --quiet --eval "JSON.stringify({connections: db.serverStatus().connections, messages: db.messages.countDocuments()}, null, 2)"
```

---

## Architectural Limitations

- **Single-instance WebSocket delivery**: `ConnectionManager` keeps WebSocket connections in process memory. `message_sent` is published to Kafka when a receiver is not connected locally, but no consumer routes cross-instance messages yet.
- **No Alembic migrations**: PostgreSQL tables are initialized via `Base.metadata.create_all` on `auth_service` startup.
- **No prebuilt Grafana dashboards**: Grafana connects to Prometheus automatically, while dashboards must be created or imported in the UI.
