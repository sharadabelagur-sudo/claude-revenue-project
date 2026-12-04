"""``POST /api/upload`` router (spec 06 FR-2). See ``upload_spec.md`` next to this file."""

import logging

from fastapi import APIRouter, Depends
from starlette.concurrency import run_in_threadpool

from src.api.dependencies import SizeLimitedRoute, get_current_user_id
from src.schemas.upload import UploadRequest, UploadResponse
from src.services.upload import UploadService

# SizeLimitedRoute checks Content-Length before the body is read (FR-2.3).
upload_router = APIRouter(prefix="/api/upload", tags=["Upload"], route_class=SizeLimitedRoute)
logger = logging.getLogger(__name__)

_service = UploadService()


# Path "" (not "/") so the URL is exactly /api/upload with no 307 redirect.
@upload_router.post("", response_model=UploadResponse, status_code=200, response_model_exclude_none=True)
async def upload(payload: UploadRequest, user_id: str = Depends(get_current_user_id)):
    # Base64 decoding, parsing and pymongo all block; run them off the event loop (NFR-2).
    return await run_in_threadpool(_service.upload_files, payload, user_id)
