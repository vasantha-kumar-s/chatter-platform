# Chatter

A Dockerized, multi-service real-time 1-to-1 chat application built with **FastAPI**, **Next.js**, **PostgreSQL**, **MongoDB**, **Redis**, **Apache Kafka**, **WebSockets**, **Supabase Storage**, **Prometheus**, and **Grafana**.

Designed with isolated authentication, chat, file, and notification services behind an API Gateway, featuring verified JWT security, Redis TTL presence management, automated tests, and benchmarked WebSocket concurrency.

---

## UI Screenshots

### Authentication & OTP Verification
| Login | OTP Verification |
|---|---|
| ![Login Screen](docs/screenshots/login.png) | ![OTP Verification Screen](docs/screenshots/otp-verification.png) |

### Real-Time Chat, Presence & Attachments
| User Search Sidebar | Active Conversation | Image Attachment Upload |
|---|---|---|
| ![User Search Sidebar](docs/screenshots/chat-interface.png) | ![Active Conversation](docs/screenshots/conversation.png) | ![Attachment Upload](docs/screenshots/attachment-upload.png) |

---

## Main Features

- **OTP-Verified Registration & JWT Auth**: Bcrypt password hashing, 6-digit `secrets` OTPs with 5-minute Redis TTL, async Kafka-decoupled email delivery via SMTP, and HS256 JWT login.
- **Real-Time 1-to-1 WebSocket Messaging**: Bidirectional WebSocket communication through the API Gateway with MongoDB (`beanie`) persistence, message deduplication, and bounded exponential-backoff reconnection.
- **Multi-Tab Presence Tracking**: Redis-backed online/offline presence (`120s` TTL + `45s` batch refresher) supporting multiple open browser tabs per user.
- **User Search & Conversation History**: JWT-scoped user search, recent conversation list, and chronological message history.
- **Validated File Sharing**: Authenticated multipart uploads (`<= 10 MB`, image/PDF/text allowlists) to Supabase Storage with inline image previews.
- **Telemetry**: Prometheus `/metrics` scraping across all HTTP FastAPI services with a provisioned Grafana datasource.

---

## Architecture Overview

```text
Next.js Frontend (:3000)
   ├── HTTP (Bearer JWT) ──► API Gateway (:8000)
   └── WebSocket (?token) ──►   ├── auth_service (:8001) ──► PostgreSQL, Redis (OTP), Kafka
                                ├── chat_service (:8002) ──► MongoDB, Redis (Presence), Kafka
                                └── file_service (:8003) ──► Supabase Storage

notification_service (headless) ◄── Kafka (otp_requested) ──► Gmail SMTP
Prometheus (:9090) ──► Grafana (:3001)
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for detailed component flows and inspection commands.

---

## Technology Stack

- **Frontend**: Next.js 16, React 19, TypeScript, Redux Toolkit, Axios, Tailwind CSS v4
- **Backend**: Python 3.11, FastAPI, Uvicorn, SQLAlchemy (asyncpg), Beanie (Motor), `aiokafka`, `redis.asyncio`, `httpx`, `websockets`
- **Databases & Messaging**: PostgreSQL 15, MongoDB 6, Redis 7, Apache Kafka + Zookeeper
- **Storage & Monitoring**: Supabase Storage, Prometheus, Grafana, Docker Compose

---

## Services & Responsibilities

| Service | Port | Responsibility |
|---|---|---|
| `api_gateway` | `8000` | Reverse proxy for `/api/v1/auth/*`, `/api/v1/chat/*`, `/api/v1/files/*`, and `/api/v1/chat/ws` |
| `auth_service` | `8001` | Signup, bcrypt hashing, Redis OTPs, `otp_requested` Kafka producer, JWT login, user search |
| `chat_service` | `8002` | Authenticated WebSockets, MongoDB message storage, Redis presence TTL/refresher, history API |
| `file_service` | `8003` | JWT-protected, size/MIME-validated file upload to Supabase Storage |
| `notification_service` | — | Headless Kafka consumer (`notification_group`) delivering OTP emails via SMTP |

See [docs/API_DOCUMENTATION.md](docs/API_DOCUMENTATION.md) for full endpoint schemas and status codes.

---

## Application Workflow

1. **Signup**: User registers → PostgreSQL creates unverified account → Redis stores 6-digit OTP (`300s` TTL) → `auth_service` emits `otp_requested` to Kafka → `notification_service` sends OTP email.
2. **Verify & Login**: User submits OTP → account verified → `POST /api/v1/auth/login` returns an HS256 JWT.
3. **Messaging**: Frontend connects to `ws://localhost:8000/api/v1/chat/ws?token=<JWT>` → incoming messages are persisted to MongoDB first, then delivered to active recipient sockets and echoed to the sender.

---

## Security Improvements Implemented

- Enforced Bearer JWT verification (`get_current_user_id`) on user search, batch lookup, chat history, conversations, presence, and file upload endpoints.
- Eliminated IDOR vulnerabilities on `/chat/history/{user_id}` and `/chat/conversations` by removing the `current_user_id` query parameter and reading identity strictly from the verified JWT.
- Secured `/files/upload` with JWT auth, `10 MB` size limit (`413`), extension/MIME allowlists (`400`/`415`), and lazy Supabase initialization (`503` when unconfigured).
- Replaced `random.randint` OTP generation with `secrets.randbelow`.
- Fixed WebSocket disconnect/presence leaks with `finally` cleanup, multi-tab connection sets, `120s` Redis TTL + `45s` batch refresher, and gateway task teardown awaits.

See [docs/SECURITY.md](docs/SECURITY.md) for the full security audit and remaining findings.

---

## Performance Benchmarks

Measured locally on a single Windows 11 development machine (`Intel i5-12500H`, `15.69 GB` RAM, Docker WSL2 `7.602 GiB` limit, single Uvicorn worker per service):

| Test Scenario | Connections (Ok / Fail) | Delivery % | Persistence % | Throughput | P50 / P95 Latency |
|---|---|---:|---:|---:|---:|
| **100 Users — 10m Sustained** | `100 / 0` | `100.0%` (`58,760`) | `100.0%` | `97.68 msg/s` | `15.33 / 54.39 ms` |
| **500 Users — 30s Burst** | `500 / 0` | `100.0%` (`11,450`) | `100.0%` | `361.03 msg/s` | `28.50 / 250.74 ms` |
| **1,000 Users — 30s Final** | `1,000 / 0` | `100.0%` (`11,500`) | `100.0%` | `361.56 msg/s` | `54.33 / 587.27 ms` |
| **10,000 Users — Stress Limit** | `7,884 / 2,116` | `15.10%` (`1,190/7,882`) | `100.0%` of received | `21.58 msg/s` delivered | `50.9s / 52.2s` |

- **Peak HTTP Mix (`50` workers)**: `42.09 RPS` (`0.0%` errors); `POST /auth/login` is bottlenecked at `~4.7 RPS` by synchronous `bcrypt` on `auth_service`.
- These are local single-node Docker benchmarks, not production capacity guarantees. See [docs/PERFORMANCE.md](docs/PERFORMANCE.md) and [benchmark-results/README.md](benchmark-results/README.md) for raw evidence.

---

## Local Setup & Environment Variables

1. **Create `.env` from template**:
   ```powershell
   Copy-Item .env.example .env
   ```
   Set `JWT_SECRET_KEY` (required). `SMTP_*` (Gmail App Password) and `SUPABASE_*` (Storage URL/key/bucket) are optional and fail gracefully when omitted.
2. **Start backend infrastructure (12 containers)**:
   ```powershell
   docker compose up -d --build
   ```
3. **Start frontend**:
   ```powershell
   cd frontend
   npm install
   npm run dev
   ```
4. **Access**: App `http://localhost:3000` | Gateway Health `http://localhost:8000/health` | Prometheus `http://localhost:9090` | Grafana `http://localhost:3001` (`admin` / `admin`).

See [docs/SETUP_GUIDE.md](docs/SETUP_GUIDE.md) and [.env.example](.env.example) for full setup details.

---

## Running Tests

```powershell
# Backend unit, security, upload & WebSocket tests
pytest -v

# Frontend typecheck, lint & production build
cd frontend
npx tsc --noEmit
npm run lint
npm run build
```

---

## Known Limitations & Future Improvements

- **Single-node WebSocket routing**: `ConnectionManager` stores sockets in process memory; `message_sent` Kafka events do not yet fan out across multiple `chat_service` replicas.
- **Synchronous `bcrypt` on `auth_service`**: Offloading password hashing/verification via `asyncio.to_thread` is needed to lift login throughput above `~4.7 RPS`.
- **Unbounded history/conversations queries & missing rate limits**: Pagination for `/chat/history/{user_id}`, MongoDB `$group` aggregation for `/conversations`, auth rate limiting, and `/auth/resend-otp` are not yet implemented.
- **No Alembic migrations or prebuilt Grafana dashboards**: Schema uses `create_all`, and Grafana provisions only the Prometheus datasource.
