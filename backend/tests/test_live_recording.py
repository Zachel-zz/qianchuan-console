"""录屏 / 内容 / 画像底座：manifest 校验、幂等导入、绑定、片段替换、画像版本、权限。

全部离线：用临时目录造文件，内存库落数据，不发任何平台请求。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401  注册全部 ORM 表
from app.api.v1 import live_recordings as api
from app.db.base import Base
from app.models.live_analysis import DimLiveRoomSession
from app.models.live_recording import (
    DimPersonaProfile,
    LiveHost,
    LiveHostSchedule,
    LiveRecording,
    LiveRecordingAsset,
    LiveRecordingSegment,
)
from app.services import live_recording_service as svc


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
def media_dir(tmp_path):
    root = tmp_path / "rec"
    work = root / "2026-12-20_room"
    work.mkdir(parents=True)
    (work / "live.mp4").write_bytes(b"fake-video-bytes")
    (work / "comments.json").write_text('{"items": []}', encoding="utf-8")
    return work


def _manifest(media_dir, **overrides) -> dict:
    payload = {
        "advertiser_id": "A",
        "room_id": "room-1",
        "source": "manual",
        "recorded_start": "2026-12-20 19:00:00",
        "recorded_end": "2026-12-20 23:00:00",
        "duration": 14400,
        "assets": [
            {"type": "video", "file": "live.mp4"},
            {"type": "comments", "file": "comments.json"},
        ],
    }
    payload.update(overrides)
    return payload


def _session_row(db, room_id: str = "room-1", advertiser_id: str = "A") -> DimLiveRoomSession:
    row = DimLiveRoomSession(
        advertiser_id=advertiser_id,
        room_id=room_id,
        room_start_at=datetime(2026, 12, 20, 11, 0, 0),
        room_end_at=datetime(2026, 12, 20, 15, 0, 0),
        stat_date=datetime(2026, 12, 20).date(),
        room_status="FINISH",
    )
    db.add(row)
    db.commit()
    return row


# ---------------------------------------------------------------------------
# manifest 校验
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "patch,field",
    [
        ({"advertiser_id": ""}, "advertiser_id"),
        ({"source": "ftp"}, "source"),
        ({"recorded_end": "2026-12-20 18:00:00"}, "recorded_end"),
        ({"duration": "abc"}, "duration"),
        ({"assets": [{"type": "audio", "file": "live.mp4"}]}, "assets[0].type"),
        ({"assets": [{"type": "video", "file": "/etc/passwd"}]}, "file"),
        ({"assets": [{"type": "video", "file": "../escape.mp4"}]}, "file"),
        ({"assets": "nope"}, "assets"),
    ],
)
def test_manifest_validation_rejects_bad_input(media_dir, patch, field):
    payload = _manifest(media_dir, **patch)
    with pytest.raises(svc.ManifestError) as exc:
        svc.normalize_manifest(payload, media_dir)
    assert exc.value.field == field
    assert exc.value.to_detail()["message"]


def test_manifest_normalizes_paths_and_timezone(media_dir):
    normalized = svc.normalize_manifest(_manifest(media_dir), media_dir)
    video = normalized["assets"][0]
    assert video["exists"] is True
    assert video["rel_path"] == "live.mp4"
    # 北京时间入库转 UTC（19:00 BJ -> 11:00 UTC）
    assert normalized["recorded_start"] == datetime(2026, 12, 20, 11, 0, 0)
    assert normalized["recorded_end"] == datetime(2026, 12, 20, 15, 0, 0)


# ---------------------------------------------------------------------------
# 导入 / 幂等 / 绑定
# ---------------------------------------------------------------------------


def test_import_is_idempotent_and_matches_session(db, media_dir):
    _session_row(db)
    first = svc.import_recording(db, _manifest(media_dir), media_dir)
    assert first["status"] == "imported"
    assert first["matchStatus"] == "matched"
    assert first["assets"] == 2
    second = svc.import_recording(db, _manifest(media_dir), media_dir)
    assert second["status"] == "exists"
    assert second["recordingId"] == first["recordingId"]
    assert db.scalar(select(func.count()).select_from(LiveRecording)) == 1
    assert db.scalar(select(func.count()).select_from(LiveRecordingAsset)) == 2
    row = db.get(LiveRecording, first["recordingId"])
    assert row.stat_date == datetime(2026, 12, 20).date()
    assert row.source == "manual"
    assert row.status == "imported"


def test_import_without_room_goes_unmatched_then_manual_match(db, media_dir):
    _session_row(db, room_id="room-9")
    result = svc.import_recording(db, _manifest(media_dir, room_id=""), media_dir)
    assert result["matchStatus"] == "unmatched"
    assert "room_id" in result["matchNote"]

    # 绑一个不存在的场次 → 400 语义（ManifestError）
    with pytest.raises(svc.ManifestError):
        svc.match_recording(db, result["recordingId"], "A", "room-missing")

    matched = svc.match_recording(db, result["recordingId"], "A", "room-9")
    assert matched["matchStatus"] == "matched"
    assert matched["statDate"] == "2026-12-20"


def test_missing_asset_is_recorded_not_fatal(db, media_dir):
    _session_row(db)
    manifest = _manifest(
        media_dir,
        assets=[
            {"type": "video", "file": "live.mp4"},
            {"type": "product_zip", "file": "not-there.zip"},
        ],
    )
    result = svc.import_recording(db, manifest, media_dir)
    assert result["status"] == "imported"
    assert result["missingAssets"] == ["not-there.zip"]
    assert result["assets"] == 2


# ---------------------------------------------------------------------------
# 插件 ZIP 文件名兼容
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name,subject,kind",
    [
        ("BrandBAI_抖音商品资料_冬季羽绒服_3600000000001_20261220.zip", "3600000000001", "aweme"),
        ("BrandBAI_天猫商品资料_某商品_123456789_20261220.zip", "123456789", "product"),
        ("BrandBAI_抖音单作品_某达人_7123456789012345678.zip", "7123456789012345678", "aweme"),
        ("BrandBAI_抖音批量下载_达人_某达人_20261220193000.zip", "20261220193000", "aweme"),
    ],
)
def test_plugin_zip_name_parsing(name, subject, kind):
    parsed = svc.parse_plugin_filename(name)
    assert parsed is not None
    assert parsed["subject_id"] == subject
    assert parsed["subject_kind"] == kind


def test_plugin_zip_unknown_name_and_missing_advertiser(db, media_dir):
    assert svc.parse_plugin_filename("random.zip") is None
    loose = media_dir / "BrandBAI_抖音商品资料_某商品_3600000000001_20261220.zip"
    loose.write_bytes(b"zip")
    skipped = svc.import_plugin_zip(db, loose)
    assert skipped["status"] == "skipped"
    assert "advertiser_id" in skipped["reason"]
    assert skipped["subjectId"] == "3600000000001"
    assert db.scalar(select(func.count()).select_from(LiveRecording)) == 0

    imported = svc.import_plugin_zip(db, loose, advertiser_id="A")
    assert imported["status"] == "imported"
    # 文件名没有 room_id → 必须 unmatched，不能猜场次
    assert imported["matchStatus"] == "unmatched"


def test_scan_import_dir_handles_manifest_and_zip(db, tmp_path):
    _session_row(db)
    root = tmp_path / "root"
    work = root / "s1"
    work.mkdir(parents=True)
    (work / "live.mp4").write_bytes(b"bytes")
    (work / "manifest.json").write_text(
        json.dumps(_manifest(work, assets=[{"type": "video", "file": "live.mp4"}])),
        encoding="utf-8",
    )
    (root / "BrandBAI_抖音商品资料_某商品_3600000000002_20261220.zip").write_bytes(b"zip")
    result = svc.scan_import_dir(db, root)
    # manifest 子目录导入成功；散落 ZIP 没账户线索 → skipped，不写脏数据
    assert result["imported"] == 1
    assert result["unmatched"] == 0
    assert any(item.get("status") == "skipped" for item in result["items"])
    assert result["errors"] == []
    again = svc.scan_import_dir(db, root)
    assert again["exists"] == 1  # manifest 幂等；zip 无账户线索仍然 skipped
    assert again["imported"] == 0
    assert db.scalar(select(func.count()).select_from(LiveRecording)) == 1


def test_scan_missing_dir_reports_error(db, tmp_path):
    result = svc.scan_import_dir(db, tmp_path / "nope")
    assert result["imported"] == 0
    assert result["errors"][0]["message"]


# ---------------------------------------------------------------------------
# AI 拆解片段
# ---------------------------------------------------------------------------


def _segments(version: str = "v1", count: int = 2) -> dict:
    return {
        "analysisVersion": version,
        "segments": [
            {
                "start": index * 100,
                "end": index * 100 + 90,
                "host": "h1",
                "type": "product",
                "product_id": f"p{index}",
                "transcript": "讲解",
                "tags": ["卖点"],
                "confidence": 0.9,
            }
            for index in range(count)
        ],
    }


def test_segments_replace_is_idempotent_per_version(db, media_dir):
    _session_row(db)
    recording_id = svc.import_recording(db, _manifest(media_dir), media_dir)["recordingId"]
    first = svc.replace_segments(db, recording_id, _segments("v1", 2))
    assert first["written"] == 2 and first["status"] == "analyzed"
    again = svc.replace_segments(db, recording_id, _segments("v1", 2))
    assert again["written"] == 2
    assert db.scalar(select(func.count()).select_from(LiveRecordingSegment)) == 2

    # 新版本共存，不覆盖旧版本
    svc.replace_segments(db, recording_id, _segments("v2", 3))
    assert db.scalar(select(func.count()).select_from(LiveRecordingSegment)) == 5
    row = db.get(LiveRecording, recording_id)
    assert row.analysis_version == "v2"
    assert row.status == "analyzed"


@pytest.mark.parametrize(
    "payload,field",
    [
        ({"segments": []}, "analysisVersion"),
        ({"analysisVersion": "v1", "segments": "x"}, "segments"),
        (
            {"analysisVersion": "v1", "segments": [{"start": 5, "end": 1, "type": "host"}]},
            "segments[0].end",
        ),
        (
            {"analysisVersion": "v1", "segments": [{"start": 0, "end": 1, "type": "dance"}]},
            "segments[0].type",
        ),
        (
            {
                "analysisVersion": "v1",
                "segments": [{"start": 0, "end": 1, "type": "host", "confidence": 2}],
            },
            "segments[0].confidence",
        ),
    ],
)
def test_segments_validation(db, media_dir, payload, field):
    _session_row(db)
    recording_id = svc.import_recording(db, _manifest(media_dir), media_dir)["recordingId"]
    with pytest.raises(svc.ManifestError) as exc:
        svc.replace_segments(db, recording_id, payload)
    assert exc.value.field == field


def test_detail_dto_hides_absolute_path(db, media_dir):
    _session_row(db)
    recording_id = svc.import_recording(db, _manifest(media_dir), media_dir)["recordingId"]
    svc.replace_segments(db, recording_id, _segments("v1", 1))
    dto = svc.recording_dto(db, db.get(LiveRecording, recording_id), with_assets=True)
    assert "filePath" not in dto
    assert str(media_dir) not in json.dumps(dto, ensure_ascii=False)
    assert dto["assets"][0]["fileName"] == "live.mp4"
    assert dto["segmentCount"] == 1
    assert dto["segments"][0]["tags"] == ["卖点"]


def test_recording_summary_for_session_detail(db, media_dir):
    _session_row(db)
    empty = svc.recording_summary(db, "A", "room-1")
    assert empty == {"recordingsCount": 0, "latestRecordingAt": None, "analysisStatus": "none"}
    recording_id = svc.import_recording(db, _manifest(media_dir), media_dir)["recordingId"]
    assert svc.recording_summary(db, "A", "room-1")["analysisStatus"] == "imported"
    svc.replace_segments(db, recording_id, _segments("v1", 1))
    summary = svc.recording_summary(db, "A", "room-1")
    assert summary["recordingsCount"] == 1
    assert summary["latestRecordingAt"]
    assert summary["analysisStatus"] == "analyzed"


# ---------------------------------------------------------------------------
# 主播台账 / 排班 / 画像
# ---------------------------------------------------------------------------


def test_host_upsert_and_list(db):
    created = svc.upsert_host(
        db, {"hostId": "h1", "name": "小林", "aliases": ["林林", "小琳"], "advertiserIds": ["A"]}
    )
    assert created["aliases"] == ["林林", "小琳"]
    updated = svc.upsert_host(db, {"hostId": "h1", "name": "小林2", "enabled": False})
    assert updated["name"] == "小林2" and updated["enabled"] is False
    assert db.scalar(select(func.count()).select_from(LiveHost)) == 1
    assert len(svc.list_hosts(db)) == 1
    assert svc.list_hosts(db, enabled_only=True) == []


def test_schedule_create_and_list(db):
    row = svc.create_schedule(
        db,
        {
            "advertiserId": "A",
            "date": "2026-12-20",
            "start": "2026-12-20 19:00:00",
            "end": "2026-12-20 23:00:00",
            "hostId": "h1",
        },
    )
    assert row["date"] == "2026-12-20"
    assert row["start"] == "2026-12-20 19:00:00"  # 返回北京时间
    assert db.scalar(select(func.count()).select_from(LiveHostSchedule)) == 1
    listed = svc.list_schedules(db, ["A"])
    assert listed[0]["hostId"] == "h1"


def test_persona_versions_latest_wins(db):
    first = svc.write_persona(
        db,
        {"scope": "room", "scopeId": "room-1", "source": "official", "dimensions": {"age": []}},
    )
    second = svc.write_persona(
        db,
        {
            "scope": "room",
            "scopeId": "room-1",
            "source": "ai_inferred",
            "dimensions": {"age": [{"label": "24-30", "share": 0.4}]},
            "confidence": 0.6,
            "modelVersion": "persona-v1",
        },
    )
    assert first["id"] != second["id"]
    assert db.scalar(select(func.count()).select_from(DimPersonaProfile)) == 2
    latest = svc.latest_persona(db, "room", "room-1")
    assert latest["id"] == second["id"]
    assert latest["modelVersion"] == "persona-v1"
    assert svc.latest_persona(db, "room", "room-none") is None
    with pytest.raises(svc.ManifestError):
        svc.write_persona(db, {"scope": "unknown", "scopeId": "x", "dimensions": {}})


# ---------------------------------------------------------------------------
# 权限
# ---------------------------------------------------------------------------


class _Role:
    def __init__(self, codes):
        self.permissions = [type("P", (), {"code": code})() for code in codes]


class _User:
    def __init__(self, codes):
        self.role = _Role(codes)


def test_write_permission_denied_for_readonly_role():
    dependency = api._require_any(api.WRITE_PERMS, "导入录屏")
    with pytest.raises(HTTPException) as exc:
        dependency(user=_User(["dashboard:view", "live:view:read"]))
    assert exc.value.status_code == 403


def test_read_permission_allows_dashboard_view():
    dependency = api._require_any(api.READ_PERMS, "查看录屏")
    assert dependency(user=_User(["dashboard:view"])) is not None
