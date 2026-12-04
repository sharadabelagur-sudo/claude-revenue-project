"""``POST /api/login`` router (spec 04 FR-2)."""

import logging

from fastapi import APIRouter
from starlette.concurrency import run_in_threadpool

from src.schemas.login import LoginRequest, LoginResponse
from src.services.login import LoginService

login_router = APIRouter(prefix="/api/login", tags=["Login"])
logger = logging.getLogger(__name__)

_service = LoginService()


# Path "" (not "/") so the URL is exactly /api/login with no 307 redirect.
@login_router.post("", response_model=LoginResponse, status_code=200)
async def login(payload: LoginRequest):
    # bcrypt and pymongo block; run them off the event loop (spec NFR-3).
    return await run_in_threadpool(_service.authenticate, payload)
