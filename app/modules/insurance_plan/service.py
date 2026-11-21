from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.insurance_plan.repository import InsurancePlanRepository
from app.modules.insurance_plan.schemas import InsurancePlanCreate


class InsurancePlanService:
    """管理保险方案的写入事务。"""

    def __init__(self, session: AsyncSession):
        self.session = session
        self.repository = InsurancePlanRepository(session)

    async def save_plan(self, user_id: int, plan: InsurancePlanCreate) -> UUID:
        async with self.session.begin():
            plan_id = await self.repository.add_plan(user_id, plan)
            await self.repository.add_items(plan_id, plan.items)
        return plan_id
