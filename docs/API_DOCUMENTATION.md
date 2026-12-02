# API Documentation

All client traffic goes through the **API Gateway** at `http://localhost:8000`.

Direct service ports (`8001`, `8002`, `8003`) are mapped in `docker-compose.yml` for per-service Swagger UI (`/docs`) and Prometheus scraping (`/metrics`).

---

## Authentication Header

Protected endpoints require a Bearer JWT obtained from `POST /api/v1/auth/login`:

```http
Authorization: Bearer <access_token>
```

---

## 1. Auth Endpoints (`/api/v1/auth/*` → `auth_service:8001`)

### `POST /api/v1/auth/signup`
Register a new user, store a 5-minute OTP in Redis, and publish an `otp_requested` Kafka event.
- **Auth**: Public
- **Request Body**:
  ```json
  {
    "email": "alice@example.com",
    "password": "StrongPassword123"
  }
  ```
- **Response `200 OK`**:
  ```json
  {
    "message": "User created. OTP sent to email."
  }
  ```
- **Status Codes**: `200`, `400` (email already registered), `422` (validation error)

### `POST /api/v1/auth/verify-otp`
Verify the 6-digit OTP stored in Redis, mark user verified, and initialize an empty profile row.
- **Auth**: Public
- **Request Body**:
  ```json
  {
    "email": "alice@example.com",
    "otp": "123456"
  }
  ```
- **Response `200 OK`**:
  ```json
  {
    "message": "Email verified successfully."
  }
  ```
- **Status Codes**: `200`, `400` (invalid or expired OTP), `404` (user not found), `422`

### `POST /api/v1/auth/login`
Authenticate a verified user and return an HS256 JWT.
- **Auth**: Public
- **Request Body**:
  ```json
  {
    "email": "alice@example.com",
    "password": "StrongPassword123"
  }
  ```
- **Response `200 OK`**:
  ```json
  {
    "access_token": "<jwt>",
    "token_type": "bearer"
  }
  ```
- **Status Codes**: `200`, `401` (invalid credentials), `403` (email not verified), `422`

### `GET /api/v1/auth/users/search?email=<query>`
Case-insensitive search for users by email (excludes the authenticated caller).
- **Auth**: Bearer JWT required
- **Query Params**: `email` (string, required)
- **Response `200 OK`**:
  ```json
  [
    {
      "id": 2,
      "email": "bob@example.com",
      "is_verified": true
    }
  ]
  ```
- **Status Codes**: `200`, `401`, `422`

### `POST /api/v1/auth/users/batch`
Fetch user objects by ID list (used to resolve conversation partner emails).
- **Auth**: Bearer JWT required
- **Request Body**:
  ```json
  {
    "user_ids": [2, 3]
  }
  ```
- **Response `200 OK`**:
  ```json
  [
    {
      "id": 2,
      "email": "bob@example.com",
      "is_verified": true
    }
  ]
  ```
- **Status Codes**: `200`, `401`, `422`

---

## 2. Chat Endpoints (`/api/v1/chat/*` → `chat_service:8002`)

### `GET /api/v1/chat/history/{user_id}`
Fetch chronological 1-to-1 message history between the **authenticated JWT user** and `user_id`.
- **Auth**: Bearer JWT required
- **Path Params**: `user_id` (int)
- **Response `200 OK`**:
  ```json
  [
    {
      "id": "65f000000000000000000001",
      "sender_id": 1,
      "receiver_id": 2,
      "content": "Hello!",
      "type": "text",
      "file_url": null,
      "timestamp": "2026-01-01 12:00:00+00:00"
    }
  ]
  ```
- **Status Codes**: `200`, `401`, `422`

### `GET /api/v1/chat/conversations`
Return distinct user IDs that the **authenticated JWT user** has exchanged messages with.
- **Auth**: Bearer JWT required
- **Response `200 OK`**:
  ```json
  [2, 3]
  ```
- **Status Codes**: `200`, `401`

### `GET /api/v1/chat/presence/{user_id}`
Check online/offline presence stored in Redis for `user_id`.
- **Auth**: Bearer JWT required
- **Response `200 OK`**:
  ```json
  {
    "user_id": 2,
    "status": "online"
  }
  ```
- **Status Codes**: `200`, `401`, `422`

### `WS ws://localhost:8000/api/v1/chat/ws?token=<access_token>`
Real-time bidirectional messaging WebSocket.
- **Auth**: Valid JWT passed in the `token` query parameter (rejected with WebSocket close code `1008` if invalid).
- **Client → Server JSON Frame**:
  ```json
  {
    "receiver_id": 2,
    "content": "Hello!",
    "type": "text",
    "file_url": null
  }
  ```
  `type` is `"text"`, `"image"`, or `"file"`.
- **Server → Client JSON Frame** (persisted message broadcast to receiver and echoed to sender):
  ```json
  {
    "id": "65f000000000000000000001",
    "sender_id": 1,
    "receiver_id": 2,
    "content": "Hello!",
    "type": "text",
    "file_url": null,
    "timestamp": "2026-01-01 12:00:00+00:00"
  }
  ```
- **Error Frame** (on invalid JSON payload):
  ```json
  {
    "error": "Invalid JSON format"
  }
  ```

---

## 3. File Upload Endpoint (`/api/v1/files/*` → `file_service:8003`)

### `POST /api/v1/files/upload`
Upload an image or document (`max 10 MB`) to Supabase Storage.
- **Auth**: Bearer JWT required
- **Content-Type**: `multipart/form-data` (field name: `file`)
- **Allowed Extensions**: `.jpg`, `.jpeg`, `.png`, `.gif`, `.webp`, `.pdf`, `.txt`
- **Allowed MIME Types**: `image/jpeg`, `image/png`, `image/gif`, `image/webp`, `application/pdf`, `text/plain`
- **Response `200 OK`**:
  ```json
  {
    "url": "https://<project>.supabase.co/storage/v1/object/public/<bucket>/1/<uuid>.png",
    "filename": "1/<uuid>.png"
  }
  ```
- **Status Codes**: `200`, `400` (missing/empty/invalid extension), `401`, `413` (>10 MB), `415` (unsupported MIME), `502` (upstream upload error), `503` (Supabase not configured)

---

## 4. Health, Docs & Metrics

- **Gateway Health**: `GET http://localhost:8000/health` → `{"status": "gateway is running"}`
- **Service Health (direct)**: `GET http://localhost:8001/health`, `8002/health`, `8003/health` → `{"status": "ok"}`
- **Swagger / OpenAPI (direct per service)**: `http://localhost:8000/docs`, `8001/docs`, `8002/docs`, `8003/docs`
- **Prometheus Metrics**: `GET /metrics` on ports `8000`, `8001`, `8002`, `8003`
