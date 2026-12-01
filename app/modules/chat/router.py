from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Annotated

from sqlalchemy.ext.asyncio import AsyncSession

from fastapi import APIRouter, Depends, Request, Header
from fastapi.sse import EventSourceResponse, ServerSentEvent
from app.infra.database import get_session
from .schema import ChatRequest
from .service import ChatService

router = APIRouter(prefix="/api/v1/chat", tags=["与AI对话接口"])


def get_chat_service(
    request: Request,
    session: AsyncSession = Depends(get_session)
):
    # 1.创建ChatService
    agent = request.app.state.agent
    return ChatService(session, agent)


async def prepare_chat(
    request: ChatRequest,
    user_id: Annotated[int, Header(alias="x-user-id")],
    service: Annotated[ChatService, Depends(get_chat_service)],
) -> AsyncGenerator[ServerSentEvent, None]:
    return await service.prepare_chat(user_id, request)


@router.post("", response_class=EventSourceResponse)
async def chat(
    events: Annotated[AsyncGenerator[ServerSentEvent, None], Depends(prepare_chat)],
) -> AsyncGenerator[ServerSentEvent, None]:
    async with aclosing(events):
        async for event in events:
            yield event
