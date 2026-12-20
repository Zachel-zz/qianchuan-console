"""BrandBAI 直播采集助手（v0.22.17）资料包适配：真实结构/命名按插件 Skill 源码固化。

依据（只读插件源码，未改插件）：
- references/recording-bundle-contract.md：一个录制任务一个 ZIP，
  抖音_<房间名>_直播记录_YYYY-MM-DD_HH-mm-ss.zip
- scripts/recorder_core.py：03_直播录屏/<package_name>_片段_%03d.ts，合并 .mp4
- scripts/export_naming.py：package_name = 抖音_<店铺>_R<web_rid>_直播录制_<时间>_B<batch>
- scripts/interaction_export.py：05_直播互动/完整性.json（task_started_at）
- scripts/recording_bundle.py：06_弹窗商品/弹窗商品记录.json、07_直播指标/
包内没有千川 room_id / advertiser_id，只有抖音 web_rid → 默认 unmatched，不猜。
"""
from __future__ import annotations

import json
import zipfile
from datetime import datetime

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401
from app.db.base import Base
from app.models.live_analysis import DimLiveRoomSession
from app.models.live_recording import LiveRecording, LiveRecordingAsset
from app.services import live_recording_service as svc

PACKAGE = "抖音_测试直播间_R123456789_直播录制_20261220-185500_Babcdef123456"


def _session(db, *, day: datetime.date, start_hour_bj: int = 19, room_id: str = "7720982503498435362"):
    row = DimLiveRoomSession(
        advertiser_id="A",
        room_id=room_id,
        room_start_at=datetime(day.year, day.month, day.day, start_hour_bj - 8, 0, 0),
        room_end_at=datetime(day.year, day.month, day.day, start_hour_bj - 8, 4, 0, 0),
        stat_date=day,
        room_status="FINISH",
    )
    db.add(row)
    db.commit()
    return row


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


def _write_bundle_files(root):
    (root / "03_直播录屏").mkdir(parents=True)
    (root / "05_直播互动").mkdir()
    (root / "06_弹窗商品").mkdir()
    (root / "07_直播指标").mkdir()
    (root / "data").mkdir()
    (root / "00_直播记录说明.md").write_text("# 直播记录\n", encoding="utf-8")
    (root / "02_录屏说明与完整性.md").write_text("# 完整性\n", encoding="utf-8")
    # 合并后的 mp4 比 ts 大 → 选它当视频本体
    (root / "03_直播录屏" / f"{PACKAGE}_片段_001.ts").write_bytes(b"ts" * 10)
    (root / "03_直播录屏" / f"{PACKAGE}_片段.mp4").write_bytes(b"mp4" * 100)
    (root / "05_直播互动" / "完整性.json").write_text(
        json.dumps(
            {"task_started_at": "2026-12-20T18:55:00+08:00", "classified_sections": ["comments"]},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (root / "05_直播互动" / "直播互动记录.csv").write_text(
        "时间,类型,内容\n2026-12-20 19:01:00,评论,好看\n", encoding="utf-8"
    )
    (root / "06_弹窗商品" / "弹窗商品记录.json").write_text('{"groups": []}', encoding="utf-8")
    (root / "07_直播指标" / "页面指标记录.csv").write_text(
        "时间,在线人数\n2026-12-20 19:01:00,120\n", encoding="utf-8"
    )
    (root / "data" / "room_metrics.jsonl").write_text(
        json.dumps(
            {"event_type": "room_snapshot", "room_url": "https://live.douyin.com/123456789", "value": 120},
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    (root / "data" / "export_ses-abc.json").write_text(
        json.dumps(
            {
                "schema": "brandbai.export.v1",
                "export_id": "3f1c2d4e-0000-4000-8000-000000000001",
                "material_type": "recording",
                "package_name": PACKAGE,
                "session_id": "ses-abc",
                "shop_name": "测试直播间",
                "source_room_url": "https://live.douyin.com/123456789",
                "observed_at": "2026-12-20T18:55:00+08:00",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (root / "data" / "recording_bundle.json").write_text(
        json.dumps(
            {
                "schema": "brandbai.recording-bundle.v1",
                "display_filename": "抖音_测试直播间_直播记录_2026-12-20_19-00-00.zip",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (root / "data" / "events.jsonl").write_text(
        "\n".join(
            [
                json.dumps(
                    {"event_type": "recording_started", "timestamp": "2026-12-20T19:00:00+08:00"},
                    ensure_ascii=False,
                ),
                json.dumps(
                    {"event_type": "recording_stopped", "timestamp": "2026-12-20T23:00:00+08:00"},
                    ensure_ascii=False,
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )


@pytest.fixture()
def bundle_dir(tmp_path):
    root = tmp_path / "抖音_测试直播间_直播记录_2026-12-20_19-00-00"
    root.mkdir()
    _write_bundle_files(root)
    return root


def test_parse_bundle_reads_real_structure(bundle_dir):
    info = svc.parse_live_bundle(bundle_dir)
    assert info["bundle"] is True and info["kind"] == "dir"
    assert info["webRid"] == "123456789"  # 来自 export_*.json 的 source_room_url
    assert info["shopName"] == "测试直播间"
    assert info["packageName"] == PACKAGE
    # 开播时间取 events.jsonl 的 recording_started（不是任务开始时间）
    assert info["recordedStart"] == datetime(2026, 12, 20, 19, 0, 0)
    assert info["recordedEnd"] == datetime(2026, 12, 20, 23, 0, 0)
    assert info["videoPrimary"].endswith("_片段.mp4")
    assert info["hasVideo"] is True
    assert info["duration"] is None
    assert info["commentsMember"].endswith("直播互动记录.csv")
    assert info["metricsMember"].endswith("页面指标记录.csv")
    assert info["popupsMember"].endswith("弹窗商品记录.json")
    assert info["hasIntegrity"] is True
    # 整包指纹用文件清单，不读视频本体；同一份包重复解析一致
    assert info["checksum"] == svc.parse_live_bundle(bundle_dir)["checksum"]


def test_import_bundle_matches_when_ids_given_and_is_idempotent(db, bundle_dir):
    _session(db, day=datetime(2026, 12, 20).date())
    result = svc.import_live_bundle(
        db, bundle_dir, advertiser_id="A", room_id="7720982503498435362"
    )
    assert result["status"] == "imported"
    assert result["matchStatus"] == "matched"
    assert result["bundleKind"] == "dir"
    assert result["webRid"] == "123456789"
    assert result["recordedStart"].startswith("2026-12-20T11:00:00")  # UTC
    row = db.get(LiveRecording, result["recordingId"])
    assert row.source == "plugin_brandbai_live"
    assert row.subject_id == "R123456789"
    assert row.subject_kind == "web_rid"
    assert row.stat_date == datetime(2026, 12, 20).date()
    types = {
        item.asset_type
        for item in db.scalars(
            select(LiveRecordingAsset).where(LiveRecordingAsset.recording_id == row.id)
        ).all()
    }
    assert types == {"video", "comments", "online_count", "product_zip"}

    again = svc.import_live_bundle(
        db, bundle_dir, advertiser_id="A", room_id="7720982503498435362"
    )
    assert again["status"] == "exists"
    assert db.scalar(select(func.count()).select_from(LiveRecording)) == 1


def test_import_bundle_without_room_is_unmatched_with_candidates(db, bundle_dir):
    _session(db, day=datetime(2026, 12, 20).date())
    result = svc.import_live_bundle(db, bundle_dir)
    assert result["status"] == "imported"
    assert result["matchStatus"] == "unmatched"
    assert "web_rid" in result["matchNote"]
    # 只给候选，不自动绑：候选里有该场次
    assert result["matchCandidates"][0]["roomId"] == "7720982503498435362"
    assert abs(result["matchCandidates"][0]["minutesDiff"]) <= 0.1
    assert db.get(LiveRecording, result["recordingId"]).room_id == ""

    # 人工绑定后可复用同一行
    matched = svc.match_recording(db, result["recordingId"], "A", "7720982503498435362")
    assert matched["matchStatus"] == "matched"


def test_zip_bundle_import_keeps_members_packed(db, bundle_dir, tmp_path):
    _session(db, day=datetime(2026, 12, 20).date())
    archive_path = tmp_path / "抖音_测试直播间_直播记录_2026-12-20_19-00-00.zip"
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_STORED) as archive:
        for item in bundle_dir.rglob("*"):
            if item.is_file():
                archive.write(item, item.relative_to(bundle_dir).as_posix())

    assert svc.is_live_bundle_zip(archive_path) is True
    info = svc.parse_live_bundle(archive_path)
    assert info["kind"] == "zip"
    assert info["webRid"] == "123456789"
    assert info["videoPrimary"].endswith("_片段.mp4")
    assert info["hasVideo"] is True
    assert info["duration"] is None

    result = svc.import_live_bundle(
        db, archive_path, advertiser_id="A", room_id="7720982503498435362"
    )
    assert result["matchStatus"] == "matched"
    assets = db.scalars(
        select(LiveRecordingAsset).where(
            LiveRecordingAsset.recording_id == result["recordingId"]
        )
    ).all()
    assert all(item.file_path.startswith(str(archive_path)) for item in assets)
    video = next(item for item in assets if item.asset_type == "video")
    meta = json.loads(video.meta_json)
    assert meta["packedInZip"] is True
    assert meta["zipMember"].endswith("_片段.mp4")

    # ZIP 成员 CRC 指纹稳定，重复导入幂等
    again = svc.import_live_bundle(
        db, archive_path, advertiser_id="A", room_id="7720982503498435362"
    )
    assert again["status"] == "exists"
    assert again["checksum"] == result["checksum"]


def test_scan_picks_up_bundle_dir_and_zip(db, bundle_dir, tmp_path):
    _session(db, day=datetime(2026, 12, 20).date())
    root = tmp_path / "root"
    root.mkdir()
    # 目录资料包（无 manifest）
    target = root / bundle_dir.name
    target.mkdir()
    for item in bundle_dir.rglob("*"):
        if item.is_file():
            dest = target / item.relative_to(bundle_dir)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(item.read_bytes())
    result = svc.scan_import_dir(db, root)
    assert result["imported"] == 1
    assert result["unmatched"] == 1  # 扫描没有账户/场次上下文 → unmatched
    assert result["errors"] == []
    again = svc.scan_import_dir(db, root)
    assert again["exists"] == 1


def test_manifest_still_wins_over_bundle_detection(db, bundle_dir):
    """manifest 兜底优先：同目录有 manifest.json 时按 manifest 导入，不按资料包解析。"""
    _session(db, day=datetime(2026, 12, 20).date())
    manifest = {
        "advertiser_id": "A",
        "room_id": "7720982503498435362",
        "source": "manual",
        "recorded_start": "2026-12-20 19:00:00",
        "assets": [{"type": "video", "file": "03_直播录屏/" + PACKAGE + "_片段.mp4"}],
    }
    (bundle_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    from pathlib import Path

    raw = json.loads(Path(bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    result = svc.import_recording(db, raw, bundle_dir)
    assert result["matchStatus"] == "matched"
    assert db.get(LiveRecording, result["recordingId"]).source == "manual"


def test_unknown_dir_is_not_detected_as_bundle(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    assert svc.is_live_bundle_dir(plain) is False
    assert svc.is_live_bundle_zip(tmp_path / "missing.zip") is False
