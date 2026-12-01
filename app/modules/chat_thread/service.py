from uuid import UUID

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph.state import CompiledStateGraph
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.schemas import AdditionalInfo, get_clause_sources
from app.modules.chat.schema import serialize_plan_interrupt
from app.modules.chat_thread.exceptions import ChatThreadNotFoundError
from app.modules.chat_thread.models import ChatThread
from app.modules.chat_thread.repository import ChatThreadRepository
from .schemas import ChatMessageResponse, ChatHistoryResponse


class ChatThreadService:
    """管理会话业务流程和写入事务。"""

    def __init__(self, session: AsyncSession, agent: CompiledStateGraph):
        self.session = session
        self.repository = ChatThreadRepository(session)
        self.agent = agent

    async def add(self, user_id: int, title: str) -> ChatThread:
        # 写事务正常退出时自动提交，出现异常时自动回滚。
        async with self.session.begin():
            thread = ChatThread(user_id=user_id, title=title)
            self.repository.add(thread)
        return thread

    async def list_by_user(self, user_id: int) -> list[ChatThread]:
        return await self.repository.list_by_user(user_id)

    async def rename(self, thread_id: UUID, user_id: int, title: str) -> ChatThread:
        async with self.session.begin():
            thread = await self._require_owned(thread_id, user_id)
            thread.title = title
            # 先执行更新，再读取最新的 updated_at，避免序列化时触发异步查询。
            await self.session.flush()
            await self.session.refresh(thread)
        return thread

    async def delete(self, thread_id: UUID, user_id: int) -> None:
        async with self.session.begin():
            thread = await self._require_owned(thread_id, user_id)
            # 本模块管理的是 chat_threads 表中的会话元数据。
            # 1. 删除会话的所有快照
            await self.agent.checkpointer.adelete_thread(str(thread_id))
            # 2. 删除会话
            await self.repository.delete(thread)

    async def _require_owned(self, thread_id: UUID, user_id: int) -> ChatThread:
        # 按会话 ID 和用户 ID 一起查询，找不到时交给全局异常处理器响应。
        thread = await self.repository.find_owned(thread_id, user_id)
        if thread is None:
            raise ChatThreadNotFoundError
        return thread

    async def get_chat_history(self, user_id: int, thread_id: UUID) -> ChatHistoryResponse:
        await self._require_owned(thread_id, user_id)
        config = {"configurable": {"thread_id": str(thread_id)}}
        state_snapshot = await self.agent.aget_state(config)
        legacy_sources = state_snapshot.values.get("additional_info") or {}
        pending_sources: AdditionalInfo = {}
        messages = []
        for message in state_snapshot.values.get("messages", []):
            pending_sources.update(get_clause_sources(message))
            if isinstance(message, HumanMessage):
                pending_sources.clear()
                if message.text:
                    messages.append(ChatMessageResponse(role="user", content=message.text))
            elif isinstance(message, AIMessage) and message.text:
                sources = legacy_sources.get(message.id) or {}
                if not message.tool_calls:
                    sources = {**sources, **pending_sources}
                    pending_sources.clear()
                messages.append(ChatMessageResponse(
                    role="assistant", content=message.text, additional_info=sources or None,
                ))

        interrupts = state_snapshot.interrupts
        return ChatHistoryResponse(
            thread_id=thread_id,
            messages=messages,
            interrupt=serialize_plan_interrupt(interrupts[0]) if interrupts else None,
        )
