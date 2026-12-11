"""千川真实写接口执行器（占位）。

TODO(qianchuan-executor):
1. 计划改预算  /open_api/v1.0/qianchuan/ad/update/budget/
2. 计划改出价  /open_api/v1.0/qianchuan/ad/update/bid/
3. 计划改状态  /open_api/v1.0/qianchuan/ad/update/status/
4. 写操作需要 advertiser_id + ad_id，并做幂等键（job_no + plan_id）防重复提交
5. 失败要区分「平台已受理但超时」与「明确失败」，前者必须查单确认后再决定是否回滚
"""
from app.core.config import settings
from app.executor.base import ExecutionResult, PlanExecutor
from app.executor.mock import MockPlanExecutor
from app.models.advertising import AdPlan


class QianchuanPlanExecutor(PlanExecutor):
    name = "qianchuan"

    def __init__(self, access_token: str = ""):
        self.access_token = access_token

    def _ensure_ready(self) -> None:
        if not self.access_token:
            raise RuntimeError("缺少千川 access_token，无法调用写接口")

    def apply(self, db, plan: AdPlan, field: str, value) -> ExecutionResult:
        self._ensure_ready()
        raise NotImplementedError(
            "千川写接口尚未接入：请在 QianchuanPlanExecutor.apply 中实现 "
            f"advertiser_id={plan.advertiser_id} plan_id={plan.plan_id} field={field} value={value}"
        )

    def revert(self, db, plan: AdPlan, field: str, old_value) -> ExecutionResult:
        self._ensure_ready()
        raise NotImplementedError("千川回滚接口尚未接入")


def get_plan_executor() -> PlanExecutor:
    if settings.executor.lower() == "qianchuan":
        return QianchuanPlanExecutor()
    return MockPlanExecutor()
