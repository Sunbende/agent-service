from typing import Annotated, Any, Literal

from langchain_core.messages import BaseMessage, ToolMessage
from langgraph.graph import MessagesState
from pydantic import BaseModel, Field


# 路由意图常量
Intent = Literal[
    "chitchat",
    "recommendation_plan",
    "claim",
    "human_handoff",
    "fallback",
]


class RouteResult(BaseModel):
    """意图识别结果"""

    intent: Intent = Field(description="本轮消息应该进入的工作流")
    reason: str = Field(description="判断该意图的理由")


AdditionalInfo = dict[str, Any]


def get_clause_sources(message: BaseMessage) -> AdditionalInfo:
    if isinstance(message, ToolMessage) and message.name == "retrieve_insurance_clause":
        if isinstance(message.artifact, dict):
            return message.artifact
    return {}


def merge_additional_info(
    left: dict[str, AdditionalInfo] | None,
    right: dict[str, AdditionalInfo] | None,
) -> dict[str, AdditionalInfo]:
    """兼容已保存的引用状态。"""
    return {**(left or {}), **(right or {})}


class InsuranceAgentState(MessagesState):
    """保险顾问主Graph状态"""

    active_workflow: Intent     # 本轮对话激活的工作流
    previous_workflow: Intent   # 上一轮对话激活的工作流
    additional_info: Annotated[ # 记录AI回答中的引用来源信息
        dict[str, AdditionalInfo],
        merge_additional_info
    ]
