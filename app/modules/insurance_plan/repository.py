from decimal import ROUND_HALF_UP, Decimal, Overflow
from uuid import UUID

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.insurance_plan.models import InsurancePlan, InsurancePlanItem
from app.modules.insurance_plan.schemas import (
    InsurancePlanCreate,
    InsurancePlanItemCreate,
)


class InsurancePlanRepository:
    """写入保险方案及方案项。"""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def add_plan(self, user_id: int, plan: InsurancePlanCreate, plan_id: UUID) -> bool:
        values = plan.model_dump(mode="json", exclude={"items"})
        # 单项金额按 NUMERIC(14, 2) 的规则保留到分，再计算合计。
        total_budget = sum(
            (
                item.annual_premium_budget.quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                for item in plan.items
                if item.annual_premium_budget is not None
            ),
            start=Decimal("0.00"),
        )
        if total_budget >= Decimal("1e12"):
            raise Overflow("方案总预算超出 NUMERIC(14, 2) 的范围")
        # users 表由业务库维护，直接执行 INSERT，由数据库校验外键。
        statement = (
            insert(InsurancePlan.__table__)
            .values(id=plan_id, user_id=user_id, annual_premium_budget=total_budget, **values)
            .on_conflict_do_nothing(index_elements=[InsurancePlan.id])
            .returning(InsurancePlan.id)
        )
        result = await self.session.execute(statement)
        return result.scalar_one_or_none() is not None

    async def add_items(
        self, plan_id: UUID, items: list[InsurancePlanItemCreate]
    ) -> None:
        values = [
            {
                "plan_id": plan_id,
                **item.model_dump(exclude={"product_name", "category"}),
            }
            for item in items
        ]
        await self.session.execute(insert(InsurancePlanItem.__table__), values)
