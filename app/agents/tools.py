import json
from dataclasses import dataclass
from decimal import Decimal, DecimalException
from uuid import NAMESPACE_URL, uuid5

from langchain.tools import ToolRuntime, tool
from langgraph.config import get_stream_writer
from langgraph.types import interrupt
from sqlalchemy.exc import DataError, IntegrityError

from app.agents.schemas import AdditionalInfo
from app.infra.database import AsyncSessionFactory
from app.modules.insurance_plan.schemas import InsurancePlanCreate
from app.modules.insurance_plan.service import InsurancePlanService
from app.modules.product.schemas import ProductResponse
from app.modules.product.service import ProductService
from app.rag.models import ParentChunk


@dataclass(frozen=True)
class InsuranceAgentContext:
    user_id: int


@tool
async def get_candidate_products(
    categories: list[str],
    premium_min: Decimal | None = None,
    limit_per_category: int = 5,
):
    """
    根据险种和保费条件查询可用于推荐的候选保险产品。当用户咨询具体保险产品或需要保险产品推荐时使用。
        Args:
            categories: 产品分类列表，可选值为 medical、critical_illness、life、accident。
            premium_min: 最低保费上限，可选参数，只返回最低保费小于该值的产品。
            limit_per_category: 每个险种最多返回的产品数量，可选参数，默认5。
        """
    async with AsyncSessionFactory() as session:
        service = ProductService(session)
        products = await service.list_candidates(
            categories, premium_min, limit_per_category
        )
        payload = [
            ProductResponse.model_validate(product).model_dump(mode="json")
            for product in products
        ]
        return json.dumps(payload, ensure_ascii=False)


@tool
async def save_insurance_plan(
    plan: InsurancePlanCreate, runtime: ToolRuntime[InsuranceAgentContext]
) -> dict[str, bool | str]:
    """请用户确认后，保存当前保险推荐方案。"""

    if runtime.context is None:
        return {"saved": False, "message": "缺少用户身份"}

    decision = interrupt(
        {
            "plan": plan.model_dump(mode="json"),
            "confirm_info": "是否确认保存这份保险推荐方案？",
            "action": ["approve", "reject"],
        }
    )
    if decision.get("action") != "approve":
        reason = decision.get("reject_reason") or "用户未填写原因"
        return {"saved": False, "message": f"用户取消保存保险方案。原因：{reason}"}

    user_id = runtime.context.user_id
    thread_id = runtime.config["configurable"]["thread_id"]
    task_id = runtime.execution_info.task_id if runtime.execution_info else ""
    plan_id = uuid5(
        NAMESPACE_URL,
        f"hm-insurance/insurance-plans/{user_id}/{thread_id}/{task_id}/{runtime.tool_call_id}",
    )
    try:
        async with AsyncSessionFactory() as session:
            service = InsurancePlanService(session)
            await service.save_plan(user_id, plan, plan_id=plan_id)
    except (DataError, DecimalException, IntegrityError):
        return {"saved": False, "message": "方案数据未通过校验，请核对产品和保费"}

    return {
        "saved": True,
        "plan_id": str(plan_id),
        "message": "保险方案保存成功",
    }


@tool(response_format="content_and_artifact")
async def retrieve_insurance_clause(
        query: str,
        product_id: int,
        k: int | None = 3,
) -> tuple[str, AdditionalInfo]:
    """查询指定保险产品的条款内容。

       Args:
           query: 需要从保险条款中查询的问题。（必填参数）
           product_id: 保险产品ID。（必须参数）
           k: 需要返回的文档数量，默认3。
       """

    # 1.导入Retriever
    from app.rag import retriever

    # 2.检索相关文档
    chunks: list[ParentChunk] = await retriever.retrieve(query, 3 if k is None else k, product_id)
    if not chunks:
        return "未检索到相关条款", {}

    # 3.返回检索结果
    sources = {
        f"ref-{chunk.id.hex}": {
            "product_id": chunk.product_id,
            "clause_name": chunk.clause_name,
            "section_path": chunk.section_path,
            "content": chunk.content,
        }
        for chunk in chunks
    }

    # 将sources写到自定义事件中
    writer = get_stream_writer()
    writer({"type": "additional_info", "data": sources})

    return json.dumps(sources, ensure_ascii=False), sources


