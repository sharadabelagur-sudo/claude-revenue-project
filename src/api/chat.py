"""``POST /api/chat`` router (spec 11 FR-9, spec 13 FR-8.1)."""

import logging

from fastapi import APIRouter, Depends
from starlette.concurrency import run_in_threadpool

from src.api.dependencies import CurrentUser, get_current_user
from src.schemas.chat import ChatRequest, ChatResponse
from src.services.chat import ChatService

chat_router = APIRouter(prefix="/api/chat", tags=["Chat"])
logger = logging.getLogger(__name__)

_service = ChatService()


# Path "" (not "/") so the URL is exactly /api/chat with no 307 redirect.
@chat_router.post("", response_model=ChatResponse, status_code=200)
async def chat(payload: ChatRequest, user: CurrentUser = Depends(get_current_user)):
    # graph.invoke blocks (LLM HTTP calls); keep it off the event loop.
    return await run_in_threadpool(_service.ask, payload.question, user.username, user.user_id)
