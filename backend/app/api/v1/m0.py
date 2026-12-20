"""M0 口径状态接口：看板顶部「口径状态」横幅与绑定率校验报告。"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permission
from app.core.permissions import Perm
from app.db.session import get_db
from app.models.rbac import User
from app.services import m0_service

router = APIRouter(prefix="/m0", tags=["m0"])


@router.get("/status")
def m0_status(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """口径状态横幅：就绪 / 部分待核 / 未就绪，附绑定率与首要缺口。

    统计口径要扫多张大表，这里走 TTL 缓存 + 限时等待；超时返回
    `degraded=true` 的轻量摘要（绑定率为 null，商品覆盖等照常返回），
    不再让整块横幅因为前端 30 秒超时变成「不可用」。
    """
    report = m0_service.status_payload(db)
    return {
        "generatedAt": report["generatedAt"],
        "window": report.get("window"),
        "readiness": report["readiness"],
        "degraded": bool(report.get("degraded")),
        "degradedReason": report.get("degradedReason") or "",
        "cache": report.get("cache") or {},
        "binding": {
            "denominator": report["binding"]["denominator"],
            "allFour": report["binding"]["allFour"],
            "rate": report["binding"]["rate"],
            "threeOfFour": report["binding"]["threeOfFour"],
            "sessionConfidence": report["binding"]["sessionConfidence"],
            "elements": report["binding"]["elements"],
        },
        "registry": {
            "total": report["registry"]["total"],
            "complete": report["registry"]["complete"],
            "ready": report["registry"]["ready"],
            "pending": report["registry"]["pending"],
            "completenessRate": report["registry"]["completenessRate"],
        },
        "mixedScope": report["mixedScope"]["count"],
        # 商品覆盖单列：历史场次天然拿不到，不能并入四要素绑定率
        "productCoverage": report.get("productCoverage"),
        "materialIdPlaceholders": report.get("materialIdPlaceholders"),
        "tableStats": report["tableStats"],
        "topGaps": report["gaps"][:3],
    }


@router.get("/field-inventory")
def m0_field_inventory(_: User = Depends(get_current_user)):
    """15 个在用字段的可得性清单（真实库核验结果）。"""
    return {"total": len(m0_service.M0_FIELD_INVENTORY), "fields": m0_service.field_inventory()}


@router.get("/metric-registry")
def m0_metric_registry(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """指标口径登记表：一指标一行，带版本、负责人与登记完整性。"""
    return m0_service.registry_report(db)


@router.get("/binding-report")
def m0_binding_report(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """四要素绑定率校验报告（含 30 条抽样、缺口、混合口径与验收项）。"""
    return m0_service.compute_binding_report(db)


@router.post("/rebuild")
def m0_rebuild(
    db: Session = Depends(get_db),
    _: User = Depends(require_permission(Perm.SYNC_RUN)),
):
    """按真实库重建 M0 四张表并返回最新校验报告（管理员/有同步权限）。"""
    return m0_service.rebuild_all(db)
