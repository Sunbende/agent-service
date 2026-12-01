from typing import Any, Literal, Self
from uuid import UUID

from langgraph.types import Interrupt
from pydantic import BaseModel, Field, model_validator


class PlanDecision(BaseModel):
    action: Literal["approve", "reject"]
    reject_reason: str | None = None
    interrupt_id: str | None = Field(default=None, min_length=1)


class ChatRequest(BaseModel):
    """基础对话请求"""

    thread_id: UUID
    message: str | None = Field(default=None, min_length=1)
    decision: PlanDecision | None = None

    @model_validator(mode="after")
    def require_message_or_decision(self) -> Self:
        if (self.message is None) == (self.decision is None):
            raise ValueError("请提供 message 或 decision 中的一项")
        return self


def serialize_plan_interrupt(item: Interrupt) -> dict[str, Any]:
    return {**item.value, "interrupt_id": item.id}
