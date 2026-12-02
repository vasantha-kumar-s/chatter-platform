from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from chat_service.connection_manager import ConnectionManager
from chat_service.main import app as chat_app
from shared.auth.jwt import create_access_token


def _make_fake_redis():
    redis = MagicMock()
    redis.set = AsyncMock()
    redis.get = AsyncMock(return_value="online")
    pipe = MagicMock()
    pipe.set = MagicMock()
    pipe.execute = AsyncMock()
    redis.pipeline = MagicMock(return_value=pipe)
    return redis


def test_websocket_rejects_invalid_token():
    client = TestClient(chat_app)
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/chat/ws?token=invalid-token"):
            pass
    assert exc_info.value.code == 1008


def test_websocket_message_persistence_delivery_and_disconnect_cleanup():
    token_sender = create_access_token({"sub": "1", "email": "alice@example.com"})
    token_receiver = create_access_token({"sub": "2", "email": "bob@example.com"})

    test_manager = ConnectionManager()
    test_manager.redis = _make_fake_redis()

    inserted_docs = []

    class FakeMessage:
        def __init__(self, sender_id, receiver_id, content, message_type="text", file_url=None):
            self.id = "65f000000000000000000001"
            self.sender_id = sender_id
            self.receiver_id = receiver_id
            self.content = content
            self.message_type = message_type
            self.file_url = file_url
            self.timestamp = datetime(2026, 1, 1, tzinfo=timezone.utc)

        async def insert(self):
            inserted_docs.append(self)

    with (
        patch("chat_service.routes.manager", test_manager),
        patch("chat_service.routes.Message", FakeMessage),
        patch("chat_service.routes.send_message", new_callable=AsyncMock) as mock_kafka,
    ):
        client = TestClient(chat_app)
        with (
            client.websocket_connect(f"/chat/ws?token={token_sender}") as ws_sender,
            client.websocket_connect(f"/chat/ws?token={token_receiver}") as ws_receiver,
        ):
            ws_sender.send_json(
                {
                    "receiver_id": 2,
                    "content": "Hi Bob!",
                    "type": "text",
                    "file_url": None,
                }
            )

            sender_echo = ws_sender.receive_json()
            receiver_msg = ws_receiver.receive_json()

            assert len(inserted_docs) == 1
            assert inserted_docs[0].sender_id == 1
            assert inserted_docs[0].receiver_id == 2
            assert inserted_docs[0].content == "Hi Bob!"

            assert sender_echo["content"] == "Hi Bob!"
            assert receiver_msg["content"] == "Hi Bob!"
            assert sender_echo["id"] == receiver_msg["id"]
            mock_kafka.assert_not_awaited()

        # After both sockets close, active_connections must be cleaned up with TTL
        assert 1 not in test_manager.active_connections
        assert 2 not in test_manager.active_connections
        test_manager.redis.set.assert_any_await("presence:1", "online", ex=test_manager.presence_ttl_seconds)
        test_manager.redis.set.assert_any_await("presence:2", "online", ex=test_manager.presence_ttl_seconds)
        test_manager.redis.set.assert_any_await("presence:1", "offline", ex=test_manager.presence_ttl_seconds)
        test_manager.redis.set.assert_any_await("presence:2", "offline", ex=test_manager.presence_ttl_seconds)


def test_websocket_multi_tab_and_presence_refresh():
    token = create_access_token({"sub": "10", "email": "multi@example.com"})
    test_manager = ConnectionManager()
    test_manager.redis = _make_fake_redis()

    with patch("chat_service.routes.manager", test_manager):
        client = TestClient(chat_app)
        with client.websocket_connect(f"/chat/ws?token={token}") as ws_tab1:
            ws_tab2 = client.websocket_connect(f"/chat/ws?token={token}")
            ws_tab2.__enter__()
            assert len(test_manager.active_connections[10]) == 2

            # Close 1st tab: user must remain online (no offline write)
            ws_tab2.__exit__(None, None, None)
            assert len(test_manager.active_connections[10]) == 1
            offline_calls = [
                c for c in test_manager.redis.set.await_args_list if c.args == ("presence:10", "offline")
            ]
            assert offline_calls == []

            # Refresh active presence while tab 1 stays open
            import asyncio
            asyncio.run(test_manager.refresh_active_presence())
            pipe = test_manager.redis.pipeline.return_value
            pipe.set.assert_called_with("presence:10", "online", ex=test_manager.presence_ttl_seconds)
            pipe.execute.assert_awaited()

        # Final tab closed: user marked offline with TTL
        assert 10 not in test_manager.active_connections
        test_manager.redis.set.assert_any_await("presence:10", "offline", ex=test_manager.presence_ttl_seconds)
