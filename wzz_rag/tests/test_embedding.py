from __future__ import annotations

import json

import httpx
import pytest

from app.embedding import EmbeddingClient, EmbeddingError


def _make_client(handler, **kwargs):
    sleeps: list[float] = []
    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    params = dict(
        api_key="sk-secret-test-key",
        url="https://example.test/v1/embeddings",
        model="BAAI/bge-large-zh-v1.5",
        dimension=4,
        batch_size=2,
        timeout=5.0,
        max_retries=2,
        backoff_base=0.25,
        max_input_chars=50,
        client=http_client,
        sleep_fn=sleeps.append,
    )
    params.update(kwargs)
    return EmbeddingClient(**params), sleeps


def _ok_response(texts: list[str], dim: int = 4) -> httpx.Response:
    # 让向量可区分文本：首元素取文本长度
    data = [
        {"embedding": [float(len(t))] + [0.1] * (dim - 1), "index": i}
        for i, t in enumerate(texts)
    ]
    return httpx.Response(200, json={"data": data})


def test_batching_and_order():
    calls: list[list[str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body["input"])
        assert body["model"] == "BAAI/bge-large-zh-v1.5"
        assert body["encoding_format"] == "float"
        assert request.headers["authorization"] == "Bearer sk-secret-test-key"
        return _ok_response(body["input"])

    client, _ = _make_client(handler)
    texts = ["一", "二二", "三三三", "四四四四", "五五五五五"]
    vectors = client.embed_batch(texts)
    assert [len(c) for c in calls] == [2, 2, 1]
    assert [len(v) for v in vectors] == [4, 4, 4, 4, 4]
    assert [v[0] for v in vectors] == [1.0, 2.0, 3.0, 4.0, 5.0]


def test_embed_one_empty_batch():
    client, _ = _make_client(lambda req: _ok_response([]))
    assert client.embed_batch([]) == []


def test_retry_on_5xx_then_success():
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        if state["n"] == 1:
            return httpx.Response(503, text="upstream busy")
        return _ok_response(json.loads(request.content)["input"])

    client, sleeps = _make_client(handler, max_retries=2, backoff_base=0.25)
    vec = client.embed_one("测试")
    assert state["n"] == 2
    assert vec[0] == 2.0
    assert sleeps == [0.25]


def test_retry_exhausted_raises_and_hides_key():
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        return httpx.Response(500, text="server error")

    client, sleeps = _make_client(handler, max_retries=2, backoff_base=0.1)
    with pytest.raises(EmbeddingError) as exc_info:
        client.embed_one("测试")
    assert state["n"] == 3
    assert sleeps == [0.1, 0.2]
    assert "sk-secret-test-key" not in str(exc_info.value)


def test_no_retry_on_4xx():
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        return httpx.Response(401, json={"message": "invalid api key"})

    client, _ = _make_client(handler)
    with pytest.raises(EmbeddingError) as exc_info:
        client.embed_one("测试")
    assert state["n"] == 1
    assert "401" in str(exc_info.value)


def test_timeout_is_retried():
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        if state["n"] == 1:
            raise httpx.ReadTimeout("timed out", request=request)
        return _ok_response(json.loads(request.content)["input"])

    client, _ = _make_client(handler, max_retries=1, backoff_base=0.0)
    vec = client.embed_one("abc")
    assert state["n"] == 2
    assert vec[0] == 3.0


def test_dimension_mismatch_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"embedding": [0.1, 0.2], "index": 0}]})

    client, _ = _make_client(handler, dimension=4)
    with pytest.raises(EmbeddingError, match="维度"):
        client.embed_one("测试")


def test_count_mismatch_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"embedding": [0.1] * 4, "index": 0}]})

    client, _ = _make_client(handler)
    with pytest.raises(EmbeddingError, match="条数"):
        client.embed_batch(["a", "b"])


def test_long_text_truncated_keeping_head():
    captured: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        texts = json.loads(request.content)["input"]
        captured.extend(texts)
        return _ok_response(texts)

    client, _ = _make_client(handler, max_input_chars=10)
    long_text = "成语：这是一段很长的释义内容，需要被截断。"
    client.embed_one(long_text)
    assert len(captured[0]) == 10
    assert captured[0] == long_text[:10]


def test_missing_api_key_raises():
    with pytest.raises(EmbeddingError, match="SILICONFLOW_API_KEY"):
        EmbeddingClient(api_key="", dimension=4)


# ------------------------- 本地 Ollama /api/embed -------------------------


def _ollama_client(handler, **kwargs):
    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    params = dict(
        provider="ollama",
        url="http://localhost:11434",
        model="quentinz/bge-large-zh-v1.5",
        dimension=4,
        batch_size=4,
        timeout=5.0,
        max_retries=0,
        keep_alive="30m",
        client=http_client,
    )
    params.update(kwargs)
    return EmbeddingClient(**params)


def test_ollama_embed_batch_without_api_key_and_url_normalized():
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/embed"
        assert "authorization" not in request.headers
        body = json.loads(request.content)
        calls.append(body)
        assert body["model"] == "quentinz/bge-large-zh-v1.5"
        assert body["keep_alive"] == "30m"
        return httpx.Response(
            200,
            json={"embeddings": [[float(len(t)), 0.2, 0.3, 0.4] for t in body["input"]]},
        )

    client = _ollama_client(handler)
    assert client.url == "http://localhost:11434/api/embed"
    vecs = client.embed_batch(["一", "二二", "三三三"])
    assert [v[0] for v in vecs] == [1.0, 2.0, 3.0]
    assert len(calls) == 1


def test_ollama_url_already_has_embed_suffix():
    client = _ollama_client(lambda req: httpx.Response(200, json={"embeddings": [[0.1] * 4]}), url="http://127.0.0.1:11434/api/embed/")
    assert client.url == "http://127.0.0.1:11434/api/embed"


def test_ollama_dimension_and_count_mismatch_raise():
    client = _ollama_client(lambda req: httpx.Response(200, json={"embeddings": [[0.1, 0.2]]}))
    with pytest.raises(EmbeddingError, match="维度"):
        client.embed_one("测试")

    client2 = _ollama_client(lambda req: httpx.Response(200, json={"embeddings": [[0.1] * 4]}))
    with pytest.raises(EmbeddingError, match="条数"):
        client2.embed_batch(["a", "b"])


def test_ollama_404_error_mentions_ollama_not_key():
    client = _ollama_client(lambda req: httpx.Response(404, text='{"error":"model not found"}'))
    with pytest.raises(EmbeddingError) as exc_info:
        client.embed_one("测试")
    assert "Ollama Embedding" in str(exc_info.value)
    assert "404" in str(exc_info.value)
