import json
from dataclasses import dataclass
from decimal import Decimal, DecimalException

from langchain.tools import ToolRuntime, tool
from langgraph.config import get_stream_writer
from sqlalchemy.exc import DataError, IntegrityError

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
) -> str:
    """保存用户要求保存的推荐方案，方案项使用候选产品查询返回的产品 ID。"""
    if runtime.context is None:
        return json.dumps({"saved": False, "message": "缺少用户身份"}, ensure_ascii=False)

    try:
        async with AsyncSessionFactory() as session:
            service = InsurancePlanService(session)
            plan_id = await service.save_plan(runtime.context.user_id, plan)
    except (DataError, DecimalException, IntegrityError):
        return json.dumps(
            {"saved": False, "message": "方案数据未通过校验，请核对产品和保费"},
            ensure_ascii=False,
        )

    return json.dumps({"saved": True, "plan_id": str(plan_id)})


@tool
async def retrieve_insurance_clause(
        query: str,
        product_id: int,
        k: int | None = 3,
) -> str:
    """查询指定保险产品的条款内容。

       Args:
           query: 需要从保险条款中查询的问题。（必填参数）
           product_id: 保险产品ID。（必须参数）
           k: 需要返回的文档数量，默认3。
       """

    # 1.导入Retriever
    from app.rag import retriever

    # 2.检索相关文档
    chunks: list[ParentChunk] = await retriever.retrieve(query, k, product_id)
    if not chunks:
        return "未检索到相关条款"

    # 3.返回检索结果
    sources = {
    # 给文档编号，最终格式 {"ref-001": {"content": ""}}
        f"ref-{i:03d}": {
            "product_id": chunk.product_id,
            "clause_name": chunk.clause_name,
            "section_path": chunk.section_path,
            "content": chunk.content,
        }
        for i, chunk in enumerate(chunks, start=1)
    }

    # 将sources写到自定义事件中
    writer = get_stream_writer()
    writer({"type": "additional_info", "data": sources})

    return json.dumps(sources, ensure_ascii=False)


