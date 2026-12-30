"""build_index.py 的中断 / 断点续做测试（FakeEmbedding + 临时 Chroma，不碰外网）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import scripts.build_index as build_index  # noqa: E402
from app.embedding import EmbeddingError  # noqa: E402
from app.vector_store import VectorStore  # noqa: E402


class FakeEmbedding:
    """可控的假 Embedding：在第 fail_on_call 批抛错/中断，以此模拟中断或超时。"""

    state: dict = {}

    def __init__(self, api_key, **kwargs):
        assert api_key, "api_key 应已注入"
        self.dim = kwargs.get("dimension", 4)
        self.calls = 0

    def embed_batch(self, texts):
        self.calls += 1
        st = self.state
        if st.get("interrupt_on_call") == self.calls:
            raise KeyboardInterrupt()
        if st.get("fail_on_call") == self.calls:
            raise EmbeddingError("模拟超时重试耗尽")
        return [[0.1] * self.dim for _ in texts]

    def close(self):
        pass


@pytest.fixture
def env_setup(tmp_path, monkeypatch):
    """构造 20 条成语数据 + 临时 .env，并把 build_index.EmbeddingClient 换成 FakeEmbedding。"""
    data = [
        {"word": f"成语{i:02d}", "pinyin": "p", "explanation": f"释义{i}", "derivation": "", "example": ""}
        for i in range(20)
    ]
    idiom_path = tmp_path / "idiom.json"
    idiom_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    chroma_dir = tmp_path / "chroma_db"
    word_set = tmp_path / "index" / "word_set.json"
    env_path = tmp_path / ".env"
    env_path.write_text(
        "\n".join(
            [
                "SILICONFLOW_API_KEY=test-key",
                "EMBED_BATCH_SIZE=4",
                f"IDIOM_DATA_PATH={idiom_path}",
                f"CHROMA_PERSIST_DIR={chroma_dir}",
                f"WORD_SET_PATH={word_set}",
                "LOG_LEVEL=WARNING",
            ]
        ),
        encoding="utf-8",
    )
    FakeEmbedding.state = {}
    monkeypatch.setattr(build_index, "EmbeddingClient", FakeEmbedding)
    return {
        "env_path": env_path,
        "chroma_dir": chroma_dir,
        "word_set": word_set,
        "count": len(data),
    }


def _run(env_setup, *extra_args) -> int:
    argv = ["build_index.py", "--env-file", str(env_setup["env_path"]), "--config", str(env_setup["env_path"].parent / "no-config.yaml"), *extra_args]
    return build_index.main_with_argv(argv) if hasattr(build_index, "main_with_argv") else _run_patched(env_setup, argv)


def _run_patched(env_setup, argv):
    from unittest.mock import patch

    with patch.object(sys, "argv", argv):
        return build_index.main()


def test_interrupt_then_resume(env_setup):
    # 第 3 批（第 9~12 条）中断：前 2 批 8 条应落盘
    FakeEmbedding.state = {"interrupt_on_call": 3}
    code = _run(env_setup)
    assert code == 130
    store = VectorStore(persist_dir=env_setup["chroma_dir"], collection_name="idiom_rewrite")
    assert store.count() == 8
    ws = json.loads(env_setup["word_set"].read_text(encoding="utf-8"))
    assert ws["partial"] is True
    assert ws["count"] == 8

    # 断点续做：只补剩余 12 条
    FakeEmbedding.state = {}
    code = _run(env_setup, "--resume")
    assert code == 0
    assert store.count() == 20
    ws = json.loads(env_setup["word_set"].read_text(encoding="utf-8"))
    assert ws["partial"] is False
    assert ws["count"] == 20
    assert len(ws["idioms"]) == 20
    assert store.existing_ids() == {f"idiom_成语{i:02d}" for i in range(20)}


def test_embedding_failure_keeps_progress_and_resumes(env_setup):
    FakeEmbedding.state = {"fail_on_call": 3}
    code = _run(env_setup)
    assert code == 1
    store = VectorStore(persist_dir=env_setup["chroma_dir"], collection_name="idiom_rewrite")
    assert store.count() == 8

    FakeEmbedding.state = {}
    code = _run(env_setup, "--resume")
    assert code == 0
    assert store.count() == 20


def test_resume_when_already_complete(env_setup):
    assert _run(env_setup) == 0
    assert _run(env_setup, "--resume") == 0
    store = VectorStore(persist_dir=env_setup["chroma_dir"], collection_name="idiom_rewrite")
    assert store.count() == 20
