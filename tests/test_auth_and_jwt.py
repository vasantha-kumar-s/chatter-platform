from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from auth_service.main import app as auth_app
from auth_service.utils import generate_otp, get_password_hash, verify_password
from shared.auth.jwt import create_access_token, decode_access_token
from shared.database.postgres import get_db_session


def test_jwt_create_and_decode_valid_and_expired():
    token = create_access_token({"sub": "42", "email": "alice@example.com"})
    payload = decode_access_token(token)
    assert payload is not None
    assert payload["sub"] == "42"
    assert payload["email"] == "alice@example.com"

    expired = create_access_token({"sub": "42"}, expires_delta=timedelta(minutes=-1))
    assert decode_access_token(expired) is None
    assert decode_access_token("not-a-jwt") is None


def test_password_hashing_and_otp_generation():
    hashed = get_password_hash("StrongPass123!")
    assert hashed != "StrongPass123!"
    assert verify_password("StrongPass123!", hashed) is True
    assert verify_password("WrongPass", hashed) is False

    otp = generate_otp()
    assert len(otp) == 6
    assert otp.isdigit()
    assert 100000 <= int(otp) <= 999999


def test_protected_user_search_and_batch_require_jwt():
    client = TestClient(auth_app)
    assert client.get("/auth/users/search?email=alice").status_code == 401
    assert client.post("/auth/users/batch", json={"user_ids": [1, 2]}).status_code == 401


def test_login_and_authenticated_user_search():
    hashed = get_password_hash("secret123")
    fake_user = SimpleNamespace(
        id=1,
        email="alice@example.com",
        hashed_password=hashed,
        is_verified=True,
    )
    other_user = SimpleNamespace(id=2, email="bob@example.com", is_verified=True)

    session = AsyncMock()
    result_login = MagicMock()
    result_login.scalars.return_value.first.return_value = fake_user

    result_search = MagicMock()
    result_search.scalars.return_value.all.return_value = [other_user]

    session.execute = AsyncMock(side_effect=[result_login, result_search])

    async def override_db():
        yield session

    auth_app.dependency_overrides[get_db_session] = override_db
    try:
        client = TestClient(auth_app)
        login_res = client.post(
            "/auth/login",
            json={"email": "alice@example.com", "password": "secret123"},
        )
        assert login_res.status_code == 200
        token = login_res.json()["access_token"]

        search_res = client.get(
            "/auth/users/search?email=bob",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert search_res.status_code == 200
        assert search_res.json() == [{"id": 2, "email": "bob@example.com", "is_verified": True}]
    finally:
        auth_app.dependency_overrides.clear()


def test_signup_stores_otp_and_emits_kafka_event():
    async def override_db():
        session = AsyncMock()
        result = MagicMock()
        result.scalars.return_value.first.return_value = None
        session.execute = AsyncMock(return_value=result)
        session.add = MagicMock()
        session.commit = AsyncMock()
        session.refresh = AsyncMock()
        yield session

    auth_app.dependency_overrides[get_db_session] = override_db
    try:
        with (
            patch("auth_service.routes.utils.store_otp", new_callable=AsyncMock) as mock_store_otp,
            patch("auth_service.routes.send_message", new_callable=AsyncMock) as mock_kafka,
        ):
            client = TestClient(auth_app)
            res = client.post(
                "/auth/signup",
                json={"email": "new@example.com", "password": "password123"},
            )
            assert res.status_code == 200
            mock_store_otp.assert_awaited_once()
            mock_kafka.assert_awaited_once()
            topic, payload = mock_kafka.call_args[0]
            assert topic == "otp_requested"
            assert payload["email"] == "new@example.com"
            assert len(payload["otp"]) == 6
    finally:
        auth_app.dependency_overrides.clear()
