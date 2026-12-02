# Local Setup Guide (Windows & Docker Desktop)

Run **Chatter** locally using **Docker Desktop** (for all backend services, databases, Kafka, Prometheus, and Grafana) and **Node.js** (for the Next.js frontend).

---

## 1. Prerequisites

1. **Docker Desktop** (with WSL 2 backend enabled on Windows) running before executing Compose commands.
   - PostgreSQL, MongoDB, Redis, Kafka, and Zookeeper run inside Docker containers and do not need separate local installations.
2. **Node.js 20+** and **npm** (for the frontend UI on port `3000`).
3. **Python 3.11** (optional — only needed to run `pytest` or load tests outside Docker).

---

## 2. Mandatory vs. Optional Configuration

### Mandatory
- **`JWT_SECRET_KEY`** in `.env` (a random string of 32+ characters).

### Optional External Integrations
The core application boots and supports real-time chat without external credentials:

1. **Gmail SMTP (`SMTP_USER`, `SMTP_PASSWORD`, `SENDER_EMAIL`)**:
   - Required only to deliver OTP verification emails to an inbox.
   - When empty, `notification_service` logs a notice and skips SMTP delivery; you can read the OTP directly from Redis (see Step 6).
   - **Gmail setup**: Enable 2-Step Verification on your Google Account, create an **App Password**, and set `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`, `SMTP_USER`, `SENDER_EMAIL`, and `SMTP_PASSWORD`.
2. **Supabase Storage (`SUPABASE_URL`, `SUPABASE_KEY`, `SUPABASE_BUCKET`)**:
   - Required only for image/document uploads.
   - When empty, `file_service` remains healthy and returns `503 File storage (Supabase) is not configured` on upload requests.
   - **Supabase setup**: Create a storage bucket (e.g., `chat-files`), mark **Public bucket** **ON** if using `get_public_url()` links, and add Storage policies allowing `INSERT` and `SELECT` (or use a backend-only `service_role` key in `SUPABASE_KEY`).

No paid API keys or local LLMs are required.

---

## 3. Environment Setup

From the repository root:

```powershell
Copy-Item .env.example .env
```

Edit `.env` to set `JWT_SECRET_KEY` (and optional `SMTP_*` / `SUPABASE_*` values).

Optionally create `frontend\.env.local`:

```env
NEXT_PUBLIC_API_URL=http://localhost:8000/api/v1
NEXT_PUBLIC_WEBSOCKET_URL=ws://localhost:8000/api/v1/chat/ws
```
*(The frontend defaults to these URLs if `frontend\.env.local` is omitted.)*

---

## 4. Start the Backend Stack

```powershell
docker compose up -d --build
docker compose ps
Invoke-RestMethod http://localhost:8000/health
```

Wait until `postgres`, `mongo`, `redis`, `kafka`, and the FastAPI services show `healthy`.

---

## 5. Start the Frontend

In a second terminal:

```powershell
cd frontend
npm install
npm run dev
```

Open **http://localhost:3000**.

---

## 6. Creating Users (With or Without SMTP)

1. Click **Sign Up** on `http://localhost:3000` with an email and password.
2. Check your email inbox if Gmail SMTP is configured, or read the 6-digit OTP directly from Redis:
   ```powershell
   docker exec -it chat_redis redis-cli GET "otp:user@example.com"
   ```
3. Enter the OTP under **Secure Code** and click **Verify & Enter**.
4. Open a second browser or Incognito window and sign up a second account to test live two-user messaging.

---

## 7. Management & Reset Commands

```powershell
# Follow service logs
docker compose logs -f api_gateway auth_service chat_service notification_service

# Stop containers (preserve database volumes)
docker compose down

# Stop containers and wipe PostgreSQL / MongoDB volumes
docker compose down -v
```

*(Note: After editing `.env`, run `docker compose up -d` so containers recreate with the updated environment variables.)*
