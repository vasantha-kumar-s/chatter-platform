from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from chat_service.main import app as chat_app
from shared.auth.jwt import create_access_token


def test_chat_endpoints_reject_unauthenticated_requests():
    client = TestClient(chat_app)
    assert client.get("/chat/history/2").status_code == 401
    assert client.get("/chat/conversations").status_code == 401
    assert client.get("/chat/presence/2").status_code == 401


def test_chat_history_uses_authenticated_jwt_user_not_query_param():
    """
    Verifies IDOR fix: even if an attacker passes ?current_user_id=99,
    the backend queries MongoDB strictly using the JWT identity (user 1).
    """
    token_user_1 = create_access_token({"sub": "1", "email": "alice@example.com"})
    captured_filters = []

    fake_message = SimpleNamespace(
        id="msg-1",
        sender_id=1,
        receiver_id=2,
        content="Hello Bob",
        message_type="text",
        file_url=None,
        timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )

    class FakeCursor:
        def sort(self, *_args, **_kwargs):
            return self

        async def to_list(self):
            return [fake_message]

    def fake_find(query_filter):
        captured_filters.append(query_filter)
        return FakeCursor()

    with patch("chat_service.routes.Message.find", side_effect=fake_find):
        client = TestClient(chat_app)
        res = client.get(
            "/chat/history/2?current_user_id=99",
            headers={"Authorization": f"Bearer {token_user_1}"},
        )

    assert res.status_code == 200
    assert len(res.json()) == 1
    assert res.json()[0]["content"] == "Hello Bob"
    assert captured_filters == [
        {
            "$or": [
                {"sender_id": 2, "receiver_id": 1},
                {"sender_id": 1, "receiver_id": 2},
            ]
        }
    ]


def test_conversations_only_queries_authenticated_user_partners():
    token_user_5 = create_access_token({"sub": "5", "email": "eve@example.com"})
    captured_filters = []

    fake_msgs = [
        SimpleNamespace(sender_id=5, receiver_id=8),
        SimpleNamespace(sender_id=12, receiver_id=5),
    ]

    class FakeCursor:
        async def to_list(self):
            return fake_msgs

    def fake_find(query_filter):
        captured_filters.append(query_filter)
        return FakeCursor()

    with patch("chat_service.routes.Message.find", side_effect=fake_find):
        client = TestClient(chat_app)
        res = client.get(
            "/chat/conversations?current_user_id=1",
            headers={"Authorization": f"Bearer {token_user_5}"},
        )

    assert res.status_code == 200
    assert set(res.json()) == {8, 12}
    assert captured_filters == [{"$or": [{"sender_id": 5}, {"receiver_id": 5}]}]
