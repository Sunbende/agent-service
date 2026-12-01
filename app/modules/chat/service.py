from collections.abc import AsyncGenerator
from uuid import UUID

from fastapi.sse import ServerSentEvent
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph.state import CompiledStateGraph
from langgraph.stream import CustomTransformer
from langgraph.types import Command
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.schemas import AdditionalInfo, get_clause_sources
from app.agents.tools import InsuranceAgentContext
from app.core.exceptions import ApplicationError
from app.modules.chat.schema import ChatRequest, serialize_plan_interrupt
from app.modules.chat_thread.exceptions import ChatThreadNotFoundError
from app.modules.chat_thread.repository import ChatThreadRepository


class ChatDecisionConflictError(ApplicationError):
    status_code = 409
    code = "CHAT_DECISION_CONFLICT"
    message = "会话的待确认操作已变更，请刷新后重试"


class ChatService:
    def __init__(self, session: AsyncSession, agent: CompiledStateGraph):
        self.repository = ChatThreadRepository(session)
        self.agent = agent

    async def prepare_chat(
        self, user_id: int, request: ChatRequest
    ) -> AsyncGenerator[ServerSentEvent, None]:
        if not await self.repository.find_owned(request.thread_id, user_id):
            raise ChatThreadNotFoundError()

        config = {"configurable": {"thread_id": str(request.thread_id)}}
        pending = (await self.agent.aget_state(config)).interrupts
        agent_input: dict[str, list[HumanMessage]] | Command
        if request.message is not None:
            if pending:
                raise ChatDecisionConflictError()
            agent_input = {"messages": [HumanMessage(content=request.message)]}
        else:
            decision = request.decision
            assert decision is not None
            if decision.interrupt_id is None and len(pending) == 1:
                selected = pending[0]
            else:
                selected = next((item for item in pending if item.id == decision.interrupt_id), None)
            if selected is None:
                raise ChatDecisionConflictError()
            agent_input = Command(resume={selected.id: decision.model_dump(exclude={"interrupt_id"})})

        return self.chat_stream(user_id, request.thread_id, agent_input)

    async def chat_stream(
        self, user_id: int, thread_id: UUID, agent_input: dict[str, list[HumanMessage]] | Command
    ) -> AsyncGenerator[ServerSentEvent, None]:
        config = {"configurable": {"thread_id": str(thread_id)}}
        stream = await self.agent.astream_events(
            agent_input,
            config,
            context=InsuranceAgentContext(user_id=user_id),
            version="v3",
            transformers=[CustomTransformer],
        )
        sent_source_ids: set[str] = set()
        async with stream:
            async for event in stream:
                method = event["method"]
                data = event["params"]["data"]
                if method == "messages":
                    message = data[0]
                    text = ""
                    if isinstance(message, AIMessage):
                        text = message.text
                    elif isinstance(message, dict):
                        text = (message.get("delta") or {}).get("text")
                    if text:
                        yield ServerSentEvent(data=text, event="message")
                elif method == "custom" and isinstance(data, dict) and data.get("type") == "additional_info":
                    sources = {
                        key: source for key, source in data["data"].items() if key not in sent_source_ids
                    }
                    if sources:
                        sent_source_ids.update(sources)
                        yield ServerSentEvent(data=sources, event="additional_info")

            # interrupts() 会驱动图继续运行，须等文本流消费完成后再读取。
            interrupts = await stream.interrupts()
            if interrupts:
                yield ServerSentEvent(data=serialize_plan_interrupt(interrupts[0]), event="interrupt")
            elif isinstance(agent_input, Command):
                # 恢复后把暂停前工具调用的引用附到本次收到的回复。
                output = await stream.output()
                sources: AdditionalInfo = {}
                for message in reversed((output or {}).get("messages", [])):
                    if isinstance(message, HumanMessage):
                        break
                    sources.update(get_clause_sources(message))
                sources = {key: source for key, source in sources.items() if key not in sent_source_ids}
                if sources:
                    yield ServerSentEvent(data=sources, event="additional_info")

        yield ServerSentEvent(data="[DONE]", event="done")
