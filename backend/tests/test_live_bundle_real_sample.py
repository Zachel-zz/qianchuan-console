"""BrandBAI 直播采集助手：真实导出样例回归（2026-12-20，用户跑机导出）。

fixture 来源：用户上传 Downloads.zip（1 分钟录制、未勾选拆分视频，视频被移除）。
只保留真实文件名/表头/编码与关键字段，CSV 裁到前几行（utf-8-sig 保留）。
真实结论：
- 完整性.json 字段名确认为 task_started_at，时区 +08:00；
- 页面指标记录.csv 的在线人数写在「内容」列中文句子里；
- data/room_metrics.jsonl 的 payload.online_viewers 才是数值快照；
- tasks.jsonl 的 room_id 是抖音 web_rid（106743691017），不是千川 room_id；
- 无 03_直播录屏 时必须仍能导入，videoMissing=true。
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
from app.models.live_recording import LiveRecording, LiveRecordingAsset
from app.services import live_recording_service as svc

FIXTURE = Path(__file__).parent / "fixtures" / "live_bundle_real"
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
    shutil.copytree(FIXTURE, target)
    return target


def _session(db):
    db.add(
        DimLiveRoomSession(
            advertiser_id=ADVERTISER,
            room_id=ROOM_ID,
            room_start_at=datetime(2026, 12, 20, 10, 5, 0),  # BJ 18:05
            room_end_at=datetime(2026, 12, 20, 10, 6, 0),
            stat_date=datetime(2026, 12, 20).date(),
            room_status="FINISH",
        )
    )
    db.commit()


def test_parse_real_sample_without_video(bundle):
    info = svc.parse_live_bundle(bundle)
    assert info["hasVideo"] is False
    assert info["videoMembers"] == []
    assert info["webRid"] == "106743691017"  # tasks.jsonl.room_id
    assert info["shopName"] == "开间KEIGAN旗舰店"
    assert info["streamerName"] == "开间KEIGAN旗舰店"
    assert info["displayFilename"] == "抖音_开间KEIGAN旗舰店_直播记录_2026-12-20_18-04-57.zip"
    # 开播时间取 events.jsonl 的 recording_started（18:05:02 BJ），不是任务开始 18:04:57
    assert info["recordedStart"] == datetime(2026, 12, 20, 18, 5, 2)
    assert info["recordedEnd"] is None  # 本场没有 recording_stopped
    assert info["duration"] == 56.3  # recording_progress.json
    assert info["splitEnabled"] is False
    assert info["deliveryStatus"] == "failed_service_worker"
    # 真实表头/内容解析
    assert info["stats"]["commentVisible"] == 3
    assert info["stats"]["metricsSamples"] == 2
    assert info["stats"]["onlineViewers"] == 45
    assert info["stats"]["likes"] == 248
    assert info["stats"]["popupGroups"] == 0
    assert info["commentsMember"].endswith("直播互动记录.csv")
    assert info["metricsMember"].endswith("页面指标记录.csv")
    assert info["popupsMember"].endswith("弹窗商品记录.json")
    assert info["thumbsMember"].endswith("缩略图下载清单.json")
    # 身份指纹基于 task_id/session_id/展示文件名，与视频是否到位无关
    assert info["checksum"] == svc.parse_live_bundle(bundle)["checksum"]
    assert info["taskId"] == "dy-a3299c56d67436f5"
    assert info["sessionId"] == "ses-d1edf379ffd6478aa583e89ed7244407"


def test_import_real_sample_without_video_matches(db, bundle):
    _session(db)
    result = svc.import_live_bundle(db, bundle, advertiser_id=ADVERTISER, room_id=ROOM_ID)
    assert result["status"] == "imported"
    assert result["matchStatus"] == "matched"
    assert result["videoMissing"] is True
    assert result["videoCount"] == 0
    assert result["durationSeconds"] == 56.3
    assert result["stats"]["onlineViewers"] == 45
    row = db.get(LiveRecording, result["recordingId"])
    assert row.source == "plugin_brandbai_live"
    assert row.duration == 56.3
    assert row.file_name.endswith("直播记录_2026-12-20_18-04-57.zip")
    assert row.stat_date == datetime(2026, 12, 20).date()
    assert row.recorded_start == datetime(2026, 12, 20, 10, 5, 2)  # UTC
    types = [
        item.asset_type
        for item in db.scalars(
            select(LiveRecordingAsset).where(LiveRecordingAsset.recording_id == row.id)
        ).all()
    ]
    assert "video" not in types
    assert types.count("comments") == 1
    assert types.count("online_count") == 1
    assert types.count("product_zip") == 2  # 弹窗商品记录 + 缩略图清单


def test_import_real_sample_without_ids_unmatched(db, bundle):
    _session(db)
    result = svc.import_live_bundle(db, bundle)
    assert result["matchStatus"] == "unmatched"
    assert "web_rid=106743691017" in result["matchNote"]
    assert "无视频文件" in result["matchNote"]
    assert result["matchCandidates"][0]["roomId"] == ROOM_ID
    assert abs(result["matchCandidates"][0]["minutesDiff"]) <= 1


def test_video_arrives_later_is_supplemented(db, bundle):
    _session(db)
    first = svc.import_live_bundle(db, bundle, advertiser_id=ADVERTISER, room_id=ROOM_ID)
    assert first["videoMissing"] is True

    video_dir = bundle / "03_直播录屏"
    video_dir.mkdir()
    (video_dir / "抖音_开间KEIGAN旗舰店_R106743691017_直播录制_20261220-180457_Babc_片段.mp4").write_bytes(
        b"mp4" * 500
    )
    again = svc.import_live_bundle(db, bundle, advertiser_id=ADVERTISER, room_id=ROOM_ID)
    assert again["status"] == "exists"  # 身份指纹不变
    assert again["recordingId"] == first["recordingId"]
    assert again["supplemented"] >= 1
    assert again["videoMissing"] is False
    row = db.get(LiveRecording, first["recordingId"])
    assert row.size > 0
    assert db.scalar(select(func.count()).select_from(LiveRecording)) == 1
    video = db.scalars(
        select(LiveRecordingAsset).where(
            LiveRecordingAsset.recording_id == row.id, LiveRecordingAsset.asset_type == "video"
        )
    ).all()
    assert len(video) == 1
    assert json.loads(video[0].meta_json)["videoPrimary"] is True


def test_mp4_and_ts_register_single_video(db, bundle):
    video_dir = bundle / "03_直播录屏"
    video_dir.mkdir()
    base = "抖音_开间KEIGAN旗舰店_R106743691017_直播录制_20261220-180457_Babc"
    (video_dir / f"{base}_片段_001.ts").write_bytes(b"ts" * 10)
    (video_dir / f"{base}_片段.mp4").write_bytes(b"mp4" * 1000)  # 合并副本更大
    info = svc.parse_live_bundle(bundle)
    assert info["hasVideo"] is True
    assert info["videoMembers"] == [f"03_直播录屏/{base}_片段.mp4"]  # 只登记 mp4，不重复计体积
    assert info["videoRaw"] is False


def test_split_videos_register_all_in_order(db, bundle):
    video_dir = bundle / "03_直播录屏"
    video_dir.mkdir()
    base = "抖音_开间KEIGAN旗舰店_R106743691017_直播录制_20261220-180457_Babc"
    for index in (2, 1):
        (video_dir / f"{base}_片段_{index:03d}.mp4").write_bytes(b"mp4" * 10)
    tasks = bundle / "data" / "tasks.jsonl"
    lines = [json.loads(line) for line in tasks.read_text(encoding="utf-8").splitlines()]
    lines[-1]["split_enabled"] = True
    tasks.write_text(
        "\n".join(json.dumps(item, ensure_ascii=False) for item in lines) + "\n", encoding="utf-8"
    )
    info = svc.parse_live_bundle(bundle)
    assert info["splitEnabled"] is True
    assert [Path(name).name for name in info["videoMembers"]] == [
        f"{base}_片段_001.mp4",
        f"{base}_片段_002.mp4",
    ]

    _session(db)
    result = svc.import_live_bundle(db, bundle, advertiser_id=ADVERTISER, room_id=ROOM_ID)
    assert result["videoCount"] == 2
    assert result["videoMissing"] is False
    video_index = sorted(
        json.loads(item.meta_json)["videoIndex"]
        for item in db.scalars(
            select(LiveRecordingAsset).where(
                LiveRecordingAsset.recording_id == result["recordingId"],
                LiveRecordingAsset.asset_type == "video",
            )
        ).all()
    )
    assert video_index == [0, 1]


def test_real_sample_zip_import(db, bundle, tmp_path):
    _session(db)
    archive_path = tmp_path / f"{bundle.name}.zip"
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for item in sorted(bundle.rglob("*")):
            if item.is_file():
                archive.write(item, item.relative_to(bundle).as_posix())
    result = svc.import_live_bundle(db, archive_path, advertiser_id=ADVERTISER, room_id=ROOM_ID)
    assert result["matchStatus"] == "matched"
    assert result["videoMissing"] is True
    assert result["bundleKind"] == "zip"
    assets = db.scalars(
        select(LiveRecordingAsset).where(
            LiveRecordingAsset.recording_id == result["recordingId"]
        )
    ).all()
    assert all(item.file_path.startswith(str(archive_path)) for item in assets)
    # 同一场先导目录再导 ZIP：身份指纹一致，仍只有一行
    again_dir = svc.import_live_bundle(db, bundle, advertiser_id=ADVERTISER, room_id=ROOM_ID)
    assert again_dir["status"] == "exists"
    assert db.scalar(select(func.count()).select_from(LiveRecording)) == 1
