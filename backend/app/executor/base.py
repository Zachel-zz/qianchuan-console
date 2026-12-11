"""执行器抽象：校验/预览/审计链路固定，执行实现可替换。

本期默认 MockPlanExecutor，只修改本地库中的计划参数，不调用千川写接口。
QianchuanPlanExecutor 预留真实写接口位置。
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.models.advertising import AdPlan


@dataclass
class ExecutionResult:
    success: bool
    old_value: str
    new_value: str
    message: str = ""


class PlanExecutor(ABC):
    name = "base"

    @abstractmethod
    def apply(self, db, plan: AdPlan, field: str, value) -> ExecutionResult:
        """执行单条变更。field 为 budget / bid / status。"""

    @abstractmethod
    def revert(self, db, plan: AdPlan, field: str, old_value) -> ExecutionResult:
        """回滚单条变更。"""
