# Security Controls & Technical Audit

This document summarizes the security improvements implemented on top of the baseline codebase and the remaining architectural findings identified during code inspection and load testing.

---

## 1. Security Fixes Implemented

- **Consistent Bearer JWT Authentication ([../shared/auth/jwt.py](../shared/auth/jwt.py))**:
  - Added `HTTPBearer` dependency `get_current_user_id` validating HS256 signatures, `exp` claims, and integer `sub` extraction.
  - Applied `Depends(get_current_user_id)` across `/auth/users/search`, `/auth/users/batch`, `/chat/history/{user_id}`, `/chat/conversations`, `/chat/presence/{user_id}`, and `/files/upload`.
- **IDOR Prevention ([../chat_service/routes.py](../chat_service/routes.py))**:
  - Removed the spoofable `?current_user_id=` query parameter from `GET /chat/history/{user_id}` and `GET /chat/conversations`; user identity is derived solely from the verified JWT.
- **File Upload Validation & Lazy Client Initialization ([../file_service/routes.py](../file_service/routes.py))**:
  - Enforces JWT authentication, `10 MB` max payload (`413`), allowed extensions (`.jpg`, `.jpeg`, `.png`, `.gif`, `.webp`, `.pdf`, `.txt`) (`400`), allowed MIME types (`415`), safe `Path.suffix` parsing, and lazy Supabase client creation (`503` when unconfigured).
- **Cryptographic OTP Generation ([../auth_service/utils.py](../auth_service/utils.py))**:
  - Replaced `random.randint` with `secrets.randbelow(900000) + 100000` (`300s` Redis TTL, deleted upon verification).
- **WebSocket Lifecycle, Multi-Tab Tracking & Redis Presence TTL ([../chat_service/connection_manager.py](../chat_service/connection_manager.py), [../api_gateway/main.py](../api_gateway/main.py))**:
  - Supports multiple open tabs per user (`Dict[int, Set[WebSocket]]`), handles `json.JSONDecodeError` without dropping sockets, and guarantees cleanup in `finally`.
  - Sets `ex=120` TTL on `presence:{user_id}` refreshed every `45s` by a single background batch loop so stale online keys expire automatically even after abrupt network drops.

---

## 2. Remaining Audit Findings (Open Limitations)

### High
1. **Synchronous `bcrypt` Event-Loop Blocking (`auth_service`)**: `verify_password` and `get_password_hash` run synchronously on `auth_service`'s single `asyncio` event loop (~`213–241 ms` per verify), capping `POST /auth/login` at ~`4.7 RPS` and queueing concurrent `/auth/users/search` requests. Offloading via `asyncio.to_thread` is the direct fix.
2. **Single-Instance WebSocket Delivery (`chat_service`)**: `ConnectionManager.active_connections` is process-local. `message_sent` events emitted to Kafka when a receiver is offline locally do not yet have a cross-instance delivery consumer.
3. **Unbounded MongoDB Queries (`chat_service`)**: `/chat/history/{user_id}` returns full conversation history without pagination, and `/chat/conversations` loads a user's messages in Python rather than using a MongoDB `$group` aggregation.
4. **No Rate Limiting or OTP Lockout (`auth_service`)**: `/signup`, `/login`, and `/verify-otp` lack request rate limiting and failed-OTP attempt limits.

### Medium & Low
5. **Redis `ConnectionPool(max_connections=100)` Burst Overflow**: Under `1,000` simultaneous disconnect calls in the same millisecond, `437` instant Redis `SET` writes hit `Too many connections` (self-healed within `120s` via the presence TTL).
6. **WebSocket JWT in Query String**: `?token=<JWT>` appears in Uvicorn access logs (`ws_load` / browser WS limitation without short-lived tickets or subprotocol headers).
7. **No Alembic Migrations or `Profile` Foreign Key**: Tables are created via `Base.metadata.create_all`; `Profile` endpoints are unimplemented.
8. **Kafka Auto-Commit / No DLQ (`notification_service`)**: Failed SMTP deliveries are logged without retry or dead-letter routing.
9. **Host-Exposed Internal Ports**: `8001`–`8003` are mapped directly on `localhost` for Swagger inspection alongside Gateway `:8000`.
10. **Buffered `notification_service` Stdout & Missing `/auth/resend-otp`**: Expired OTPs cannot be re-requested via API.
