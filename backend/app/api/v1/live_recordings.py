"""录屏 / 内容 / 画像底座接口。

边界：
- 只登记路径与元数据，不返回可直出的绝对路径，不下载、不转码、不删除文件；
- 读接口要 `dashboard:view` 或 `live:view` 之一；写接口要 `live:task:edit` 或 `live:view` 之一；
- 导入幂等：同账户+场次+checksum 重复提交返回 exists，不新增行。
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, permission_codes
from app.api.v1.dashboard import scoped_ids
from app.core.config import settings
from app.core.permissions import Perm
from app.db.session import get_db
from app.models.rbac import User
from app.services import live_recording_service as svc
from app.services.live_recording_service import ManifestError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/live-recordings", tags=["live-recordings"])
# 商品目录快照单独前缀：它不是录屏，前端按「商品目录」面板取
catalog_router = APIRouter(prefix="/live-product-catalogs", tags=["live-recordings"])
hosts_router = APIRouter(prefix="/live-hosts", tags=["live-hosts"])
schedules_router = APIRouter(prefix="/live-host-schedules", tags=["live-hosts"])
personas_router = APIRouter(prefix="/personas", tags=["personas"])

READ_PERMS = (Perm.DASHBOARD_VIEW, Perm.LIVE_VIEW)
WRITE_PERMS = (Perm.LIVE_TASK_EDIT, Perm.LIVE_VIEW)
# 主播信息库独立于品牌/录屏：品牌页入口也能读写（复用同一张 live_host，不另起表）
HOST_READ_PERMS = (Perm.DASHBOARD_VIEW, Perm.LIVE_VIEW, Perm.BRAND_VIEW)
HOST_WRITE_PERMS = (
    Perm.LIVE_TASK_EDIT,
    Perm.LIVE_VIEW,
    Perm.BRAND_PROFILE_EDIT,
    Perm.BRAND_MANAGE,
)


def _require_any(codes: tuple[str, ...], action: str):
    def dependency(user: User = Depends(get_current_user)) -> User:
        granted = set(permission_codes(user))
        if not granted & set(codes):
            raise HTTPException(
                status_code=403, detail=f"缺少权限：{action}（需要 {'/'.join(codes)} 之一）"
            )
        return user

    return dependency


read_user = _require_any(READ_PERMS, "查看录屏/画像")
write_user = _require_any(WRITE_PERMS, "导入录屏/写入拆解与画像")
host_read_user = _require_any(HOST_READ_PERMS, "查看主播信息库")
host_write_user = _require_any(HOST_WRITE_PERMS, "维护主播信息库")


def import_root() -> Path:
    raw = (settings.recording_import_dir or "").strip()
    base = Path(raw).expanduser() if raw else Path(__file__).resolve().parents[3] / "data" / "live_recordings"
    return base


def _manifest_error(exc: ManifestError) -> HTTPException:
    return HTTPException(status_code=400, detail=exc.to_detail())


# ---------------------------------------------------------------------------
# 录屏
# ---------------------------------------------------------------------------


@router.get("")
def list_live_recordings(
    room_id: str | None = Query(None, description="按场次过滤"),
    advertiser_id: str | None = Query(None, description="all 或逗号分隔账户 ID"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    user: User = Depends(read_user),
    db: Session = Depends(get_db),
):
    ids = scoped_ids(db, user, advertiser_id)
    return svc.list_recordings(
        db, ids, room_id=room_id or "", page=page, page_size=page_size
    )


@router.get("/{recording_id}")
def get_live_recording(
    recording_id: int,
    user: User = Depends(read_user),
    db: Session = Depends(get_db),
):
    row = svc.get_recording(db, recording_id)
    if row is None:
        raise HTTPException(status_code=404, detail="录屏不存在")
    return svc.recording_dto(db, row, with_assets=True)


class MatchRequest(BaseModel):
    advertiserId: str = Field(..., description="账户 ID")
    roomId: str = Field(..., description="要绑定的场次号")


@router.post("/{recording_id}/match")
def match_live_recording(
    recording_id: int,
    payload: MatchRequest,
    user: User = Depends(write_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.match_recording(db, recording_id, payload.advertiserId, payload.roomId)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ManifestError as exc:
        raise _manifest_error(exc) from exc


@router.post("/{recording_id}/segments")
def replace_live_segments(
    recording_id: int,
    payload: dict,
    user: User = Depends(write_user),
    db: Session = Depends(get_db),
):
    """外部 AI 拆解结果幂等替换；schema 见 docs/live-recording-foundation.md。"""
    try:
        return svc.replace_segments(db, recording_id, payload)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ManifestError as exc:
        raise _manifest_error(exc) from exc


@router.post("/import")
async def import_live_recording(
    file: UploadFile | None = File(None, description="录屏/评论/商品 ZIP 文件"),
    manifest: str | None = Form(None, description="manifest JSON 字符串（可选，含 room_id 时自动绑场次）"),
    advertiser_id: str | None = Form(None, alias="advertiserId"),
    room_id: str | None = Form(None, alias="roomId"),
    source: str = Form("manual"),
    user: User = Depends(write_user),
    db: Session = Depends(get_db),
):
    """上传导入（multipart）：文件落到 RECORDING_IMPORT_DIR/_uploads 下，只登记不转存内容语义。"""
    if file is None and not manifest:
        raise HTTPException(status_code=400, detail={"message": "file 与 manifest 至少提供一个"})
    base = import_root() / "_uploads"
    base.mkdir(parents=True, exist_ok=True)
    target: Path | None = None
    if file is not None:
        safe_name = Path(file.filename or "upload.bin").name
        target = base / safe_name
        if target.exists():
            target = base / f"{target.stem}-{datetime.now().strftime('%Y%m%d%H%M%S')}{target.suffix}"
        with target.open("wb") as handle:
            while chunk := await file.read(1024 * 1024):
                handle.write(chunk)

    raw_manifest: dict
    if manifest:
        try:
            raw_manifest = json.loads(manifest)
        except ValueError as exc:
            raise HTTPException(
                status_code=400, detail={"field": "manifest", "message": f"不是合法 JSON：{exc}"}
            ) from exc
    else:
        raw_manifest = {
            "advertiser_id": advertiser_id or "",
            "room_id": room_id or "",
            "source": source,
            "assets": [{"type": "video", "file": target.name}] if target else [],
        }
    if target is not None and not raw_manifest.get("assets"):
        raw_manifest["assets"] = [{"type": "video", "file": target.name}]
    try:
        if target is not None and svc.is_live_bundle_zip(target):
            result = svc.import_live_bundle(
                db,
                target,
                advertiser_id=advertiser_id or "",
                room_id=room_id or "",
                origin="upload",
            )
            return result
        result = svc.import_recording(db, raw_manifest, base, origin="upload")
    except ManifestError as exc:
        raise _manifest_error(exc) from exc
    result["storedAs"] = target.name if target else ""
    return result


class ImportPathRequest(BaseModel):
    path: str = Field(..., description="运行机本地目录或 BrandBAI_*.zip 路径")
    advertiserId: str | None = Field(None, description="插件 ZIP 无账户线索时必填")
    roomId: str | None = None
    source: str = "plugin_brandbai"
    dryRun: bool = False


@router.post("/import-path")
def import_live_recording_path(
    payload: ImportPathRequest,
    user: User = Depends(write_user),
    db: Session = Depends(get_db),
):
    """JSON + 本地路径导入：目录按 manifest 扫描，单文件支持 BrandBAI ZIP 命名兼容。"""
    path = Path(payload.path).expanduser()
    if payload.dryRun:
        if path.is_dir():
            if svc.is_product_catalog(path):
                info = svc.parse_product_catalog(path)
                return {
                    "dryRun": True,
                    "path": str(path),
                    "catalog": {key: value for key, value in info.items() if key not in ("checksum", "items")}
                    | {"items": info["items"][:3], "itemPreviewCount": len(info["items"])},
                }
            manifests = sorted(path.glob(f"*/{svc.MANIFEST_NAME}"))
            if svc.is_live_bundle_dir(path) and not (path / svc.MANIFEST_NAME).is_file():
                info = svc.parse_live_bundle(path)
                return {
                    "dryRun": True,
                    "path": str(path),
                    "bundle": {key: value for key, value in info.items() if key != "checksum"},
                }
            return {"dryRun": True, "path": str(path), "manifests": [str(item) for item in manifests]}
        if path.is_file():
            if svc.is_product_catalog(path):
                info = svc.parse_product_catalog(path)
                return {
                    "dryRun": True,
                    "path": str(path),
                    "catalog": {key: value for key, value in info.items() if key not in ("checksum", "items")}
                    | {"items": info["items"][:3], "itemPreviewCount": len(info["items"])},
                }
            if svc.is_live_bundle_zip(path):
                info = svc.parse_live_bundle(path)
                return {
                    "dryRun": True,
                    "path": str(path),
                    "bundle": {key: value for key, value in info.items() if key != "checksum"},
                }
            return {
                "dryRun": True,
                "path": str(path),
                "pluginName": svc.parse_plugin_filename(path.name),
            }
        raise HTTPException(status_code=400, detail={"message": "路径不存在"})
    try:
        if path.is_dir():
            if svc.is_product_catalog(path):
                return svc.import_product_catalog(
                    db,
                    path,
                    advertiser_id=payload.advertiserId or "",
                    room_id=payload.roomId or "",
                    origin="api",
                )
            # 单份资料包目录直接按资料包导入；否则按根目录扫描（manifest 优先）
            if svc.is_live_bundle_dir(path) and not (path / svc.MANIFEST_NAME).is_file():
                return svc.import_live_bundle(
                    db,
                    path,
                    advertiser_id=payload.advertiserId or "",
                    room_id=payload.roomId or "",
                    origin="api",
                )
            return svc.scan_import_dir(db, path)
        if path.is_file() and path.suffix.lower() == ".zip":
            if svc.is_product_catalog(path):
                return svc.import_product_catalog(
                    db,
                    path,
                    advertiser_id=payload.advertiserId or "",
                    room_id=payload.roomId or "",
                    origin="api",
                )
            if svc.is_live_bundle_zip(path):
                return svc.import_live_bundle(
                    db,
                    path,
                    advertiser_id=payload.advertiserId or "",
                    room_id=payload.roomId or "",
                    origin="api",
                )
            return svc.import_plugin_zip(
                db, path, advertiser_id=payload.advertiserId or "", room_id=payload.roomId or ""
            )
        raise HTTPException(
            status_code=400,
            detail={"message": "只支持目录（含 manifest 的子目录）或 BrandBAI_*.zip 单文件"},
        )
    except ManifestError as exc:
        raise _manifest_error(exc) from exc


# ---------------------------------------------------------------------------
# 主播台账 / 排班
# ---------------------------------------------------------------------------


@hosts_router.get("")
def list_live_hosts(
    enabled_only: bool = Query(False),
    user: User = Depends(host_read_user),
    db: Session = Depends(get_db),
):
    return {"items": svc.list_hosts(db, enabled_only=enabled_only)}


@hosts_router.get("/{host_id}")
def get_live_host(
    host_id: str,
    user: User = Depends(host_read_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.get_host(db, host_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@hosts_router.post("")
def create_live_host(
    payload: dict,
    user: User = Depends(host_write_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.upsert_host(db, payload)
    except ManifestError as exc:
        raise _manifest_error(exc) from exc


@hosts_router.patch("/{host_id}")
def update_live_host(
    host_id: str,
    payload: dict,
    user: User = Depends(host_write_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.update_host(db, host_id, payload)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ManifestError as exc:
        raise _manifest_error(exc) from exc


@hosts_router.post("/{host_id}/disable")
def disable_live_host(
    host_id: str,
    user: User = Depends(host_write_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.disable_host(db, host_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


class ScheduleRequest(BaseModel):
    advertiserId: str
    date: str = Field(..., description="YYYY-MM-DD（北京日期）")
    start: str = Field(..., description="YYYY-MM-DD HH:MM:SS（北京时间）")
    end: str | None = None
    hostId: str = ""
    source: str = "manual"
    note: str = ""


@schedules_router.get("")
def list_live_host_schedules(
    advertiser_id: str | None = Query(None, description="all 或逗号分隔账户 ID"),
    start_date: date | None = Query(None),
    end_date: date | None = Query(None),
    user: User = Depends(read_user),
    db: Session = Depends(get_db),
):
    ids = scoped_ids(db, user, advertiser_id)
    return {"items": svc.list_schedules(db, ids, start_date, end_date)}


@schedules_router.post("")
def create_live_host_schedule(
    payload: ScheduleRequest,
    user: User = Depends(write_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.create_schedule(db, payload.model_dump())
    except ManifestError as exc:
        raise _manifest_error(exc) from exc


# ---------------------------------------------------------------------------
# 人群画像
# ---------------------------------------------------------------------------


@personas_router.get("")
def get_persona(
    scope: str = Query(..., description="account/product/material/room"),
    scope_id: str = Query(..., alias="scopeId"),
    user: User = Depends(read_user),
    db: Session = Depends(get_db),
):
    try:
        persona = svc.latest_persona(db, scope, scope_id)
    except ManifestError as exc:
        raise _manifest_error(exc) from exc
    return {"persona": persona}


@personas_router.post("")
def write_persona(
    payload: dict,
    user: User = Depends(write_user),
    db: Session = Depends(get_db),
):
    try:
        return svc.write_persona(db, payload)
    except ManifestError as exc:
        raise _manifest_error(exc) from exc


@catalog_router.get("")
def list_product_catalogs(
    advertiserId: str | None = Query(default=None),
    webRid: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    pageSize: int = Query(default=20, ge=1, le=200),
    user: User = Depends(read_user),
    db: Session = Depends(get_db),
):
    """商品目录快照列表（BrandBAI「商品目录」流）：只读库，不打平台。"""
    ids = scoped_ids(db, user, advertiserId)
    stmt = select(svc.LiveProductCatalogSnapshot).order_by(
        svc.LiveProductCatalogSnapshot.collected_at.desc(),
        svc.LiveProductCatalogSnapshot.id.desc(),
    )
    if ids:
        # 未绑定账户的快照（advertiser_id 为空）保留可见，等人工补账户
        stmt = stmt.where(
            (svc.LiveProductCatalogSnapshot.advertiser_id.in_(ids))
            | (svc.LiveProductCatalogSnapshot.advertiser_id == "")
        )
    if webRid:
        stmt = stmt.where(svc.LiveProductCatalogSnapshot.web_rid == webRid)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.offset((page - 1) * pageSize).limit(pageSize)).all()
    return {
        "total": total,
        "page": page,
        "pageSize": pageSize,
        "items": [svc.catalog_dto(row) for row in rows],
    }


@catalog_router.get("/{snapshot_id}")
def get_product_catalog(
    snapshot_id: int,
    page: int = Query(default=1, ge=1),
    pageSize: int = Query(default=100, ge=1, le=500),
    user: User = Depends(read_user),
    db: Session = Depends(get_db),
):
    """商品目录详情：条目分页，原值返回（displayPrice 不做单位换算）。"""
    snapshot = db.get(svc.LiveProductCatalogSnapshot, snapshot_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail={"message": "商品目录快照不存在"})
    visible = set(scoped_ids(db, user, None))
    if snapshot.advertiser_id and visible and snapshot.advertiser_id not in visible:
        raise HTTPException(status_code=403, detail={"message": "无权查看该账户的商品目录"})
    stmt = (
        select(svc.LiveProductCatalogItem)
        .where(svc.LiveProductCatalogItem.snapshot_id == snapshot_id)
        .order_by(svc.LiveProductCatalogItem.list_position.asc(), svc.LiveProductCatalogItem.id.asc())
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.offset((page - 1) * pageSize).limit(pageSize)).all()
    return {
        **svc.catalog_dto(snapshot),
        "itemTotal": total,
        "page": page,
        "pageSize": pageSize,
        "items": [svc.catalog_item_dto(row) for row in rows],
    }
