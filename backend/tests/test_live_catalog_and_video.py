"""真实样例回归：视频原片命名 + 补资产，商品目录快照导入。

真实素材（2026-12-20 用户导出）：
- 视频 `抖音_开间KEIGAN旗舰店_R106743691017_直播录制_20261220-180502_Bd1edf379ffd6_片段_001.mp4`
  ffprobe：h264 720x1280 / aac / 57.366s / 29,282,777 字节（不入库仓库，测试用占位字节）。
- 商品目录 `抖音_直播间_商品目录_2026-12-20_18-15-10.zip`：`商品编号目录.json`
  （schema brandbai.live-product-catalog.v1）+ `导出信息.json`（material_type=catalog）
  + `下载清单.json` + `图片/缩略图NNN.webp`。
"""
from __future__ import annotations

import json
import shutil
import zipfile
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401
from app.db.base import Base
from app.models.live_analysis import DimLiveRoomSession
from app.models.live_recording import (
    LiveProductCatalogItem,
    LiveProductCatalogSnapshot,
    LiveRecording,
    LiveRecordingAsset,
)
from app.services import live_recording_service as svc

BUNDLE_FIXTURE = Path(__file__).parent / "fixtures" / "live_bundle_real"
CATALOG_FIXTURE = Path(__file__).parent / "fixtures" / "catalog_snapshot"
VIDEO_NAME = (
    "抖音_开间KEIGAN旗舰店_R106743691017_直播录制_20261220-180502_Bd1edf379ffd6_片段_001.mp4"
)
ROOM_ID = "7720982503498435362"
ADVERTISER = "A"


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def bundle(tmp_path):
    target = tmp_path / "抖音_开间KEIGAN旗舰店_直播记录_2026-12-20_18-04-57"
    shutil.copytree(BUNDLE_FIXTURE, target)
    return target


@pytest.fixture()
def catalog_dir(tmp_path):
    target = tmp_path / "抖音_直播间_商品目录_2026-12-20_18-15-10"
    shutil.copytree(CATALOG_FIXTURE, target)
    return target


def _session(db):
    db.add(
        DimLiveRoomSession(
            advertiser_id=ADVERTISER,
            room_id=ROOM_ID,
            room_start_at=datetime(2026, 12, 20, 10, 5, 0),
            stat_date=datetime(2026, 12, 20).date(),
            room_status="FINISH",
        )
    )
    db.commit()


# ---------------------------------------------------------------------------
# 视频原片：命名规则 + 先数据后视频补齐
# ---------------------------------------------------------------------------


def test_real_video_filename_matches_segment_pattern():
    match = svc.LIVE_SEGMENT_PATTERN.search(VIDEO_NAME)
    assert match is not None
    assert match.group("index") == "001"
    # 文件名里的 R<web_rid> 与数据包 tasks.jsonl 一致，可作为匹配线索但不直接当 room_id
    assert VIDEO_NAME.split("_")[2] == "R106743691017"


def test_data_first_then_video_supplement(db, bundle):
    _session(db)
    first = svc.import_live_bundle(db, bundle, advertiser_id=ADVERTISER, room_id=ROOM_ID)
    assert first["videoMissing"] is True
    assert first["videoCount"] == 0

    video_dir = bundle / "03_直播录屏"
    video_dir.mkdir()
    video_path = video_dir / VIDEO_NAME
    video_path.write_bytes(b"\x00" * 4096)

    again = svc.import_live_bundle(db, bundle, advertiser_id=ADVERTISER, room_id=ROOM_ID)
    assert again["status"] == "exists"
    assert again["recordingId"] == first["recordingId"]
    assert again["supplemented"] == 1
    assert again["videoMissing"] is False
    assert again["videoCount"] == 1
    assert again["videoPrimary"].endswith(VIDEO_NAME)
    assert again["videoSegmentIndexes"] == [1]

    # 场次数不变：补资产不新增 recording 行
    assert db.scalar(select(func.count()).select_from(LiveRecording)) == 1
    row = db.get(LiveRecording, first["recordingId"])
    assert row.file_name == VIDEO_NAME
    assert row.size == 4096
    videos = db.scalars(
        select(LiveRecordingAsset).where(
            LiveRecordingAsset.recording_id == row.id,
            LiveRecordingAsset.asset_type == "video",
        )
    ).all()
    assert len(videos) == 1
    meta = json.loads(videos[0].meta_json)
    assert meta["videoIndex"] == 0 and meta["videoPrimary"] is True


def test_real_video_with_ts_sidecar_counts_once(db, bundle):
    video_dir = bundle / "03_直播录屏"
    video_dir.mkdir()
    (video_dir / VIDEO_NAME).write_bytes(b"\x00" * 8192)
    (video_dir / VIDEO_NAME.replace(".mp4", ".ts")).write_bytes(b"\x00" * 8192)
    info = svc.parse_live_bundle(bundle)
    assert info["hasVideo"] is True
    assert [Path(name).name for name in info["videoMembers"]] == [VIDEO_NAME]


# ---------------------------------------------------------------------------
# 商品目录快照
# ---------------------------------------------------------------------------


def test_parse_catalog_real_sample(catalog_dir):
    info = svc.parse_product_catalog(catalog_dir)
    assert info["catalog"] is True
    assert info["kind"] == "dir"
    assert info["webRid"] == "106743691017"  # 导出信息.source_room_url
    assert info["packageName"] == "抖音_直播间_商品目录_2026-12-20_18-15-10"
    # parse 返回 naive 北京时间（与 live_bundle 一致），入库再转 UTC
    assert info["collectedAt"] == datetime(2026, 12, 20, 18, 15, 10, 347000)
    assert info["exportedAt"] == datetime(2026, 12, 20, 10, 15, 11, 54108)  # +00:00 → UTC
    assert info["entryCount"] == 4
    assert info["assetCount"] == 3
    assert info["complete"] is False
    assert info["stopReason"] == "item_limit"  # 真实：100 条上限截断
    assert info["identityPolicy"] == "visible_number_is_not_product_id"
    assert info["downloadState"] == "partial"
    first = info["items"][0]
    assert first["product_title"].startswith("开间黑标/秘鲁进口INCA")
    assert first["display_price"] == "大促价¥2949起¥2999"  # 原值文本，未解析数字
    assert first["product_id"] == ""  # 真实样例 product_id 为 null
    assert first["product_ref"].startswith("douyin:observation:")
    assert first["identity_status"] == "unconfirmed"
    assert first["explaining"] is True
    assert first["action_label"] == "领券抢购"
    assert first["thumbnail_file"] == "图片/缩略图001.webp"
    assert first["observed_at"] == datetime(2026, 12, 20, 10, 14, 52, 843000)  # epoch_ms → UTC


def test_import_catalog_idempotent(db, catalog_dir):
    first = svc.import_product_catalog(db, catalog_dir, advertiser_id=ADVERTISER)
    assert first["status"] == "imported"
    assert first["entryCount"] == 4
    assert first["webRid"] == "106743691017"
    assert first["complete"] is False and first["stopReason"] == "item_limit"
    assert "未挂千川场次" in first["catalogNote"]

    again = svc.import_product_catalog(db, catalog_dir, advertiser_id=ADVERTISER)
    assert again["status"] == "exists"
    assert again["snapshotId"] == first["snapshotId"]
    assert db.scalar(select(func.count()).select_from(LiveProductCatalogSnapshot)) == 1
    assert db.scalar(select(func.count()).select_from(LiveProductCatalogItem)) == 4

    snapshot = db.get(LiveProductCatalogSnapshot, first["snapshotId"])
    assert snapshot.source == svc.CATALOG_SOURCE
    assert snapshot.room_id == ""
    assert json.loads(snapshot.coverage_json)["observed"] == 4
    assert snapshot.collected_at == datetime(2026, 12, 20, 10, 15, 10, 347000)  # 库内 UTC


def test_import_catalog_zip_and_dir_same_snapshot(db, catalog_dir, tmp_path):
    archive_path = tmp_path / f"{catalog_dir.name}.zip"
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for item in sorted(catalog_dir.rglob("*")):
            if item.is_file():
                archive.write(item, item.relative_to(catalog_dir).as_posix())

    assert svc.is_product_catalog(archive_path) is True
    zip_result = svc.import_product_catalog(db, archive_path, advertiser_id=ADVERTISER)
    assert zip_result["status"] == "imported"
    assert zip_result["entryCount"] == 4
    dir_result = svc.import_product_catalog(db, catalog_dir, advertiser_id=ADVERTISER)
    assert dir_result["status"] == "exists"  # 同账户 + 同 web_rid + 同包名
    assert dir_result["snapshotId"] == zip_result["snapshotId"]


def test_catalog_dto_keeps_unknown_units_and_null_spec(db, catalog_dir):
    result = svc.import_product_catalog(db, catalog_dir, advertiser_id=ADVERTISER)
    snapshot = db.get(LiveProductCatalogSnapshot, result["snapshotId"])
    item = db.scalars(
        select(LiveProductCatalogItem).where(LiveProductCatalogItem.snapshot_id == snapshot.id)
    ).first()
    dto = svc.catalog_item_dto(item)
    assert dto["priceUnit"] == "unknown"
    assert dto["displayPrice"] == "大促价¥2949起¥2999"
    assert dto["spec"] is None and dto["stockText"] is None and dto["review"] is None
    head = svc.catalog_dto(snapshot)
    assert head["webRid"] == "106743691017"
    assert head["roomId"] is None
    assert head["complete"] is False


def test_scan_import_dir_picks_catalog(db, tmp_path, catalog_dir):
    root = tmp_path / "import_root"
    root.mkdir()
    shutil.copytree(catalog_dir, root / catalog_dir.name)
    result = svc.scan_import_dir(db, root)
    assert result["catalogs"] == 1
    assert result["imported"] == 0
    assert result["errors"] == []
    assert result["items"][0]["kind"] == "catalog"


def test_catalog_is_not_live_bundle(catalog_dir):
    assert svc.is_product_catalog(catalog_dir) is True
    assert svc.is_live_bundle_dir(catalog_dir) is False
