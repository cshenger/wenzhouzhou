"""测试公共夹具。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import Settings  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_user_config_dir(tmp_path, monkeypatch):
    """测试一律使用独立临时用户配置目录，避免读写真实 %LOCALAPPDATA%\\wzz_ime。"""
    monkeypatch.setenv("WZZ_USER_CONFIG_DIR", str(tmp_path / "user_cfg"))


@pytest.fixture
def make_settings(tmp_path):
    def _make(**overrides) -> Settings:
        base = dict(
            siliconflow_api_key="test-key-not-real",
            chroma_persist_dir=tmp_path / "chroma_db",
            word_set_path=tmp_path / "word_set.json",
            log_level="WARNING",
        )
        base.update(overrides)
        return Settings(**base)

    return _make
