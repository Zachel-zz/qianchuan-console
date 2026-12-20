"""录屏底座服务：manifest 校验、幂等导入、场次绑定、AI 拆解片段、主播与画像台账。

边界（本轮只有底座）：
- 只认本地文件路径 + manifest，不下载、不转码、不调 ASR/视觉模型；
- 录屏只有当 manifest 给了 room_id（且该场次在 dim_live_room_session 里）才判 matched，
  否则 unmatched 等人工绑定；`BrandBAI_*` ZIP 文件名只解析出「主体 ID + 日期」作为线索，
  不当 room_id 用（文件名里没有 room_id）；
- 所有写库走 run_write，重复导入按 (advertiser, room, checksum) 幂等；
- 片段替换按 (recording, analysis_version) 整体删除再写入，模型升级不覆盖旧版本。

文件路径安全：manifest 里的 `file` 只允许相对路径，且必须落在 base_dir 内，
绝对路径与 `..` 越界一律拒绝；对外 DTO 只回文件名与相对路径，不回可直出的绝对路径。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import zipfile
from datetime import date, datetime, timedelta, timezone, timezone
from pathlib import Path

from sqlalchemy import delete, func, select

from app.core.clock import utcnow
from app.db.session import run_write
from app.models.live_analysis import DimLiveRoomSession
from app.models.live_recording import (
    LiveProductCatalogItem,
    LiveProductCatalogSnapshot,
    ASSET_TYPES,
    PERSONA_SCOPES,
    PERSONA_SOURCES,
    RECORDING_SOURCES,
    SEGMENT_TYPES,
    DimPersonaProfile,
    LiveHost,
    LiveHostSchedule,
    LiveRecording,
    LiveRecordingAsset,
    LiveRecordingSegment,
)

logger = logging.getLogger(__name__)

MANIFEST_NAME = "manifest.json"
# 插件 ZIP 命名（读 BrandBAI_Ecommerce_Collector_v0.11.164 源码得出，不是猜）：
#   商品资料包：BrandBAI_<包名>_<标题>_<商品ID>_<YYYYMMDD>.zip
#   抖音商品：  BrandBAI_抖音商品资料_<标题>_<awemeId>_<YYYYMMDD>.zip
#   单作品：    BrandBAI_抖音单作品_<作者>_<awemeId>.zip
#   批量：      BrandBAI_抖音批量下载_达人_<名称>_<YYYYMMDDHHMMSS>.zip
PLUGIN_ZIP_PATTERN = re.compile(
    r"^BrandBAI_(?P<kind>[^_]+(?:_[^_]+)*)_(?P<subject>\d{6,})_(?P<stamp>\d{8}|\d{14})$"
)
PLUGIN_ZIP_PATTERN_NO_STAMP = re.compile(
    r"^BrandBAI_(?P<kind>[^_]+(?:_[^_]+)*)_(?P<subject>\d{6,})$"
)

MAX_TRANSCRIPT_CHARS = 20000
MAX_SEGMENTS_PER_BATCH = 5000


class ManifestError(ValueError):
    """manifest / 拆解 JSON 校验失败：带字段名，接口转 400，不吞原始原因。"""

    def __init__(self, field: str, message: str):
        self.field = field
        self.message = message
        super().__init__(f"{field}: {message}")

    def to_detail(self) -> dict:
        return {"field": self.field, "message": self.message}


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_bj(text) -> datetime | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed.replace(tzinfo=None) if parsed.tzinfo else parsed


def _to_utc(local: datetime | None) -> datetime | None:
    return local - timedelta(hours=8) if local else None


def _safe_rel_path(raw: str, base_dir: Path) -> tuple[Path, str]:
    """只接受 base_dir 内的相对路径；越界/绝对路径直接拒绝。"""
    text = str(raw or "").strip()
    if not text:
        raise ManifestError("file", "不能为空")
    candidate = Path(text)
    if candidate.is_absolute():
        raise ManifestError("file", f"不允许绝对路径：{text}")
    resolved = (base_dir / candidate).resolve()
    try:
        resolved.relative_to(base_dir.resolve())
    except ValueError as exc:
        raise ManifestError("file", f"路径越界：{text}") from exc
    return resolved, candidate.as_posix()


# ---------------------------------------------------------------------------
# manifest 校验
# ---------------------------------------------------------------------------


def normalize_manifest(raw: dict, base_dir: Path) -> dict:
    """校验并规整 manifest；任何字段不合法都抛 ManifestError（带字段名）。"""
    if not isinstance(raw, dict):
        raise ManifestError("manifest", "必须是 JSON 对象")
    advertiser_id = str(raw.get("advertiser_id") or raw.get("advertiserId") or "").strip()
    room_id = str(raw.get("room_id") or raw.get("roomId") or "").strip()
    source_raw = str(raw.get("source") or "plugin_brandbai").strip()
    # 插件直播资料包本身不含账户/场次：允许空 advertiser_id，落 unmatched 等人工绑定
    if not advertiser_id and source_raw != LIVE_BUNDLE_SOURCE:
        raise ManifestError("advertiser_id", "必填")
    if advertiser_id and not re.fullmatch(r"[0-9A-Za-z_\-]{1,32}", advertiser_id):
        raise ManifestError("advertiser_id", "只允许数字/字母/下划线/短横线，最长 32")
    if room_id and not re.fullmatch(r"[0-9A-Za-z_\-]{1,32}", room_id):
        raise ManifestError("room_id", "只允许数字/字母/下划线/短横线，最长 32")
    source = str(raw.get("source") or "plugin_brandbai").strip()
    if source not in RECORDING_SOURCES:
        raise ManifestError("source", f"只支持 {'/'.join(RECORDING_SOURCES)}")
    recorded_start = _parse_bj(raw.get("recorded_start") or raw.get("recordedStart"))
    recorded_end = _parse_bj(raw.get("recorded_end") or raw.get("recordedEnd"))
    if recorded_start and recorded_end and recorded_end < recorded_start:
        raise ManifestError("recorded_end", "不能早于 recorded_start")
    duration = raw.get("duration")
    if duration is not None:
        try:
            duration = float(duration)
        except (TypeError, ValueError) as exc:
            raise ManifestError("duration", "必须是数字（秒）") from exc
        if duration < 0:
            raise ManifestError("duration", "不能为负")

    assets: list[dict] = []
    raw_assets = raw.get("assets")
    if raw_assets is None:
        raw_assets = []
    if not isinstance(raw_assets, list):
        raise ManifestError("assets", "必须是数组")
    for index, item in enumerate(raw_assets):
        if not isinstance(item, dict):
            raise ManifestError(f"assets[{index}]", "必须是对象")
        asset_type = str(item.get("type") or "").strip()
        if asset_type not in ASSET_TYPES:
            raise ManifestError(f"assets[{index}].type", f"只支持 {'/'.join(ASSET_TYPES)}")
        resolved, rel = _safe_rel_path(item.get("file"), base_dir)
        assets.append(
            {
                "asset_type": asset_type,
                "file_path": str(resolved),
                "rel_path": rel,
                "file_name": resolved.name,
                "exists": resolved.is_file(),
                "meta": item.get("meta") or {},
            }
        )
    return {
        "advertiser_id": advertiser_id,
        "room_id": room_id,
        "source": source,
        "recorded_start": _to_utc(recorded_start),
        "recorded_end": _to_utc(recorded_end),
        "duration": duration,
        "assets": assets,
        "raw": raw,
    }


def parse_plugin_filename(name: str) -> dict | None:
    """解析 BrandBAI 插件 ZIP 文件名（源码见文件头注释），只给主体线索，不给 room_id。"""
    stem = str(name or "").strip()
    if not stem.lower().endswith(".zip"):
        return None
    stem = stem[:-4]
    match = PLUGIN_ZIP_PATTERN.match(stem) or PLUGIN_ZIP_PATTERN_NO_STAMP.match(stem)
    if not match:
        return None
    kind = match.group("kind")
    stamp = match.groupdict().get("stamp") or ""
    if kind.startswith("抖音商品资料"):
        subject_kind = "aweme"
    elif "商品" in kind:
        subject_kind = "product"
    elif "作品" in kind or "批量下载" in kind:
        subject_kind = "aweme"
    else:
        subject_kind = "unknown"
    recorded = None
    if len(stamp) == 8:
        recorded = datetime.strptime(stamp, "%Y%m%d")
    elif len(stamp) == 14:
        recorded = datetime.strptime(stamp, "%Y%m%d%H%M%S")
    return {
        "subject_id": match.group("subject"),
        "subject_kind": subject_kind,
        "recorded_at": recorded,
        "kind_label": kind,
    }


# ---------------------------------------------------------------------------
# 导入
# ---------------------------------------------------------------------------


def _match_session(
    db, advertiser_id: str, room_id: str, recorded_start: datetime | None
) -> tuple[bool, str, date | None]:
    """按 advertiser + room_id 绑定场次；同 room 多场时用录屏开始时间挑最近一场。"""
    if not room_id:
        return False, "资料未给 room_id（插件包只有抖音 web_rid，需人工绑定场次）", None
    if not advertiser_id:
        return False, "缺少 advertiser_id，无法唯一定位场次", None
    rows = list(
        db.scalars(
            select(DimLiveRoomSession).where(
                DimLiveRoomSession.advertiser_id == advertiser_id,
                DimLiveRoomSession.room_id == room_id,
            )
        ).all()
    )
    if not rows:
        return False, f"本地没有该场次（advertiser={advertiser_id} room={room_id}）", None
    if len(rows) == 1 or recorded_start is None:
        return True, "", rows[0].stat_date
    best = min(rows, key=lambda row: abs((row.room_start_at - recorded_start).total_seconds()))
    return True, "", best.stat_date


def _match_candidates(db, recorded_start: datetime | None, limit: int = 5) -> list[dict]:
    """同一天按开播时间最近的场次候选；只作人工绑定参考，绝不自动写匹配。"""
    if recorded_start is None:
        return []
    day = (recorded_start + timedelta(hours=8)).date()
    rows = list(
        db.scalars(select(DimLiveRoomSession).where(DimLiveRoomSession.stat_date == day)).all()
    )
    rows.sort(key=lambda row: abs((row.room_start_at - recorded_start).total_seconds()))
    return [
        {
            "advertiserId": row.advertiser_id,
            "roomId": row.room_id,
            "startAt": _bj_text(row.room_start_at),
            "minutesDiff": round((row.room_start_at - recorded_start).total_seconds() / 60, 1),
        }
        for row in rows[:limit]
    ]


def _supplement_assets(db, recording: LiveRecording, assets: list[dict]) -> int:
    """已存在的录屏补齐后到的资产（典型：先收到数据包、视频稍后到）。"""
    existing = {
        (row.asset_type, row.file_path)
        for row in db.scalars(
            select(LiveRecordingAsset).where(LiveRecordingAsset.recording_id == recording.id)
        ).all()
    }
    pending: list[dict] = []
    for item in assets:
        meta_obj = item["meta"] if isinstance(item["meta"], dict) else {}
        member = str(meta_obj.get("zipMember") or "")
        stored_path = f"{item['file_path']}#zip={member}" if member else item["file_path"]
        if (item["asset_type"], stored_path) in existing:
            continue
        pending.append({**item, "_stored": stored_path, "_meta": meta_obj})
    if not pending:
        return 0

    def apply() -> None:
        for item in pending:
            db.add(
                LiveRecordingAsset(
                    recording_id=recording.id,
                    asset_type=item["asset_type"],
                    file_path=item["_stored"],
                    file_name=item["file_name"],
                    size=Path(item["file_path"]).stat().st_size if item["exists"] else 0,
                    meta_json=json.dumps(
                        {"relPath": item["rel_path"], "exists": item["exists"], **item["_meta"]},
                        ensure_ascii=False,
                    )[:4000],
                )
            )
        video = next((item for item in pending if item["asset_type"] == "video"), None)
        if video is not None and not recording.file_path:
            recording.file_path = video["file_path"]
            recording.file_name = video["file_name"]
            recording.size = (
                Path(video["file_path"]).stat().st_size if video["exists"] else 0
            )

    if not run_write(db, apply, label="录屏资产补齐"):
        return 0
    return len(pending)


def import_recording(    db,
    manifest: dict,
    base_dir: Path,
    *,
    source_override: str = "",
    origin: str = "scan",
    checksum_override: str = "",
    subject_id: str = "",
    subject_kind: str = "",
    extra_note: str = "",
    with_candidates: bool = False,
    label_name: str = "",
    supplement_assets: bool = False,
) -> dict:
    """幂等导入一条录屏；已存在（同账户+场次+checksum）直接返回 exists。

    `checksum_override` 给插件资料包用：整包指纹由包内文件清单算出，
    避免每次扫描都对 GB 级视频做全量 SHA-256。
    """
    normalized = normalize_manifest(manifest, base_dir)
    if source_override:
        if source_override not in RECORDING_SOURCES:
            raise ManifestError("source", f"只支持 {'/'.join(RECORDING_SOURCES)}")
        normalized["source"] = source_override

    video = next(
        (item for item in normalized["assets"] if item["asset_type"] == "video"), None
    )
    checksum = ""
    size = 0
    main_path = ""
    main_name = ""
    if video is not None and video["exists"]:
        checksum = checksum_override or sha256_file(Path(video["file_path"]))
        size = Path(video["file_path"]).stat().st_size
        main_path = video["file_path"]
        main_name = video["file_name"]
    if not main_path:
        # 没有视频本体也要能入账（例如只有评论/商品 ZIP），用 manifest 内容做指纹
        checksum = checksum_override or hashlib.sha256(
            json.dumps(normalized["raw"], ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()
        main_name = label_name or f"manifest-{checksum[:12]}.json"

    existing = db.scalars(
        select(LiveRecording).where(
            LiveRecording.advertiser_id == normalized["advertiser_id"],
            LiveRecording.room_id == normalized["room_id"],
            LiveRecording.checksum == checksum,
        )
    ).first()
    if existing is not None:
        supplemented = 0
        if supplement_assets:
            supplemented = _supplement_assets(db, existing, normalized["assets"])
        return {
            "status": "exists",
            "recordingId": existing.id,
            "checksum": checksum,
            "matchStatus": existing.match_status,
            "supplemented": supplemented,
        }

    matched, note, stat_date = _match_session(
        db, normalized["advertiser_id"], normalized["room_id"], normalized["recorded_start"]
    )
    recording = LiveRecording(
        advertiser_id=normalized["advertiser_id"],
        room_id=normalized["room_id"],
        stat_date=stat_date,
        source=normalized["source"],
        file_path=main_path,
        file_name=main_name,
        size=size,
        duration=normalized["duration"],
        recorded_start=normalized["recorded_start"],
        recorded_end=normalized["recorded_end"],
        status="imported",
        match_status="matched" if matched else "unmatched",
        match_note="；".join(part for part in (note, extra_note) if part)[:400],
        subject_id=subject_id[:64],
        subject_kind=subject_kind[:24],
        checksum=checksum,
        manifest_json=json.dumps(normalized["raw"], ensure_ascii=False)[:20000],
        imported_at=utcnow(),
    )
    missing_assets: list[str] = []

    def apply() -> None:
        db.add(recording)
        db.flush()
        for item in normalized["assets"]:
            meta_obj = item["meta"] if isinstance(item["meta"], dict) else {}
            member = str(meta_obj.get("zipMember") or "")
            stored_path = f"{item['file_path']}#zip={member}" if member else item["file_path"]
            db.add(
                LiveRecordingAsset(
                    recording_id=recording.id,
                    asset_type=item["asset_type"],
                    file_path=stored_path,
                    file_name=item["file_name"],
                    size=Path(item["file_path"]).stat().st_size if item["exists"] else 0,
                    meta_json=json.dumps(
                        {"relPath": item["rel_path"], "exists": item["exists"], **meta_obj},
                        ensure_ascii=False,
                    )[:4000],
                )
            )
            if not item["exists"]:
                missing_assets.append(item["rel_path"])

    if not run_write(db, apply, label="录屏导入"):
        raise RuntimeError("录屏写库失败（数据库锁冲突）")
    logger.info(
        "录屏导入 origin=%s advertiser=%s room=%s checksum=%s matched=%s missing=%s",
        origin,
        recording.advertiser_id,
        recording.room_id,
        checksum[:12],
        matched,
        missing_assets,
    )
    payload = {
        "status": "imported",
        "recordingId": recording.id,
        "checksum": checksum,
        "matchStatus": recording.match_status,
        "matchNote": recording.match_note,
        "assets": len(normalized["assets"]),
        "missingAssets": missing_assets,
    }
    if with_candidates and not matched:
        # 只给候选，不自动绑定：没有 room_id 就是 unmatched
        payload["matchCandidates"] = _match_candidates(db, normalized["recorded_start"])
    return payload


def import_plugin_zip(db, path: Path, *, advertiser_id: str = "", room_id: str = "") -> dict:
    """插件导出 ZIP：文件名只给主体线索，没有 room_id 时进 unmatched（不猜场次）。"""
    info = parse_plugin_filename(path.name)
    if info is None:
        return {"status": "unmatched", "reason": "文件名不符合 BrandBAI_*_<主体ID>_<日期>.zip"}
    manifest = {
        "advertiser_id": advertiser_id,
        "room_id": room_id,
        "source": "plugin_brandbai",
        "recorded_start": info["recorded_at"].strftime("%Y-%m-%d %H:%M:%S")
        if info["recorded_at"]
        else "",
        "assets": [{"type": "product_zip", "file": path.name}],
    }
    if not advertiser_id:
        # 没有账户线索时不写脏数据：交给人工导入/绑定
        return {
            "status": "skipped",
            "reason": "文件名不含 advertiser_id，需人工指定账户后导入",
            "subjectId": info["subject_id"],
            "subjectKind": info["subject_kind"],
        }
    result = import_recording(db, manifest, path.parent)
    result.update({"subjectId": info["subject_id"], "subjectKind": info["subject_kind"]})
    return result


def scan_import_dir(db, root: str | Path) -> dict:
    """扫描目录：每个子目录读 manifest.json；根目录下散落的 BrandBAI_*.zip 单独识别。"""
    base = Path(root).expanduser()
    if not base.is_dir():
        return {"root": str(base), "imported": 0, "exists": 0, "unmatched": 0, "errors": [
            {"path": str(base), "message": "目录不存在或不可读"}
        ]}
    imported = exists = unmatched = catalogs = 0
    errors: list[dict] = []
    items: list[dict] = []
    for child in sorted(base.iterdir()):
        if not child.is_dir():
            continue
        manifest_path = child / MANIFEST_NAME
        if not manifest_path.is_file():
            # 商品目录快照（source=plugin_brandbai_catalog）优先识别：包内无 manifest
            if is_product_catalog(child):
                try:
                    result = import_product_catalog(db, child, origin="scan")
                except ManifestError as exc:
                    errors.append(
                        {"path": str(child), "field": exc.field, "message": exc.message}
                    )
                    continue
                if result["status"] == "imported":
                    catalogs += 1
                else:
                    exists += 1
                items.append({**result, "path": str(child)})
                continue
            # 没有 manifest 时尝试 BrandBAI 直播资料包（source=plugin_brandbai_live）
            if is_live_bundle_dir(child):
                try:
                    result = import_live_bundle(db, child, origin="scan")
                except ManifestError as exc:
                    errors.append(
                        {"path": str(child), "field": exc.field, "message": exc.message}
                    )
                    continue
                except (OSError, ValueError) as exc:
                    errors.append({"path": str(child), "message": f"读取失败：{exc}"})
                    continue
                if result["status"] == "imported":
                    imported += 1
                    if result.get("matchStatus") == "unmatched":
                        unmatched += 1
                else:
                    exists += 1
                items.append({**result, "path": str(child)})
            continue
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
            result = import_recording(db, raw, child, origin="scan")
        except ManifestError as exc:
            errors.append({"path": str(manifest_path), "field": exc.field, "message": exc.message})
            continue
        except (OSError, json.JSONDecodeError) as exc:
            errors.append({"path": str(manifest_path), "message": f"读取失败：{exc}"})
            continue
        if result["status"] == "imported":
            imported += 1
            if result.get("matchStatus") == "unmatched":
                unmatched += 1
        else:
            exists += 1
        items.append({**result, "path": str(child)})
    for path in sorted(base.glob("*.zip")):
        try:
            if is_product_catalog(path):
                result = import_product_catalog(db, path, origin="scan")
                if result["status"] == "imported":
                    catalogs += 1
                else:
                    exists += 1
                items.append({**result, "path": str(path)})
                continue
            if is_live_bundle_zip(path):
                result = import_live_bundle(db, path, origin="scan")
            else:
                result = import_plugin_zip(db, path)
        except ManifestError as exc:
            errors.append({"path": str(path), "field": exc.field, "message": exc.message})
            continue
        if result.get("status") == "imported":
            imported += 1
            if result.get("matchStatus") == "unmatched":
                unmatched += 1
        elif result.get("status") == "exists":
            exists += 1
        items.append({**result, "path": str(path)})
    return {
        "root": str(base),
        "imported": imported,
        "exists": exists,
        "unmatched": unmatched,
        "catalogs": catalogs,
        "errors": errors,
        "items": items,
    }


# ---------------------------------------------------------------------------
# BrandBAI 直播采集助手 v0.22.17 资料包适配（source=plugin_brandbai_live）
#
# 依据：插件随包 Skill 的《直播记录统一资料包 · 0.22.1》与源码
#   skill/scripts/recording_bundle.py、recorder_core.py、export_naming.py、
#   interaction_export.py、browser_delivery.py（未改插件，只读源码）。
# 真实产物：一个录制任务一个 ZIP
#   抖音_<房间名>_直播记录_YYYY-MM-DD_HH-mm-ss.zip
#   00_直播记录说明.md / 02_录屏说明与完整性.md / 03_直播录屏/ / 04_商品资料.md
#   05_直播互动/（直播互动记录.csv|.md + 完整性.json）
#   06_弹窗商品/（弹窗商品记录.json 等）
#   07_直播指标/（页面指标记录.csv）
#   data/（export_<session_id>.json、events.jsonl、room_metrics.jsonl、
#          sessions.jsonl、tasks.jsonl、segments.jsonl、gaps.jsonl）
#   视频：03_直播录屏/<package_name>_片段_001.ts …，合并副本 <package_name>_片段.mp4
#   package_name = 抖音_<店铺>_R<web_rid>_直播录制_<YYYYMMDD-HHMMSS>_B<batch12>
#
# 关键限制：包内**没有千川 room_id / advertiser_id**，只有抖音 web_rid
# （export_*.json 的 source_room_url 与文件名里的 _R<rid>_）。因此：
#   - 给了 advertiserId + roomId 才可能 matched；
#   - 只给 rid 一律 unmatched，只回候选（同一天按开播时间最近），不猜场次。
# ---------------------------------------------------------------------------

LIVE_BUNDLE_SOURCE = "plugin_brandbai_live"
LIVE_CATALOG_ID_TAG = "brandbai_live_catalog_identity"
# 真实视频文件名（2026-12-20 用户导出）：
# 抖音_开间KEIGAN旗舰店_R106743691017_直播录制_20261220-180502_Bd1edf379ffd6_片段_001.mp4
LIVE_SEGMENT_PATTERN = re.compile(r"_片段_(?P<index>\d{3})\.(?:mp4|ts)$", re.IGNORECASE)
LIVE_VIDEO_DIR = "03_直播录屏"
LIVE_INTERACTION_DIR = "05_直播互动"
LIVE_POPUP_DIR = "06_弹窗商品"
LIVE_METRICS_DIR = "07_直播指标"
LIVE_DATA_DIR = "data"
LIVE_ZIP_PATTERN = re.compile(
    r"^抖音_(?P<shop>.*)_直播记录_(?P<stamp>\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})\.zip$"
)
LIVE_RID_IN_NAME = re.compile(r"_R(?P<rid>\d{1,30})_直播录制_")
LIVE_SEGMENT_SUFFIX = "_片段"


class _BundleReader:
    """统一读「解压目录」和「原始 ZIP」：成员名一律用包内相对路径。"""

    def __init__(self, *, root: Path | None = None, archive=None, archive_path: Path | None = None):
        self.root = root
        self.archive = archive
        self.archive_path = archive_path
        self._names = (
            [info.filename for info in archive.infolist() if not info.is_dir()]
            if archive is not None
            else [item.relative_to(root).as_posix() for item in root.rglob("*") if item.is_file()]
        )

    @property
    def names(self) -> list[str]:
        return self._names

    def _rel(self, name: str) -> str:
        if name in self._names:
            return name
        for candidate in self._names:
            if candidate.endswith("/" + name):
                return candidate
        return name

    def read_text(self, name: str) -> str:
        rel = self._rel(name)
        if rel not in self._names:
            return ""
        if self.archive is not None:
            with self.archive.open(rel) as handle:
                return handle.read(2 * 1024 * 1024).decode("utf-8", "replace")
        return (self.root / rel).read_text(encoding="utf-8", errors="replace")

    def read_json(self, name: str, fallback=None):
        try:
            return json.loads(self.read_text(name))
        except (ValueError, TypeError):
            return fallback

    def read_jsonl(self, name: str, limit: int = 20000) -> list[dict]:
        rows: list[dict] = []
        for line in self.read_text(name).splitlines()[:limit]:
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                rows.append(item)
        return rows

    def find(self, predicate) -> list[str]:
        return [name for name in self._names if predicate(name)]

    def fingerprint(self) -> str:
        """整包指纹：目录用「相对路径+大小」，ZIP 用成员 CRC（不读 GB 级视频本体）。"""
        if self.archive is not None:
            parts = [
                f"{info.filename}:{info.CRC}:{info.file_size}"
                for info in sorted(self.archive.infolist(), key=lambda i: i.filename)
                if not info.is_dir()
            ]
            seed = f"{LIVE_BUNDLE_SOURCE}_zip|{self.archive_path.name if self.archive_path else ''}|"
        else:
            parts = [
                f"{name}:{(self.root / name).stat().st_size}"
                for name in sorted(self._names)
            ]
            seed = f"{LIVE_BUNDLE_SOURCE}_dir|{self.root.name}|"
        return hashlib.sha256((seed + "|".join(parts)).encode("utf-8")).hexdigest()


def is_live_bundle_dir(path: Path) -> bool:
    path = Path(path)
    if not path.is_dir():
        return False
    return (path / LIVE_VIDEO_DIR).is_dir() or (path / LIVE_INTERACTION_DIR).is_dir()


def is_live_bundle_zip(path: Path) -> bool:
    path = Path(path)
    if not path.is_file() or path.suffix.lower() != ".zip":
        return False
    if LIVE_ZIP_PATTERN.match(path.name):
        return True
    try:
        with zipfile.ZipFile(path) as archive:
            return any(
                name.endswith("/" + LIVE_VIDEO_DIR + "/") or ("/" + LIVE_VIDEO_DIR + "/") in name
                or name.endswith("/" + LIVE_INTERACTION_DIR + "/")
                for name in archive.namelist()
            )
    except (OSError, zipfile.BadZipFile):
        return False


def _bj_iso(raw) -> datetime | None:
    """包内时间是北京时间 ISO（可能带 +08:00），统一转成 naive 北京时间。"""
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return _parse_bj(text)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone(timedelta(hours=8))).replace(tzinfo=None)
    return parsed


def _last_jsonl(reader: _BundleReader, name: str) -> dict:
    rows = reader.read_jsonl(name)
    return rows[-1] if rows else {}


def _count_csv(reader: _BundleReader, name: str, key: str, value: str) -> int:
    """按表头找列名再计数（真实表头：类型=可见评论 / 页面指标）。"""
    text = reader.read_text(name)
    if not text:
        return 0
    import csv
    import io

    rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
    if not rows:
        return 0
    header = [cell.strip() for cell in rows[0]]
    if key not in header:
        return 0
    index = header.index(key)
    total = 0
    for row in rows[1:]:
        if len(row) > index and row[index].strip() == value:
            total += 1
    return total


def _online_from_text(text: str) -> dict:
    """页面指标记录.csv 的「内容」列是中文句子：在线人数：45；点赞展示：248本场点赞。"""
    result: dict = {}
    if not text:
        return result
    match = re.search(r"在线人数[：:]\s*(\d+)", text)
    if match:
        result["onlineViewers"] = int(match.group(1))
    match = re.search(r"点赞展示[：:]\s*(\d+)", text)
    if match:
        result["likes"] = int(match.group(1))
    return result


def parse_live_bundle(path: Path) -> dict:
    """解析资料包（目录或 ZIP），只读元数据与文件清单，不读视频内容。

    真实样例核对（2026-12-20，用户导出）：`05_直播互动/完整性.json` 的字段名
    确认为 `task_started_at` 且带 `+08:00`；`页面指标记录.csv` 的在线人数写在
    「内容」列的中文句子里；`data/room_metrics.jsonl` 的 `payload.online_viewers`
    才是数值快照；`data/tasks.jsonl` 的 `room_id` 是抖音 web_rid（不是千川 room_id）。
    """
    path = Path(path)
    if path.is_dir():
        reader = _BundleReader(root=path)
        archive = None
    else:
        archive = zipfile.ZipFile(path)
        reader = _BundleReader(archive=archive, archive_path=path)

    try:
        exports = [
            reader.read_json(name, {})
            for name in reader.find(lambda n: "/data/export_" in f"/{n}" and n.endswith(".json"))
        ]
        exports = [item for item in exports if isinstance(item, dict)]
        recordings = [item for item in exports if item.get("material_type") == "recording"]
        primary = recordings[0] if recordings else (exports[0] if exports else {})

        tasks = _last_jsonl(reader, f"{LIVE_DATA_DIR}/tasks.jsonl")
        progress = reader.read_json(f"{LIVE_DATA_DIR}/recording_progress.json", {}) or {}
        bundle_meta = reader.read_json(f"{LIVE_DATA_DIR}/recording_bundle.json", {}) or {}
        delivery = reader.read_json("交付状态.json", {}) or {}
        integrity = reader.read_json(f"{LIVE_INTERACTION_DIR}/完整性.json", {}) or {}

        # web_rid：真实样例里 tasks.jsonl 的 room_id 就是抖音直播间号
        web_rid = ""
        task_room_id = str(tasks.get("room_id") or "").strip()
        if re.fullmatch(r"\d{1,30}", task_room_id):
            web_rid = task_room_id
        room_url = str(primary.get("source_room_url") or tasks.get("canonical_room_url") or "")
        if not web_rid:
            rid_match = re.search(r"/(\d{1,30})(?:[/?]|$)", room_url)
            if rid_match:
                web_rid = rid_match.group(1)

        videos = reader.find(lambda n: n.startswith(LIVE_VIDEO_DIR + "/"))
        mp4 = sorted(name for name in videos if name.lower().endswith(".mp4"))
        ts = sorted(name for name in videos if name.lower().endswith(".ts"))
        split_enabled = bool(tasks.get("split_enabled"))
        if mp4:
            # 未拆分：mp4 与 ts 是同一份内容，只登记 mp4（不重复计体积）
            video_members = mp4 if (split_enabled and len(mp4) > 1) else [
                max(mp4, key=lambda n: _member_size(reader, n))
            ]
            video_raw = False
        elif ts:
            video_members = ts if (split_enabled and len(ts) > 1) else [ts[0]]
            video_raw = True
        else:
            video_members = []
            video_raw = False
        if not web_rid and video_members:
            name_match = LIVE_RID_IN_NAME.search(Path(video_members[0]).name)
            if name_match:
                web_rid = name_match.group("rid")

        events = reader.read_jsonl(f"{LIVE_DATA_DIR}/events.jsonl")
        started = next(
            (item.get("timestamp") for item in events if item.get("event_type") == "recording_started"),
            None,
        )
        stopped = next(
            (
                item.get("timestamp")
                for item in reversed(events)
                if item.get("event_type") in ("recording_stopped", "recording_finished")
            ),
            None,
        )
        recorded_start = (
            _bj_iso(started)
            or _bj_iso(integrity.get("task_started_at"))
            or _bj_iso(primary.get("observed_at"))
        )
        recorded_end = _bj_iso(stopped)
        duration = progress.get("media_seconds")
        try:
            duration = float(duration) if duration is not None else None
        except (TypeError, ValueError):
            duration = None

        comments = next(
            (
                name
                for name in reader.find(lambda n: n.startswith(LIVE_INTERACTION_DIR + "/"))
                if name.endswith(".csv")
            ),
            next(
                (
                    name
                    for name in reader.find(lambda n: n.startswith(LIVE_INTERACTION_DIR + "/"))
                    if name.endswith(".md") and "直播互动记录" in name
                ),
                "",
            ),
        )
        metrics = next(
            (
                name
                for name in reader.find(lambda n: n.startswith(LIVE_METRICS_DIR + "/"))
                if name.endswith(".csv")
            ),
            f"{LIVE_DATA_DIR}/room_metrics.jsonl"
            if f"{LIVE_DATA_DIR}/room_metrics.jsonl" in reader.names
            else "",
        )
        popups = next(
            (
                name
                for name in reader.find(lambda n: n.startswith(LIVE_POPUP_DIR + "/"))
                if name.endswith(".json") and "弹窗商品记录" in name
            ),
            next(
                (
                    name
                    for name in reader.find(lambda n: n.startswith(LIVE_POPUP_DIR + "/"))
                    if name.endswith(".csv")
                ),
                "",
            ),
        )
        thumbs = next(
            (
                name
                for name in reader.find(lambda n: n.startswith(LIVE_POPUP_DIR + "/"))
                if name.endswith("缩略图下载清单.json")
            ),
            "",
        )

        display_filename = str(bundle_meta.get("display_filename") or "")
        shop_name = str(primary.get("shop_name") or "").strip()
        if not shop_name and display_filename:
            parsed_name = LIVE_ZIP_PATTERN.match(
                display_filename if display_filename.lower().endswith(".zip") else display_filename + ".zip"
            )
            if parsed_name:
                shop_name = parsed_name.group("shop")
        if not shop_name:
            shop_name = str(tasks.get("streamer_name") or "").strip()

        # 统计（只做计数与数值提取，不搬内容；单位/口径按插件原样）
        snapshot = next(
            (
                row
                for row in reversed(reader.read_jsonl(f"{LIVE_DATA_DIR}/room_metrics.jsonl"))
                if row.get("event_type") == "room_snapshot"
            ),
            {},
        )
        payload = snapshot.get("payload") if isinstance(snapshot.get("payload"), dict) else {}
        metrics_text = ""
        if metrics.endswith(".csv"):
            metrics_text = reader.read_text(metrics)
        online = _online_from_text(metrics_text)
        popup_json = (
            reader.read_json(f"{LIVE_POPUP_DIR}/弹窗商品记录.json", {}) if thumbs or popups else {}
        ) or {}
        stats = {
            "commentVisible": _count_csv(reader, comments, "类型", "可见评论") if comments else 0,
            "metricsSamples": _count_csv(reader, metrics, "类型", "页面指标") if metrics else 0,
            "onlineViewers": payload.get("online_viewers")
            if isinstance(payload.get("online_viewers"), (int, float))
            else online.get("onlineViewers"),
            "likes": payload.get("likes_count") if isinstance(payload.get("likes_count"), (int, float)) else online.get("likes"),
            "popupGroups": popup_json.get("observation_group_count")
            if isinstance(popup_json.get("observation_group_count"), int)
            else 0,
        }

        identity_sources = "|".join(
            [
                str(progress.get("task_id") or integrity.get("task_id") or ""),
                str(progress.get("session_id") or primary.get("session_id") or ""),
                display_filename or path.name,
            ]
        )
        checksum = (
            hashlib.sha256((f"{LIVE_BUNDLE_SOURCE}_id|{identity_sources}").encode("utf-8")).hexdigest()
            if identity_sources.strip("|")
            else reader.fingerprint()
        )
        return {
            "bundle": True,
            "path": str(path),
            "name": path.stem if path.is_file() else path.name,
            "kind": "zip" if path.is_file() else "dir",
            "shopName": shop_name,
            "streamerName": str(tasks.get("streamer_name") or ""),
            "webRid": web_rid,
            "roomUrl": room_url,
            "exportId": str(primary.get("export_id") or ""),
            "sessionId": str(progress.get("session_id") or primary.get("session_id") or ""),
            "taskId": str(progress.get("task_id") or integrity.get("task_id") or ""),
            "packageName": str(primary.get("package_name") or ""),
            "displayFilename": display_filename,
            "recordedStart": recorded_start,
            "recordedEnd": recorded_end,
            "duration": duration,
            "splitEnabled": split_enabled,
            "retainOriginal": bool(tasks.get("retain_original")),
            "videoMembers": video_members,
            "videoPrimary": video_members[0] if video_members else "",
            "videoRaw": video_raw,
            "videoSegmentIndexes": [
                int(match.group("index"))
                for match in (
                    LIVE_SEGMENT_PATTERN.search(Path(name).name) for name in video_members
                )
                if match
            ],
            "hasVideo": bool(video_members),
            "commentsMember": comments,
            "metricsMember": metrics,
            "popupsMember": popups,
            "thumbsMember": thumbs,
            "hasIntegrity": bool(integrity),
            "deliveryStatus": str(delivery.get("material_status") or ""),
            "memberCount": len(reader.names),
            "stats": stats,
            "checksum": checksum,
        }
    finally:
        if archive is not None:
            archive.close()


def _member_size(reader: _BundleReader, name: str) -> int:
    if reader.archive is not None:
        try:
            return reader.archive.getinfo(name).file_size
        except KeyError:
            return 0
    return (reader.root / name).stat().st_size if reader.root else 0


def import_live_bundle(
    db, path: Path, *, advertiser_id: str = "", room_id: str = "", origin: str = "scan"
) -> dict:
    """导入一份 BrandBAI 直播资料包（目录或 ZIP）：无 room_id 一律 unmatched。

    支持「无视频资料包」：缺 03_直播录屏 时仍导入，评论/指标/商品照常入库，
    响应 videoMissing=true；时长取 recording_progress.json 的 media_seconds。
    """
    path = Path(path)
    parsed = parse_live_bundle(path)
    if not parsed.get("bundle"):
        raise ManifestError("path", "不是 BrandBAI 直播记录资料包")
    is_zip = parsed["kind"] == "zip"
    base_dir = path.parent if is_zip else path

    def rel(member: str) -> str:
        return path.name if is_zip else member

    assets: list[dict] = []
    meta_by_type: dict[str, dict] = {}
    for index, member in enumerate(parsed["videoMembers"]):
        assets.append(
            {
                "type": "video",
                "file": rel(member),
                "meta": {
                    "zipMember": member,
                    "packedInZip": is_zip,
                    "videoIndex": index,
                    "videoPrimary": index == 0,
                    "split": bool(parsed["splitEnabled"]),
                    "raw": bool(parsed["videoRaw"]),
                },
            }
        )
    for asset_type, member in (
        ("comments", parsed["commentsMember"]),
        ("online_count", parsed["metricsMember"]),
        ("product_zip", parsed["popupsMember"]),
    ):
        if member:
            assets.append(
                {
                    "type": asset_type,
                    "file": rel(member),
                    "meta": {"zipMember": member, "packedInZip": is_zip},
                }
            )
    if parsed["thumbsMember"]:
        assets.append(
            {
                "type": "product_zip",
                "file": rel(parsed["thumbsMember"]),
                "meta": {
                    "zipMember": parsed["thumbsMember"],
                    "packedInZip": is_zip,
                    "kind": "thumbnails",
                },
            }
        )
    if not assets:
        raise ManifestError("assets", "资料包里没有可识别的录屏/评论/指标/商品文件")

    manifest = {
        "advertiser_id": advertiser_id or "",
        "room_id": room_id or "",
        "source": LIVE_BUNDLE_SOURCE,
        "recorded_start": parsed["recordedStart"].strftime("%Y-%m-%d %H:%M:%S")
        if parsed["recordedStart"]
        else "",
        "recorded_end": parsed["recordedEnd"].strftime("%Y-%m-%d %H:%M:%S")
        if parsed["recordedEnd"]
        else "",
        "duration": parsed["duration"],
        "assets": assets,
    }
    if is_zip:
        # 资产路径指向 ZIP 本身；真实成员在 meta.zipMember 里，后端不解压
        manifest["assets"] = [
            {**item, "file": path.name} for item in assets
        ]

    note = (
        f"BrandBAI 资料包：web_rid={parsed['webRid'] or '未知'} "
        f"店铺={parsed['shopName'] or '未知'}"
        + ("；无视频文件（仅数据）" if not parsed["hasVideo"] else "")
    )
    result = import_recording(
        db,
        manifest,
        base_dir,
        origin=origin,
        checksum_override=parsed["checksum"],
        subject_id=(f"R{parsed['webRid']}" if parsed["webRid"] else "")[:64],
        subject_kind="web_rid",
        extra_note=note,
        with_candidates=True,
        label_name=parsed["displayFilename"] or path.name,
        supplement_assets=True,
    )
    result.update(
        {
            "bundle": True,
            "bundleKind": parsed["kind"],
            "bundleName": parsed["name"],
            "displayFilename": parsed["displayFilename"],
            "shopName": parsed["shopName"],
            "webRid": parsed["webRid"],
            "recordedStart": _iso(_to_utc(parsed["recordedStart"]))
            if parsed["recordedStart"]
            else None,
            "recordedEnd": _iso(_to_utc(parsed["recordedEnd"]))
            if parsed["recordedEnd"]
            else None,
            "durationSeconds": parsed["duration"],
            "videoMissing": not parsed["hasVideo"],
            "videoCount": len(parsed["videoMembers"]),
            "videoPrimary": parsed["videoPrimary"],
            "videoMembers": parsed["videoMembers"],
            "videoSegmentIndexes": parsed["videoSegmentIndexes"],
            "splitEnabled": parsed["splitEnabled"],
            "deliveryStatus": parsed["deliveryStatus"],
            "stats": parsed["stats"],
            "members": {
                "video": parsed["videoMembers"],
                "comments": parsed["commentsMember"],
                "onlineCount": parsed["metricsMember"],
                "products": parsed["popupsMember"],
                "thumbnails": parsed["thumbsMember"],
            },
        }
    )
    return result


# ---------------------------------------------------------------------------
# 查询 / 绑定 / 片段 / 画像 / 主播
# ---------------------------------------------------------------------------


def recording_dto(db, row: LiveRecording, *, with_assets: bool = False) -> dict:
    dto = {
        "id": row.id,
        "advertiserId": row.advertiser_id,
        "roomId": row.room_id,
        "statDate": row.stat_date.isoformat() if row.stat_date else None,
        "source": row.source,
        "fileName": row.file_name,
        "size": row.size,
        "duration": row.duration,
        "recordedStart": _iso(row.recorded_start),
        "recordedEnd": _iso(row.recorded_end),
        "status": row.status,
        "matchStatus": row.match_status,
        "matchNote": row.match_note,
        "subjectId": row.subject_id,
        "subjectKind": row.subject_kind,
        "checksum": row.checksum,
        "analysisVersion": row.analysis_version,
        "importedAt": _iso(row.imported_at),
        # 不返回 file_path：视频路径不对外直出
        "fileNameOnly": row.file_name or (Path(row.file_path).name if row.file_path else ""),
    }
    if with_assets:
        assets = db.scalars(
            select(LiveRecordingAsset).where(LiveRecordingAsset.recording_id == row.id)
        ).all()
        dto["assets"] = [
            {
                "assetType": item.asset_type,
                "fileName": item.file_name,
                "size": item.size,
                "meta": _json_obj(item.meta_json),
            }
            for item in assets
        ]
        segments = db.scalars(
            select(LiveRecordingSegment)
            .where(LiveRecordingSegment.recording_id == row.id)
            .order_by(LiveRecordingSegment.start_sec)
        ).all()
        dto["segments"] = [segment_dto(item) for item in segments]
        dto["segmentCount"] = len(segments)
        # 只给数据没有视频的资料包：detail 里显式标出来，前端不必自己数
        dto["videoCount"] = sum(1 for item in assets if item.asset_type == "video")
        dto["videoMissing"] = dto["videoCount"] == 0
    return dto


def segment_dto(row: LiveRecordingSegment) -> dict:
    return {
        "startSec": row.start_sec,
        "endSec": row.end_sec,
        "hostId": row.host_id,
        "segmentType": row.segment_type,
        "productId": row.product_id,
        "transcript": row.transcript,
        "tags": _json_obj(row.tags_json, default=[]),
        "confidence": row.confidence,
        "analysisVersion": row.analysis_version,
    }


def list_recordings(
    db,
    advertiser_ids: list[str],
    *,
    room_id: str = "",
    page: int = 1,
    page_size: int = 20,
    include_unmatched: bool = True,
) -> dict:
    conditions = []
    if advertiser_ids:
        if include_unmatched:
            conditions.append(
                (LiveRecording.advertiser_id.in_(advertiser_ids))
                | (LiveRecording.advertiser_id == "")
            )
        else:
            conditions.append(LiveRecording.advertiser_id.in_(advertiser_ids))
    if room_id:
        conditions.append(LiveRecording.room_id == room_id)
    count_query = select(func.count()).select_from(LiveRecording)
    rows_query = select(LiveRecording)
    for cond in conditions:
        count_query = count_query.where(cond)
        rows_query = rows_query.where(cond)
    total = db.scalar(count_query) or 0
    rows = db.scalars(
        rows_query.order_by(LiveRecording.imported_at.desc(), LiveRecording.id.desc())
        .offset(max(page - 1, 0) * page_size)
        .limit(page_size)
    ).all()
    return {
        "total": total,
        "page": page,
        "pageSize": page_size,
        "items": [recording_dto(db, row) for row in rows],
    }


def get_recording(db, recording_id: int) -> LiveRecording | None:
    return db.get(LiveRecording, recording_id)


def match_recording(
    db, recording_id: int, advertiser_id: str, room_id: str
) -> dict:
    row = db.get(LiveRecording, recording_id)
    if row is None:
        raise LookupError("录屏不存在")
    matched, note, stat_date = _match_session(db, advertiser_id, room_id, row.recorded_start)
    if not matched:
        raise ManifestError("room_id", note)

    def apply() -> None:
        row.advertiser_id = advertiser_id
        row.room_id = room_id
        row.stat_date = stat_date
        row.match_status = "matched"
        row.match_note = "人工绑定"
        row.updated_at = utcnow()

    if not run_write(db, apply, label="录屏绑定场次"):
        raise RuntimeError("绑定写库失败")
    return {"id": recording_id, "matchStatus": "matched", "statDate": _iso_date(stat_date)}


def replace_segments(db, recording_id: int, payload: dict) -> dict:
    """外部 AI 拆解 JSON → 幂等替换（按 analysis_version 整体替换）。"""
    row = db.get(LiveRecording, recording_id)
    if row is None:
        raise LookupError("录屏不存在")
    version = str(payload.get("analysisVersion") or payload.get("analysis_version") or "").strip()
    if not version:
        raise ManifestError("analysisVersion", "必填（用于版本隔离，重复写同版本幂等替换）")
    raw_segments = payload.get("segments")
    if not isinstance(raw_segments, list):
        raise ManifestError("segments", "必须是数组")
    if len(raw_segments) > MAX_SEGMENTS_PER_BATCH:
        raise ManifestError("segments", f"单次最多 {MAX_SEGMENTS_PER_BATCH} 条")
    validated: list[dict] = []
    for index, item in enumerate(raw_segments):
        if not isinstance(item, dict):
            raise ManifestError(f"segments[{index}]", "必须是对象")
        start = _float(item.get("start_sec", item.get("start")), f"segments[{index}].start")
        end = _float(item.get("end_sec", item.get("end")), f"segments[{index}].end")
        if end <= start:
            raise ManifestError(f"segments[{index}].end", "必须大于 start")
        segment_type = str(item.get("type") or item.get("segment_type") or "other")
        if segment_type not in SEGMENT_TYPES:
            raise ManifestError(
                f"segments[{index}].type", f"只支持 {'/'.join(SEGMENT_TYPES)}"
            )
        confidence = item.get("confidence")
        if confidence is not None:
            confidence = _float(confidence, f"segments[{index}].confidence")
            if confidence < 0 or confidence > 1:
                raise ManifestError(f"segments[{index}].confidence", "必须在 0~1")
        tags = item.get("tags") or []
        if not isinstance(tags, list):
            raise ManifestError(f"segments[{index}].tags", "必须是数组")
        validated.append(
            {
                "start_sec": start,
                "end_sec": end,
                "host_id": str(item.get("host_id") or item.get("host") or "")[:64],
                "segment_type": segment_type,
                "product_id": str(item.get("product_id") or item.get("productId") or "")[:64],
                "transcript": str(item.get("transcript") or "")[:MAX_TRANSCRIPT_CHARS],
                "tags_json": json.dumps(tags, ensure_ascii=False)[:4000],
                "confidence": confidence,
            }
        )

    def apply() -> None:
        db.execute(
            delete(LiveRecordingSegment).where(
                LiveRecordingSegment.recording_id == recording_id,
                LiveRecordingSegment.analysis_version == version,
            )
        )
        for item in validated:
            db.add(LiveRecordingSegment(recording_id=recording_id, analysis_version=version, **item))
        row.analysis_version = version
        row.status = "analyzed" if validated else "imported"
        row.updated_at = utcnow()

    if not run_write(db, apply, label="录屏片段替换"):
        raise RuntimeError("片段写库失败")
    return {
        "recordingId": recording_id,
        "analysisVersion": version,
        "written": len(validated),
        "status": row.status,
    }


def recording_summary(db, advertiser_id: str, room_id: str) -> dict:
    """场次详情轻量字段：条数 / 最近导入时间 / 拆解状态，不读视频、不返路径。"""
    rows = db.execute(
        select(
            func.count(LiveRecording.id),
            func.max(LiveRecording.imported_at),
        ).where(
            LiveRecording.advertiser_id == advertiser_id,
            LiveRecording.room_id == room_id,
        )
    ).one()
    count = int(rows[0] or 0)
    latest = rows[1]
    statuses = set(
        db.scalars(
            select(LiveRecording.status).where(
                LiveRecording.advertiser_id == advertiser_id,
                LiveRecording.room_id == room_id,
            )
        ).all()
    )
    if "analyzed" in statuses:
        analysis = "analyzed"
    elif "analyzing" in statuses:
        analysis = "analyzing"
    elif "failed" in statuses:
        analysis = "failed"
    elif statuses:
        analysis = "imported"
    else:
        analysis = "none"
    return {
        "recordingsCount": count,
        "latestRecordingAt": _iso(latest),
        "analysisStatus": analysis,
    }


def _tags(value) -> list[str]:
    """主播标签：接受数组或 JSON 字符串，去空、限长、最多 20 个。"""
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return []
        try:
            value = json.loads(raw)
        except ValueError:
            value = [raw]
    if not isinstance(value, (list, tuple)):
        return []
    items = [str(item).strip()[:64] for item in value if str(item).strip()]
    return items[:20]


def _normalize_host_status(value) -> str:
    """主播状态归一：库里只存 active/inactive；前端历史值 disabled 兼容为 inactive。"""
    raw = str(value or "").strip().lower()
    if not raw:
        return ""
    if raw == "disabled":
        return "inactive"
    if raw not in ("active", "inactive"):
        raise ManifestError("status", "只支持 active / inactive（disabled 兼容为 inactive）")
    return raw


def upsert_host(db, payload: dict) -> dict:
    host_id = str(payload.get("hostId") or payload.get("host_id") or "").strip()
    if not host_id:
        raise ManifestError("hostId", "必填")
    if len(host_id) > 64:
        raise ManifestError("hostId", "最长 64")
    row = db.get(LiveHost, host_id)
    created = row is None
    if row is None:
        row = LiveHost(host_id=host_id)

    status = _normalize_host_status(payload.get("status"))

    def apply() -> None:
        if created:
            db.add(row)
        row.name = str(payload.get("name") or "")[:128]
        row.aliases = ",".join(_str_list(payload.get("aliases")))[:400]
        row.advertiser_ids = ",".join(_str_list(payload.get("advertiserIds")))[:400]
        row.enabled = bool(payload.get("enabled", True))
        if "avatarUrl" in payload or "avatar_url" in payload:
            row.avatar_url = str(
                payload.get("avatarUrl") or payload.get("avatar_url") or ""
            )[:512]
        if "bio" in payload:
            row.bio = str(payload.get("bio") or "")[:400]
        if "tags" in payload or "tagsJson" in payload:
            row.tags_json = json.dumps(
                _tags(payload.get("tags") if "tags" in payload else payload.get("tagsJson")),
                ensure_ascii=False,
            )
        if status:
            row.status = status
        row.note = str(payload.get("note") or "")[:400]
        row.updated_at = utcnow()

    if not run_write(db, apply, label="主播台账写入"):
        raise RuntimeError("主播写库失败")
    return host_dto(row)


def host_dto(row: LiveHost) -> dict:
    return {
        "hostId": row.host_id,
        "name": row.name,
        "aliases": [item for item in (row.aliases or "").split(",") if item],
        "advertiserIds": [item for item in (row.advertiser_ids or "").split(",") if item],
        "enabled": bool(row.enabled),
        "avatarUrl": row.avatar_url or "",
        "bio": row.bio or "",
        "tags": _tags(row.tags_json),
        "status": row.status or "active",
        "note": row.note,
        "createdAt": _iso(row.created_at),
        "updatedAt": _iso(row.updated_at),
    }


def get_host(db, host_id: str) -> dict:
    row = db.get(LiveHost, host_id)
    if row is None:
        raise LookupError("主播不存在")
    return host_dto(row)


def update_host(db, host_id: str, payload: dict) -> dict:
    """主播信息库部分更新：只改传入字段，不动 host_id。"""
    row = db.get(LiveHost, host_id)
    if row is None:
        raise LookupError("主播不存在")
    if "status" in payload:
        status = _normalize_host_status(payload.get("status"))
        if not status:
            raise ManifestError("status", "只支持 active / inactive")

    def apply() -> None:
        if "name" in payload:
            row.name = str(payload.get("name") or "")[:128]
        if "aliases" in payload:
            row.aliases = ",".join(_str_list(payload.get("aliases")))[:400]
        if "advertiserIds" in payload:
            row.advertiser_ids = ",".join(_str_list(payload.get("advertiserIds")))[:400]
        if "enabled" in payload:
            row.enabled = bool(payload.get("enabled"))
        if "avatarUrl" in payload or "avatar_url" in payload:
            row.avatar_url = str(
                payload.get("avatarUrl") or payload.get("avatar_url") or ""
            )[:512]
        if "bio" in payload:
            row.bio = str(payload.get("bio") or "")[:400]
        if "tags" in payload or "tagsJson" in payload:
            row.tags_json = json.dumps(
                _tags(payload.get("tags") if "tags" in payload else payload.get("tagsJson")),
                ensure_ascii=False,
            )
        if "status" in payload:
            row.status = status
        if "note" in payload:
            row.note = str(payload.get("note") or "")[:400]
        row.updated_at = utcnow()

    if not run_write(db, apply, label="主播台账更新"):
        raise RuntimeError("主播写库失败")
    return host_dto(row)


def disable_host(db, host_id: str) -> dict:
    """停用主播：status=inactive，同时关闭 enabled，避免继续参与录屏匹配。"""
    row = db.get(LiveHost, host_id)
    if row is None:
        raise LookupError("主播不存在")

    def apply() -> None:
        row.status = "inactive"
        row.enabled = False
        row.updated_at = utcnow()

    if not run_write(db, apply, label="主播停用"):
        raise RuntimeError("主播写库失败")
    return host_dto(row)


def list_hosts(db, *, enabled_only: bool = False) -> list[dict]:
    query = select(LiveHost).order_by(LiveHost.host_id)
    if enabled_only:
        query = query.where(LiveHost.enabled.is_(True))
    return [host_dto(row) for row in db.scalars(query).all()]


def create_schedule(db, payload: dict) -> dict:
    advertiser_id = str(payload.get("advertiserId") or payload.get("advertiser_id") or "").strip()
    if not advertiser_id:
        raise ManifestError("advertiserId", "必填")
    stat_date = payload.get("date") or payload.get("statDate")
    parsed_date = _parse_bj(stat_date)
    if parsed_date is None:
        raise ManifestError("date", "必填，格式 YYYY-MM-DD")
    start = _parse_bj(payload.get("start") or payload.get("startAt"))
    if start is None:
        raise ManifestError("start", "必填，格式 YYYY-MM-DD HH:MM:SS（北京时间）")
    end = _parse_bj(payload.get("end") or payload.get("endAt"))
    if end is not None and end < start:
        raise ManifestError("end", "不能早于 start")
    host_id = str(payload.get("hostId") or payload.get("host_id") or "").strip()
    source = str(payload.get("source") or "manual")
    if source not in ("manual", "inferred"):
        raise ManifestError("source", "只支持 manual / inferred")
    row = LiveHostSchedule(
        advertiser_id=advertiser_id,
        stat_date=parsed_date.date(),
        start_at=_to_utc(start),
        end_at=_to_utc(end),
        host_id=host_id[:64],
        source=source,
        note=str(payload.get("note") or "")[:400],
    )

    def apply() -> None:
        db.add(row)

    if not run_write(db, apply, label="主播排班写入"):
        raise RuntimeError("排班写库失败")
    return schedule_dto(row)


def schedule_dto(row: LiveHostSchedule) -> dict:
    return {
        "id": row.id,
        "advertiserId": row.advertiser_id,
        "date": row.stat_date.isoformat(),
        "start": _bj_text(row.start_at),
        "end": _bj_text(row.end_at),
        "hostId": row.host_id,
        "source": row.source,
        "note": row.note,
    }


def list_schedules(
    db, advertiser_ids: list[str], start_date: date | None = None, end_date: date | None = None
) -> list[dict]:
    query = select(LiveHostSchedule)
    if advertiser_ids:
        query = query.where(LiveHostSchedule.advertiser_id.in_(advertiser_ids))
    if start_date is not None:
        query = query.where(LiveHostSchedule.stat_date >= start_date)
    if end_date is not None:
        query = query.where(LiveHostSchedule.stat_date <= end_date)
    rows = db.scalars(
        query.order_by(LiveHostSchedule.stat_date.desc(), LiveHostSchedule.start_at)
    ).all()
    return [schedule_dto(row) for row in rows]


def write_persona(db, payload: dict) -> dict:
    scope = str(payload.get("scope") or "").strip()
    if scope not in PERSONA_SCOPES:
        raise ManifestError("scope", f"只支持 {'/'.join(PERSONA_SCOPES)}")
    scope_id = str(payload.get("scopeId") or payload.get("scope_id") or "").strip()
    if not scope_id:
        raise ManifestError("scopeId", "必填")
    source = str(payload.get("source") or "ai_inferred")
    if source not in PERSONA_SOURCES:
        raise ManifestError("source", f"只支持 {'/'.join(PERSONA_SOURCES)}")
    dimensions = payload.get("dimensions")
    if not isinstance(dimensions, (dict, list)):
        raise ManifestError("dimensions", "必须是对象或数组")
    confidence = payload.get("confidence")
    if confidence is not None:
        confidence = _float(confidence, "confidence")
        if confidence < 0 or confidence > 1:
            raise ManifestError("confidence", "必须在 0~1")
    row = DimPersonaProfile(
        scope=scope,
        scope_id=scope_id[:64],
        source=source,
        dimensions_json=json.dumps(dimensions, ensure_ascii=False)[:20000],
        confidence=confidence,
        inputs_json=json.dumps(payload.get("inputs") or {}, ensure_ascii=False)[:8000],
        model_version=str(payload.get("modelVersion") or payload.get("model_version") or "")[:64],
        created_at=utcnow(),
    )

    def apply() -> None:
        db.add(row)

    if not run_write(db, apply, label="画像版本写入"):
        raise RuntimeError("画像写库失败")
    return persona_dto(row)


def persona_dto(row: DimPersonaProfile) -> dict:
    return {
        "id": row.id,
        "scope": row.scope,
        "scopeId": row.scope_id,
        "source": row.source,
        "dimensions": _json_obj(row.dimensions_json),
        "confidence": row.confidence,
        "inputs": _json_obj(row.inputs_json),
        "modelVersion": row.model_version,
        "createdAt": _iso(row.created_at),
    }


def latest_persona(db, scope: str, scope_id: str) -> dict | None:
    if scope not in PERSONA_SCOPES:
        raise ManifestError("scope", f"只支持 {'/'.join(PERSONA_SCOPES)}")
    row = db.scalars(
        select(DimPersonaProfile)
        .where(DimPersonaProfile.scope == scope, DimPersonaProfile.scope_id == scope_id)
        .order_by(DimPersonaProfile.created_at.desc(), DimPersonaProfile.id.desc())
    ).first()
    return persona_dto(row) if row else None


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _float(value, field: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ManifestError(field, "必须是数字") from exc


def _str_list(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    raise ManifestError("list", "必须是字符串或字符串数组")


def _json_obj(text, default=None):
    try:
        return json.loads(text or "")
    except (TypeError, ValueError):
        return {} if default is None else default


def _parse_utc_iso(text) -> datetime | None:
    """解析带时区的 ISO 字符串（如 exported_at 的 +00:00）为库内 UTC naive。"""
    raw = str(text or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed
    return parsed.astimezone(timezone.utc).replace(tzinfo=None)


def _loads(text, fallback):
    try:
        value = json.loads(text or "")
    except (ValueError, TypeError):
        return fallback
    return value if value is not None else fallback


def _iso(value: datetime | None) -> str | None:
    return value.isoformat(timespec="seconds") if value else None


def _iso_date(value: date | None) -> str | None:
    return value.isoformat() if value else None


def _bj_text(value: datetime | None) -> str:
    return (value + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S") if value else ""


__all__ = [
    "MANIFEST_NAME",
    "ManifestError",
    "normalize_manifest",
    "import_recording",
    "import_plugin_zip",
    "scan_import_dir",
    "parse_plugin_filename",
    "list_recordings",
    "recording_dto",
    "get_recording",
    "match_recording",
    "replace_segments",
    "recording_summary",
    "upsert_host",
    "list_hosts",
    "create_schedule",
    "list_schedules",
    "write_persona",
    "latest_persona",
    "sha256_file",
    "LIVE_BUNDLE_SOURCE",
    "parse_live_bundle",
    "import_live_bundle",
    "is_live_bundle_dir",
    "is_live_bundle_zip",
]


# ---------------------------------------------------------------------------
# 商品目录快照（BrandBAI「商品目录」独立流，source=plugin_brandbai_catalog）
# ---------------------------------------------------------------------------

CATALOG_SOURCE = "plugin_brandbai_catalog"
CATALOG_DATA_FILE = "商品编号目录.json"
CATALOG_EXPORT_FILE = "导出信息.json"
CATALOG_DOWNLOAD_FILE = "下载清单.json"
CATALOG_INDEX = 0


def is_product_catalog(path: str | Path) -> bool:
    """资料包是不是「直播间商品目录」：识别 商品编号目录.json / 导出信息.material_type。"""
    path = Path(path)
    try:
        if path.is_dir():
            if (path / CATALOG_DATA_FILE).is_file():
                return True
            export = path / CATALOG_EXPORT_FILE
            if export.is_file():
                meta = json.loads(export.read_text(encoding="utf-8", errors="replace") or "{}")
                return str(meta.get("material_type") or "") == "catalog"
            return False
        if not path.is_file() or path.suffix.lower() != ".zip":
            return False
        with zipfile.ZipFile(path) as archive:
            names = [info.filename for info in archive.infolist() if not info.is_dir()]
            if any(name.endswith("/" + CATALOG_DATA_FILE) or name == CATALOG_DATA_FILE for name in names):
                return True
            export_name = next(
                (name for name in names if name.endswith("/" + CATALOG_EXPORT_FILE) or name == CATALOG_EXPORT_FILE),
                "",
            )
            if not export_name:
                return False
            meta = json.loads(archive.read(export_name).decode("utf-8", "replace") or "{}")
            return str(meta.get("material_type") or "") == "catalog"
    except (OSError, ValueError, zipfile.BadZipFile):
        return False


def parse_product_catalog(path: str | Path) -> dict:
    """解析商品目录快照：目录或 ZIP 都支持（ZIP 成员名带 UTF-8 标志，Python 直读正常）。"""
    path = Path(path)
    archive = None
    if path.is_dir():
        reader = _BundleReader(root=path)
    else:
        archive = zipfile.ZipFile(path)
        reader = _BundleReader(archive=archive, archive_path=path)
    try:
        catalog = reader.read_json(CATALOG_DATA_FILE, {}) or {}
        export = reader.read_json(CATALOG_EXPORT_FILE, {}) or {}
        downloads = reader.read_json(CATALOG_DOWNLOAD_FILE, {}) or {}
        if not isinstance(catalog, dict) or not catalog:
            raise ManifestError("catalog", "商品编号目录.json 缺失或不是合法 JSON")
        rows = [item for item in (catalog.get("rows") or []) if isinstance(item, dict)]
        if not rows:
            raise ManifestError("rows", "商品目录没有任何条目")
        # assets 同时按 url（rows[].thumbnail 是原图直链）与本地 file 建索引，
        # 避免只按 file 建键导致缩略图映射不到（真实包里 url/file 一一对应）
        asset_items = [item for item in (catalog.get("assets") or []) if isinstance(item, dict)]
        assets: dict[str, dict] = {}
        for item in asset_items:
            for key in ("url", "file"):
                value = str(item.get(key) or "")
                if value and value not in assets:
                    assets[value] = item
        assets_by_file = {str(item.get("file") or ""): item for item in asset_items if item.get("file")}

        web_rid = ""
        room_url = str(catalog.get("room_url") or export.get("source_room_url") or "")
        rid_match = re.search(r"/(\d{1,30})(?:[/?]|$)", room_url)
        if rid_match:
            web_rid = rid_match.group(1)
        if not web_rid:
            label = str(export.get("entity_label") or "")
            label_match = re.fullmatch(r"R(\d{1,30})", label.strip())
            if label_match:
                web_rid = label_match.group(1)

        items: list[dict] = []
        for index, row in enumerate(rows):
            identity = row.get("product_identity") if isinstance(row.get("product_identity"), dict) else {}
            title = str(row.get("product_title") or "").strip()
            if not title:
                continue
            product_ref = str(row.get("product_ref") or identity.get("product_ref") or "")
            position = row.get("list_position")
            try:
                position = int(position) if position is not None else None
            except (TypeError, ValueError):
                position = None
            epoch_ms = row.get("observed_at_epoch_ms") or identity.get("observed_at_epoch_ms")
            observed_at = None
            if isinstance(epoch_ms, (int, float)):
                observed_at = datetime(1970, 1, 1) + timedelta(milliseconds=float(epoch_ms))
            thumbnail = str(row.get("thumbnail") or identity.get("product_url") or "")
            asset = assets.get(thumbnail) or assets_by_file.get(thumbnail) or {}
            items.append(
                {
                    "row_key": (product_ref or f"pos:{position if position is not None else index}")[:128],
                    "list_position": position,
                    "product_id": str(row.get("product_id") or identity.get("product_id") or "")[:64],
                    "product_ref": product_ref[:128],
                    "product_title": title[:512],
                    "display_price": str(row.get("display_price") or "")[:128],
                    "product_url": str(row.get("product_url") or "")[:1000],
                    "thumbnail_url": thumbnail[:1000],
                    "thumbnail_file": str(asset.get("file") or "")[:400],
                    "explaining": bool(row.get("explaining")),
                    "action_label": str(row.get("action_label") or "")[:64],
                    "entry_type": str(row.get("entry_type") or "")[:32],
                    "identity_status": str(identity.get("identity_status") or "")[:32],
                    "observed_at": observed_at,
                    "raw": row,
                }
            )
        package_name = str(catalog.get("version") or export.get("package_name") or path.stem)
        checksum_source = f"{LIVE_CATALOG_ID_TAG}|{export.get('export_id') or ''}|{package_name}"
        checksum = hashlib.sha256(checksum_source.encode("utf-8")).hexdigest()
        collected_at = _bj_iso(catalog.get("collected_at") or export.get("observed_at"))
        exported_at = _parse_utc_iso(export.get("exported_at"))
        return {
            "catalog": True,
            "path": str(path),
            "kind": "zip" if path.is_file() else "dir",
            "packageName": package_name,
            "webRid": web_rid,
            "roomUrl": room_url,
            "shopName": str(export.get("shop_name") or catalog.get("shop_name") or ""),
            "collectedAt": collected_at,
            "exportedAt": exported_at,
            "entryCount": len(items),
            "rawRowCount": len(rows),
            "assetCount": len(asset_items),
            "complete": bool(catalog.get("complete")),
            "stopReason": str(catalog.get("stop_reason") or ""),
            "identityPolicy": str(catalog.get("identity_policy") or ""),
            "coverage": catalog.get("number_coverage") or {},
            "downloadState": str(downloads.get("state") or ""),
            "items": items,
            "checksum": checksum,
        }
    finally:
        if archive is not None:
            archive.close()


def import_product_catalog(
    db, path: str | Path, *, advertiser_id: str = "", room_id: str = "", origin: str = "scan"
) -> dict:
    """导入商品目录快照：幂等（同账户+同 web_rid+同包名只落一次），不强挂场次。"""
    parsed = parse_product_catalog(path)
    existing = db.scalars(
        select(LiveProductCatalogSnapshot).where(
            LiveProductCatalogSnapshot.advertiser_id == advertiser_id,
            LiveProductCatalogSnapshot.web_rid == parsed["webRid"],
            LiveProductCatalogSnapshot.package_name == parsed["packageName"],
        )
    ).first()
    if existing is not None:
        return {
            "status": "exists",
            "kind": "catalog",
            "snapshotId": existing.id,
            "entryCount": existing.entry_count,
            "webRid": existing.web_rid,
            "checksum": existing.checksum,
        }

    holder: dict = {}

    def apply() -> None:
        snapshot = LiveProductCatalogSnapshot(
            advertiser_id=advertiser_id,
            room_id=room_id or "",
            web_rid=parsed["webRid"],
            shop_name=parsed["shopName"],
            package_name=parsed["packageName"],
            version=parsed["packageName"],
            source=CATALOG_SOURCE,
            file_path=parsed["path"],
            # parse 返回 naive 北京时间；库内统一 UTC
            collected_at=parsed["collectedAt"] - timedelta(hours=8)
            if parsed["collectedAt"]
            else None,
            exported_at=parsed["exportedAt"],
            entry_count=len(parsed["items"]),
            asset_count=parsed["assetCount"],
            complete=parsed["complete"],
            stop_reason=parsed["stopReason"],
            identity_policy=parsed["identityPolicy"],
            coverage_json=json.dumps(parsed["coverage"], ensure_ascii=False)[:2000],
            note=f"origin={origin}；download_state={parsed['downloadState']}",
            checksum=parsed["checksum"],
            imported_at=utcnow(),
        )
        db.add(snapshot)
        db.flush()
        for item in parsed["items"]:
            db.add(
                LiveProductCatalogItem(
                    snapshot_id=snapshot.id,
                    row_key=item["row_key"],
                    list_position=item["list_position"],
                    product_id=item["product_id"],
                    product_ref=item["product_ref"],
                    product_title=item["product_title"],
                    display_price=item["display_price"],
                    product_url=item["product_url"],
                    thumbnail_url=item["thumbnail_url"],
                    thumbnail_file=item["thumbnail_file"],
                    explaining=item["explaining"],
                    action_label=item["action_label"],
                    entry_type=item["entry_type"],
                    identity_status=item["identity_status"],
                    observed_at=item["observed_at"],
                    raw_json=json.dumps(item["raw"], ensure_ascii=False)[:4000],
                )
            )
        holder["id"] = snapshot.id

    if not run_write(db, apply, label="商品目录快照导入"):
        raise ManifestError("catalog", "商品目录写入失败")
    return {
        "status": "imported",
        "kind": "catalog",
        "snapshotId": holder["id"],
        "entryCount": len(parsed["items"]),
        "webRid": parsed["webRid"],
        "shopName": parsed["shopName"],
        "collectedAt": _iso(parsed["collectedAt"]),
        "complete": parsed["complete"],
        "stopReason": parsed["stopReason"],
        "assetCount": parsed["assetCount"],
        "checksum": parsed["checksum"],
        "catalogNote": (
            "商品目录快照只含抖音 web_rid 与本次观察时间，未挂千川场次"
            if not room_id
            else "已按指定 room_id 关联"
        ),
    }


def catalog_dto(row: LiveProductCatalogSnapshot) -> dict:
    return {
        "id": row.id,
        "advertiserId": row.advertiser_id,
        "advertiserName": "",
        "roomId": row.room_id or None,
        "webRid": row.web_rid,
        "shopName": row.shop_name,
        "packageName": row.package_name,
        "source": row.source,
        "collectedAt": _iso(row.collected_at),
        "exportedAt": _iso(row.exported_at),
        "entryCount": row.entry_count,
        "assetCount": row.asset_count,
        "complete": row.complete,
        "stopReason": row.stop_reason,
        "identityPolicy": row.identity_policy,
        "coverage": _loads(row.coverage_json, {}),
        "note": row.note,
        "checksum": row.checksum,
        "importedAt": _iso(row.imported_at),
    }


def catalog_item_dto(row: LiveProductCatalogItem) -> dict:
    return {
        "id": row.id,
        "rowKey": row.row_key,
        "listPosition": row.list_position,
        "productId": row.product_id or None,
        "productRef": row.product_ref,
        "title": row.product_title,
        "displayPrice": row.display_price,
        "priceUnit": "unknown",
        "productUrl": row.product_url or None,
        "thumbnailUrl": row.thumbnail_url or None,
        "thumbnailFile": row.thumbnail_file or None,
        "explaining": row.explaining,
        "actionLabel": row.action_label,
        "entryType": row.entry_type,
        "identityStatus": row.identity_status,
        "observedAt": _iso(row.observed_at),
        # 本快照无规格/库存/评价字段，保留 null，不用 0 或空对象冒充
        "spec": _loads(row.spec_json, None) or None,
        "stockText": row.stock_text or None,
        "review": _loads(row.review_json, None) or None,
    }
