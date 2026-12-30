from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.embedding import EmbeddingError
from app.llm import LLMError
from app.main import create_app
from app.pipeline import PipelineNotReady
from app.schemas import Candidate, RewriteResponse


class FakePipeline:
    def __init__(self, settings, mode: str = "ok"):
        self.settings = settings
        self.mode = mode
        self.closed = False
        self.inputs: list[str] = []

    def rewrite(self, text: str) -> RewriteResponse:
        self.inputs.append(text)
        if self.mode == "embedding_error":
            raise EmbeddingError("SiliconFlow Embedding 服务异常（HTTP 503）")
        if self.mode == "llm_error":
            raise LLMError("无法连接 Ollama")
        if self.mode == "not_ready":
            raise PipelineNotReady("向量检索失败")
        return RewriteResponse(
            input=text,
            normalized_query="做事认真细致",
            rewritten="他做事一丝不苟，从不敷衍了事。",
            idiom="一丝不苟",
            used_idiom=True,
            reason="语义贴合",
            candidates=[Candidate(word="一丝不苟", score=0.91, explanation="形容认真。")],
            fallback=False,
            embedding_fallback=False,
            elapsed_ms=12.3,
        )

    def health(self) -> dict:
        return {
            "status": "ok",
            "indexed_count": 100,
            "word_set_size": 100,
            "ollama_available": True,
            "detail": "",
        }

    def close(self) -> None:
        self.closed = True


def build_client(make_settings, mode="ok", factory=None):
    settings = make_settings()
    app = create_app(
        settings=settings,
        pipeline_factory=factory or (lambda s: FakePipeline(s, mode=mode)),
    )
    return TestClient(app), app


def test_rewrite_ok(make_settings):
    client, _ = build_client(make_settings)
    with client:
        resp = client.post("/rewrite", json={"text": "他做事特别认真，一点都不马虎。"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["rewritten"] == "他做事一丝不苟，从不敷衍了事。"
    assert body["used_idiom"] is True
    assert body["idiom"] == "一丝不苟"
    assert body["fallback"] is False
    assert body["embedding_fallback"] is False
    assert body["candidates"][0]["word"] == "一丝不苟"
    assert body["candidates"][0]["score"] == pytest.approx(0.91)


@pytest.mark.parametrize("payload", [{"query": "你好"}, {"input": "你好"}, {"text": "你好"}])
def test_rewrite_accepts_field_aliases(make_settings, payload):
    client, _ = build_client(make_settings)
    with client:
        resp = client.post("/rewrite", json=payload)
    assert resp.status_code == 200


def test_rewrite_rejects_blank_text(make_settings):
    client, _ = build_client(make_settings)
    with client:
        assert client.post("/rewrite", json={"text": "   "}).status_code == 422
        assert client.post("/rewrite", json={"text": ""}).status_code == 422
        assert client.post("/rewrite", json={}).status_code == 422


@pytest.mark.parametrize(
    "mode,status,error",
    [
        ("embedding_error", 502, "embedding_error"),
        ("llm_error", 503, "llm_error"),
        ("not_ready", 503, "not_ready"),
    ],
)
def test_rewrite_error_mapping(make_settings, mode, status, error):
    client, _ = build_client(make_settings, mode=mode)
    with client:
        resp = client.post("/rewrite", json={"text": "测试"})
    assert resp.status_code == status
    assert resp.json()["error"] == error
    assert resp.json()["detail"]


def test_health_ok(make_settings):
    client, _ = build_client(make_settings)
    with client:
        resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["indexed_count"] == 100
    assert body["ollama_available"] is True
    assert body["version"] == "2.0.0"


def test_pipeline_init_failure_degrades_health_and_rewrite(make_settings):
    def broken_factory(settings):
        raise PipelineNotReady("词表文件不存在，请先运行 scripts/build_index.py")

    client, app = build_client(make_settings, factory=broken_factory)
    with client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "degraded"
        assert "build_index" in health.json()["detail"]

        resp = client.post("/rewrite", json={"text": "测试"})
        assert resp.status_code == 503
        assert "build_index" in resp.json()["detail"]


def test_pipeline_closed_on_shutdown(make_settings):
    holder: dict = {}

    def factory(settings):
        holder["pipeline"] = FakePipeline(settings)
        return holder["pipeline"]

    client, _ = build_client(make_settings, factory=factory)
    with client:
        assert holder["pipeline"].closed is False
    assert holder["pipeline"].closed is True
