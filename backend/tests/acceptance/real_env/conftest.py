"""真实环境用例夹具：默认全部跳过，只在联调机上显式开启。

开启方式（在能访问千川运行机的机器上执行）：
    QC_REAL_ENV=1 \\
    QC_REAL_BASE_URL=http://127.0.0.1:8000 \\
    QC_REAL_USERNAME=admin QC_REAL_PASSWORD=*** \\
    QC_REAL_ADV_A30=1721805372122123 QC_REAL_ADV_B25=1750433182156815 \\
    pytest tests/acceptance/real_env -q -s

说明：
1. 云端沙箱没有千川凭证与运行机网络，这些用例**只会被跳过**，不会伪造结果；
2. 拦截文案、平台报错原文统一写入证据文件（默认 pytest 临时目录，可用
   QC_REAL_EVIDENCE_DIR 指定），供手工验收附件引用。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

REQUIRED_ENV = (
    "QC_REAL_BASE_URL",
    "QC_REAL_USERNAME",
    "QC_REAL_PASSWORD",
)


def pytest_configure(config):
    config.addinivalue_line("markers", "p1_real_env: 需要真实千川环境与凭证的用例，默认跳过")


def _enabled() -> bool:
    return str(os.getenv("QC_REAL_ENV") or "").strip() in {"1", "true", "TRUE", "yes"}


@pytest.fixture(scope="session")
def real_env_config() -> dict:
    if not _enabled():
        pytest.skip(
            "真实环境用例默认跳过：未设置 QC_REAL_ENV=1（需要千川授权账户与运行机网络）"
        )
    missing = [name for name in REQUIRED_ENV if not str(os.getenv(name) or "").strip()]
    if missing:
        pytest.skip(f"真实环境用例缺少环境变量：{', '.join(missing)}")
    return {
        "base_url": str(os.getenv("QC_REAL_BASE_URL")).rstrip("/"),
        "username": str(os.getenv("QC_REAL_USERNAME")),
        "password": str(os.getenv("QC_REAL_PASSWORD")),
    }


@pytest.fixture(scope="session")
def real_client(real_env_config):
    httpx = pytest.importorskip("httpx", reason="真实环境用例需要 httpx")

    client = httpx.Client(base_url=real_env_config["base_url"], timeout=60.0)
    response = client.post(
        "/api/v1/auth/login",
        json={
            "username": real_env_config["username"],
            "password": real_env_config["password"],
        },
    )
    if response.status_code != 200:
        pytest.skip(f"真实环境登录失败（{response.status_code}）：{response.text[:200]}")

    token = response.json().get("token") or ""
    if not token:
        pytest.skip("真实环境登录成功但没有返回 token")

    client.headers.update({"Authorization": f"Bearer {token}"})
    try:
        yield client
    finally:
        client.close()


@pytest.fixture(scope="session")
def evidence_writer():
    """把拦截文案 / 平台报错原文落盘，作为手工验收附件。"""

    directory = Path(
        os.getenv("QC_REAL_EVIDENCE_DIR")
        or Path(os.getenv("PYTEST_TMPDIR") or "/tmp") / "p1_real_evidence"
    )
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"p1_real_env_{time.strftime('%Y%m%d_%H%M%S')}.jsonl"

    def _write(case_id: str, payload: dict) -> Path:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {"caseId": case_id, "at": time.strftime("%Y-%m-%d %H:%M:%S"), **payload},
                    ensure_ascii=False,
                )
                + "\n"
            )
        return path

    return _write
