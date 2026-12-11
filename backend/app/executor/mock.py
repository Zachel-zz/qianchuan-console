"""模拟执行器：完整走校验/预览/审计，只修改本地数据库，不触达千川。

MOCK_FAIL_RATE 可用于演练失败与回滚；默认 0。
"""
import random
import time

from app.core.clock import utcnow
from app.core.config import settings
from app.executor.base import ExecutionResult, PlanExecutor
from app.models.advertising import AdPlan


def _format(value) -> str:
    if isinstance(value, float):
        return f"{value:.2f}"
    return str(value)


class MockPlanExecutor(PlanExecutor):
    name = "mock"

    def apply(self, db, plan: AdPlan, field: str, value) -> ExecutionResult:
        old_value = getattr(plan, field)
        time.sleep(0.12)  # 模拟接口耗时，便于观察进度与中止
        if random.random() < settings.mock_fail_rate:
            return ExecutionResult(
                success=False,
                old_value=_format(old_value),
                new_value=_format(value),
                message="模拟执行失败（MOCK_FAIL_RATE 命中）",
            )
        setattr(plan, field, value)
        plan.updated_at = utcnow()
        db.commit()
        return ExecutionResult(
            success=True, old_value=_format(old_value), new_value=_format(value)
        )

    def revert(self, db, plan: AdPlan, field: str, old_value) -> ExecutionResult:
        current = getattr(plan, field)
        if field in ("budget", "bid", "roi_goal"):
            try:
                old_value = float(old_value)
            except (TypeError, ValueError):
                old_value = current
        setattr(plan, field, old_value)
        plan.updated_at = utcnow()
        db.commit()
        return ExecutionResult(
            success=True, old_value=_format(current), new_value=_format(old_value)
        )
