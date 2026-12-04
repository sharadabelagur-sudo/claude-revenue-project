"""``POST /api/signup`` router."""

import logging

from fastapi import APIRouter
from starlette.concurrency import run_in_threadpool

from src.schemas.signup import SignupRequest, SignupResponse
from src.services.signup import SignupService

signup_router = APIRouter(prefix="/api/signup", tags=["Signup"])
logger = logging.getLogger(__name__)

_service = SignupService()


# Path "" (not "/") so the URL is exactly /api/signup with no 307 redirect.
@signup_router.post("", response_model=SignupResponse, status_code=201)
async def signup(payload: SignupRequest):
    # bcrypt and pymongo block; run them off the event loop (spec NFR-3).
    return await run_in_threadpool(_service.register, payload)
