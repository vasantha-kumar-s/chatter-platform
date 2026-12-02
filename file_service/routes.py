import asyncio
import uuid
from pathlib import Path
from fastapi import APIRouter, Depends, UploadFile, File, HTTPException, status
from supabase import create_client, Client
from shared.auth.jwt import get_current_user_id
from shared.config import settings

router = APIRouter()

MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB
ALLOWED_MIME_TYPES = {
    "image/jpeg",
    "image/png",
    "image/gif",
    "image/webp",
    "application/pdf",
    "text/plain",
}
ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".pdf", ".txt"}

_supabase_client: Client | None = None


def get_supabase_client() -> Client:
    global _supabase_client
    url = (settings.supabase_url or "").strip()
    key = (settings.supabase_key or "").strip()
    if (
        not url
        or not key
        or "your-project-id" in url
        or "your-supabase" in key
        or not url.startswith("http")
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="File storage (Supabase) is not configured",
        )
    if _supabase_client is None:
        _supabase_client = create_client(url, key)
    return _supabase_client


def _upload_to_supabase(client: Client, filename: str, contents: bytes, content_type: str) -> str:
    client.storage.from_(settings.supabase_bucket).upload(
        path=filename,
        file=contents,
        file_options={"content-type": content_type},
    )
    return client.storage.from_(settings.supabase_bucket).get_public_url(filename)


@router.post("/upload")
async def upload_file(
    file: UploadFile = File(...),
    current_user_id: int = Depends(get_current_user_id),
):
    if not file.filename:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No file provided")

    file_ext = Path(file.filename).suffix.lower()
    if file_ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file extension '{file_ext or 'none'}'. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
        )

    content_type = (file.content_type or "").lower()
    if content_type not in ALLOWED_MIME_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Unsupported file type '{content_type or 'unknown'}'",
        )

    contents = await file.read(MAX_FILE_SIZE_BYTES + 1)
    if len(contents) == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file is empty")
    if len(contents) > MAX_FILE_SIZE_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"File exceeds maximum size of {MAX_FILE_SIZE_BYTES // (1024 * 1024)} MB",
        )

    supabase = get_supabase_client()
    unique_filename = f"{current_user_id}/{uuid.uuid4()}{file_ext}"

    try:
        public_url = await asyncio.to_thread(
            _upload_to_supabase, supabase, unique_filename, contents, content_type
        )
        return {"url": public_url, "filename": unique_filename}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Failed to upload file: {str(e)}")
