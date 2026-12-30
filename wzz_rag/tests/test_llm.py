from __future__ import annotations

import json

import httpx
import pytest

from app.llm import LLMError, OllamaClient


def _make_client(handler, **kwargs):
    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    params = dict(
        base_url="http://ollama.test",
        model="openbmb/minicpm5-2b",
        timeout=5.0,
        num_ctx=4096,
        client=http_client,
    )
    params.update(kwargs)
    return OllamaClient(**params)


def test_chat_payload_and_content():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"message": {"role": "assistant", "content": '{"idiom":"NONE"}'}, "done": True},
        )

    client = _make_client(handler)
    out = client.chat(
        [{"role": "user", "content": "hi"}],
        think=False,
        max_tokens=128,
        format_json=True,
    )
    assert out == '{"idiom":"NONE"}'
    assert captured["url"] == "http://ollama.test/api/chat"
    body = captured["body"]
    assert body["model"] == "openbmb/minicpm5-2b"
    assert body["stream"] is False
    assert body["think"] is False
    assert body["format"] == "json"
    assert body["options"]["num_ctx"] == 4096
    assert body["options"]["num_predict"] == 128
    assert body["options"]["temperature"] == 0.0
    assert body["options"]["seed"] == 42
    assert body["keep_alive"] == "30m"


def test_legacy_ollama_400_retries_without_think_and_format():
    payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        payloads.append(body)
        if "think" in body:
            return httpx.Response(400, json={"error": "unknown field think"})
        return httpx.Response(200, json={"message": {"content": "ok"}})

    client = _make_client(handler)
    out = client.chat([{"role": "user", "content": "hi"}], think=False, format_json=True)
    assert out == "ok"
    assert len(payloads) == 2
    assert "think" not in payloads[1]
    assert "format" not in payloads[1]
    assert payloads[1]["options"]["num_ctx"] == 4096


def test_connection_error_maps_to_llm_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = _make_client(handler)
    with pytest.raises(LLMError, match="Ollama"):
        client.chat([{"role": "user", "content": "hi"}])


def test_timeout_maps_to_llm_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=request)

    client = _make_client(handler)
    with pytest.raises(LLMError, match="超时"):
        client.chat([{"role": "user", "content": "hi"}])


def test_empty_content_falls_back_to_thinking():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": {"content": "", "thinking": "思考结果"}})

    client = _make_client(handler)
    assert client.chat([{"role": "user", "content": "hi"}]) == "思考结果"


def test_empty_content_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": {"content": "   "}})

    client = _make_client(handler)
    with pytest.raises(LLMError, match="空内容"):
        client.chat([{"role": "user", "content": "hi"}])


def test_http_error_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "model not found"})

    client = _make_client(handler)
    with pytest.raises(LLMError, match="404"):
        client.chat([{"role": "user", "content": "hi"}])


def test_list_models_and_has_model():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/tags"
        return httpx.Response(
            200,
            json={
                "models": [
                    {"name": "qwen3.5:4b", "model": "qwen3.5:4b"},
                    {"name": "openbmb/minicpm5-2b:latest", "model": "openbmb/minicpm5-2b:latest"},
                ]
            },
        )

    client = _make_client(handler)
    assert client.is_available() is True
    assert client.has_model() is True
    assert "qwen3.5:4b" in client.list_models()


def test_is_available_false_on_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    client = _make_client(handler)
    assert client.is_available() is False
    assert client.has_model() is False


def test_think_true_adds_thinking_budget_to_num_predict():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": '{"ok":1}', "thinking": "草稿"}})

    client = _make_client(handler, thinking_budget=800)
    out = client.chat([{"role": "user", "content": "hi"}], think=True, max_tokens=160, temperature=0.3)
    assert out == '{"ok":1}'
    assert captured["options"]["num_predict"] == 960
    assert captured["options"]["temperature"] == 0.3
    assert captured["think"] is True


def test_think_true_empty_content_does_not_return_reasoning_trace():
    def handler(request: httpx.Request) -> httpx.Response:
        # 思考耗尽 num_predict 时 content 为空，不能把思考草稿当成正文返回
        return httpx.Response(200, json={"message": {"content": "", "thinking": "让我想想这道题…"}})

    client = _make_client(handler)
    with pytest.raises(LLMError, match="思考"):
        client.chat([{"role": "user", "content": "hi"}], think=True, max_tokens=64)


def test_openai_reasoning_effort_sent_and_stripped_on_400():
    from app.llm import OpenAIClient

    payloads = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        payloads.append(body)
        if "reasoning_effort" in body:
            return httpx.Response(400, json={"error": "unsupported reasoning_effort"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    c = OpenAIClient(
        base_url="https://api.example.com/v1", api_key="sk-x", model="m",
        reasoning_effort="high", client=http_client,
    )
    assert c.chat([{"role": "user", "content": "hi"}]) == "ok"
    assert payloads[0]["reasoning_effort"] == "high"
    assert "reasoning_effort" not in payloads[1]


def test_think_true_adds_thinking_budget_to_num_predict():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": '{"ok":1}', "thinking": "草稿"}})

    client = _make_client(handler, thinking_budget=800)
    out = client.chat([{"role": "user", "content": "hi"}], think=True, max_tokens=160, temperature=0.3)
    assert out == '{"ok":1}'
    assert captured["options"]["num_predict"] == 960
    assert captured["options"]["temperature"] == 0.3
    assert captured["think"] is True


def test_think_true_empty_content_does_not_return_reasoning_trace():
    def handler(request: httpx.Request) -> httpx.Response:
        # 思考耗尽 num_predict 时 content 为空，不能把思考草稿当成正文返回
        return httpx.Response(200, json={"message": {"content": "", "thinking": "让我想想这道题…"}})

    client = _make_client(handler)
    with pytest.raises(LLMError, match="思考"):
        client.chat([{"role": "user", "content": "hi"}], think=True, max_tokens=64)


def test_openai_reasoning_effort_sent_and_stripped_on_400():
    from app.llm import OpenAIClient

    payloads = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        payloads.append(body)
        if "reasoning_effort" in body:
            return httpx.Response(400, json={"error": "unsupported reasoning_effort"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    c = OpenAIClient(
        base_url="https://api.example.com/v1", api_key="sk-x", model="m",
        reasoning_effort="high", client=http_client,
    )
    assert c.chat([{"role": "user", "content": "hi"}]) == "ok"
    assert payloads[0]["reasoning_effort"] == "high"
    assert "reasoning_effort" not in payloads[1]
