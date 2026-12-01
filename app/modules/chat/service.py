from langchain_core.messages import HumanMessage, AIMessage
from langgraph.graph.state import CompiledStateGraph
from aiostream import stream as astream
from langgraph.stream import CustomTransformer
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi.sse import ServerSentEvent

from app.agents.schemas import AdditionalInfo
from app.agents.tools import InsuranceAgentContext
from app.modules.chat.schema import ChatRequest
from app.modules.chat_thread.exceptions import ChatThreadNotFoundError
from app.modules.chat_thread.repository import ChatThreadRepository


class ChatService:
    def __init__(self, session: AsyncSession, agent: CompiledStateGraph):
        self.repository = ChatThreadRepository(session)
        self.agent = agent

    async def chat_stream(
        self,
        user_id: int,
        request: ChatRequest,
    ) -> str:
        # 1.校验会话是否属于当前用户
        chat_thread = await self.repository.find_owned(request.thread_id,user_id)
        if not chat_thread:
            raise ChatThreadNotFoundError

        # 2.调用Agent
        # 2.1.准备Agent输入
        _input = {"messages": [HumanMessage(content=request.message)]}
        config = {"configurable": {"thread_id": str(request.thread_id)}}
        context = InsuranceAgentContext(user_id=user_id)

        # 2.2.使用v3协议获取异步事件流
        stream = await self.agent.astream_events(
            _input,
            config,
            context=context,
            version="v3",
            transformers=[CustomTransformer],
        )

        # 2.2.1 记录AIMessage的ID和引用信息
        final_message_id: str | None = None
        additional_info: AdditionalInfo = {}

        async for event in stream:
            method = event['method']
            # 判断事件类型，可以是messages，interrupts等等
            if method == 'messages':
                data = event['params']['data'][0]
                if isinstance(data, AIMessage):
                    yield ServerSentEvent(data=data.text, event="message")
                elif data.get('delta') and data['delta'].get('text'):
                    yield ServerSentEvent(data=data['delta'].get('text'), event="message")
                elif data.get('event') == 'message-start' and data.get('id'):
                    final_message_id = data['id']
            if method == 'custom':
                data = event["params"]["data"]
                if isinstance(data, dict) and data.get("type") == "additional_info":
                    additional_info = data.get("data", {})
                    yield ServerSentEvent(data=additional_info, event="additional_info")

            if final_message_id and additional_info:
                # 将additional_info更新到state中
                await self.agent.aupdate_state(
                    config,
                    {"additional_info": {final_message_id: additional_info}}
                )

        # 2.6.返回结束标识
        yield ServerSentEvent(data="[DONE]", event="done")
