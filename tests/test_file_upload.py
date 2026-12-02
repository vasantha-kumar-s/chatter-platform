from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from file_service.main import app as file_app
from file_service.routes import MAX_FILE_SIZE_BYTES
import file_service.routes as file_routes
from shared.auth.jwt import create_access_token


def test_file_upload_requires_jwt():
    client = TestClient(file_app)
    res = client.post(
        "/files/upload",
        files={"file": ("hello.txt", b"hello world", "text/plain")},
    )
    assert res.status_code == 401


def test_file_upload_rejects_disallowed_extension_and_mime_type():
    token = create_access_token({"sub": "1", "email": "alice@example.com"})
    client = TestClient(file_app)

    bad_ext = client.post(
        "/files/upload",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("payload.exe", b"MZ...", "application/octet-stream")},
    )
    assert bad_ext.status_code == 400

    bad_mime = client.post(
        "/files/upload",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("script.png", b"alert(1)", "application/javascript")},
    )
    assert bad_mime.status_code == 415


def test_file_upload_rejects_oversized_file():
    token = create_access_token({"sub": "1", "email": "alice@example.com"})
    client = TestClient(file_app)

    oversized = b"a" * (MAX_FILE_SIZE_BYTES + 1)
    res = client.post(
        "/files/upload",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("big.txt", oversized, "text/plain")},
    )
    assert res.status_code == 413


def test_file_upload_fails_gracefully_when_supabase_unconfigured():
    token = create_access_token({"sub": "1", "email": "alice@example.com"})
    client = TestClient(file_app)

    file_routes._supabase_client = None
    with (
        patch.object(file_routes.settings, "supabase_url", ""),
        patch.object(file_routes.settings, "supabase_key", ""),
    ):
        res = client.post(
            "/files/upload",
            headers={"Authorization": f"Bearer {token}"},
            files={"file": ("note.txt", b"hello", "text/plain")},
        )
    assert res.status_code == 503
    assert "not configured" in res.json()["detail"].lower()


def test_file_upload_succeeds_with_valid_file_and_supabase_client():
    token = create_access_token({"sub": "7", "email": "alice@example.com"})
    client = TestClient(file_app)

    fake_bucket = MagicMock()
    fake_bucket.upload.return_value = {"Key": "7/test.png"}
    fake_bucket.get_public_url.return_value = "https://cdn.example.com/chat/7/test.png"

    fake_supabase = MagicMock()
    fake_supabase.storage.from_.return_value = fake_bucket

    with patch("file_service.routes.get_supabase_client", return_value=fake_supabase):
        res = client.post(
            "/files/upload",
            headers={"Authorization": f"Bearer {token}"},
            files={"file": ("avatar.png", b"\x89PNG\r\n\x1a\n", "image/png")},
        )

    assert res.status_code == 200
    body = res.json()
    assert body["url"] == "https://cdn.example.com/chat/7/test.png"
    assert body["filename"].startswith("7/")
    assert body["filename"].endswith(".png")
