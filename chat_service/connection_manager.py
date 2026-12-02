import asyncio
import json
from typing import Dict, Set
from fastapi import WebSocket
from redis.asyncio import Redis
from shared.config import settings

PRESENCE_TTL_SECONDS = 120
PRESENCE_REFRESH_INTERVAL_SECONDS = 45


class ConnectionManager:
    def __init__(
        self,
        presence_ttl_seconds: int = PRESENCE_TTL_SECONDS,
        refresh_interval_seconds: int = PRESENCE_REFRESH_INTERVAL_SECONDS,
    ):
        # Maps user_id -> active WebSocket connections (supports multiple tabs safely)
        self.active_connections: Dict[int, Set[WebSocket]] = {}
        self.redis = Redis.from_url(settings.redis_url, decode_responses=True)
        self.presence_ttl_seconds = presence_ttl_seconds
        self.refresh_interval_seconds = refresh_interval_seconds
        self._refresh_task: asyncio.Task | None = None

    async def connect(self, websocket: WebSocket, user_id: int):
        await websocket.accept()
        self.active_connections.setdefault(user_id, set()).add(websocket)
        # Mark user as online in Redis with TTL so stale keys never persist indefinitely
        await self.redis.set(
            f"presence:{user_id}",
            "online",
            ex=self.presence_ttl_seconds,
        )

    async def disconnect(self, user_id: int, websocket: WebSocket | None = None):
        sockets = self.active_connections.get(user_id)
        if sockets:
            if websocket is not None:
                sockets.discard(websocket)
            else:
                sockets.clear()
            if not sockets:
                del self.active_connections[user_id]

        # Only mark offline in Redis if no active tabs remain for this user
        if user_id not in self.active_connections:
            try:
                await self.redis.set(
                    f"presence:{user_id}",
                    "offline",
                    ex=self.presence_ttl_seconds,
                )
            except Exception as e:
                print(f"Error updating Redis presence on disconnect: {e}")

    async def refresh_active_presence(self):
        user_ids = list(self.active_connections.keys())
        if not user_ids:
            return

        batch_size = 500
        for i in range(0, len(user_ids), batch_size):
            batch = [uid for uid in user_ids[i : i + batch_size] if uid in self.active_connections]
            if not batch:
                continue
            try:
                pipe = self.redis.pipeline()
                for uid in batch:
                    pipe.set(f"presence:{uid}", "online", ex=self.presence_ttl_seconds)
                await pipe.execute()

                # Guard against a disconnect that happened while pipeline was awaiting
                for uid in batch:
                    if uid not in self.active_connections:
                        await self.redis.set(
                            f"presence:{uid}",
                            "offline",
                            ex=self.presence_ttl_seconds,
                        )
            except Exception as e:
                print(f"Error refreshing Redis presence TTL: {e}")

    async def _presence_refresh_loop(self):
        while True:
            await asyncio.sleep(self.refresh_interval_seconds)
            await self.refresh_active_presence()

    def start_presence_refresher(self):
        if self._refresh_task is None or self._refresh_task.done():
            self._refresh_task = asyncio.create_task(self._presence_refresh_loop())

    async def stop_presence_refresher(self):
        if self._refresh_task is not None:
            self._refresh_task.cancel()
            await asyncio.gather(self._refresh_task, return_exceptions=True)
            self._refresh_task = None

    async def send_personal_message(self, message: dict, receiver_id: int) -> bool:
        sockets = self.active_connections.get(receiver_id)
        if not sockets:
            return False

        delivered = False
        dead_sockets: list[WebSocket] = []
        payload = json.dumps(message)
        for websocket in list(sockets):
            try:
                await websocket.send_text(payload)
                delivered = True
            except Exception as e:
                print(f"Error sending message locally: {e}")
                dead_sockets.append(websocket)

        for dead in dead_sockets:
            await self.disconnect(receiver_id, dead)

        return delivered

    async def is_user_online(self, user_id: int) -> bool:
        if user_id in self.active_connections:
            return True
        status = await self.redis.get(f"presence:{user_id}")
        return status == "online"

manager = ConnectionManager()
