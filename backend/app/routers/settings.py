"""Local-only settings that contain secrets."""
import os
import re
import tempfile
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.config import get_settings

router = APIRouter(prefix="/api/settings", tags=["settings"])
_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class GeminiKeyRequest(BaseModel):
    key: str


def _require_local(request: Request) -> None:
    if not request.client or request.client.host not in {"127.0.0.1", "::1", "localhost"}:
        raise HTTPException(status_code=403, detail="This setting can only be changed locally.")
    origin = request.headers.get("origin")
    if origin and origin not in get_settings().cors_origins_list:
        raise HTTPException(status_code=403, detail="This setting can only be changed from this app.")


@router.get("/gemini-key")
async def gemini_key_status(request: Request):
    _require_local(request)
    return {"configured": bool(get_settings().gemini_api_key)}


@router.put("/gemini-key")
async def save_gemini_key(data: GeminiKeyRequest, request: Request):
    _require_local(request)
    if not 20 <= len(data.key) <= 256 or not re.fullmatch(r"[A-Za-z0-9_-]+", data.key):
        raise HTTPException(status_code=422, detail="Gemini API key format is invalid.")
    lines = _ENV_FILE.read_text(encoding="utf-8").splitlines() if _ENV_FILE.exists() else []
    lines = [line for line in lines if not re.match(r"^\s*GEMINI_API_KEY\s*=", line)]
    lines.append(f"GEMINI_API_KEY={data.key}")
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=_ENV_FILE.parent, delete=False) as temp:
            temp_name = temp.name
            temp.write("\n".join(lines) + "\n")
        os.replace(temp_name, _ENV_FILE)
    finally:
        if temp_name and os.path.exists(temp_name):
            os.unlink(temp_name)

    get_settings.cache_clear()
    from app.ai.groq_analyzer import groq_analyzer
    groq_analyzer._settings = get_settings()
    return {"configured": True}
