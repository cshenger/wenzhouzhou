"""运行时配置接口（/config、/config/verify、/settings）、脱敏与热更新单元测试（全 Mock）。"""
from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings, load_settings, load_user_meta, mask_secret, user_settings_path
from app.llm import LLMError, OpenAIClient
from app.main import create_app


class FakePipeline:
    def __init__(self, settings):
        self.settings = settings
        self.closed = False
        self.vector_store = None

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


def make_client(settings: Settings):
    created: list[FakePipeline] = []

    def factory(s: Settings) -> FakePipeline:
        p = FakePipeline(s)
        created.append(p)
        return p

    app = create_app(settings=settings, pipeline_factory=factory)
    return TestClient(app), app, created


def test_get_config_masks_keys_and_exposes_flags(make_settings):
    settings = make_settings(
        siliconflow_api_key="sk-test-silicon-123456abcd",
        openai_api_key="sk-openai-secret-9876wxyz",
    )
    client, _, _ = make_client(settings)
    with client:
        r = client.get("/config")
        assert r.status_code == 200
        text = r.text
        assert "sk-test-silicon-123456abcd" not in text
        assert "sk-openai-secret-9876wxyz" not in text
        body = r.json()
        assert body["has_api_key"] is True
        assert body["api_key_masked"] == "sk-****abcd"
        assert body["openai_api_key_masked"] == "sk-****wxyz"
        assert body["configured"] is True
        assert isinstance(body["settings_version"], int)
        assert isinstance(body["index_ready"], bool)
        assert body["translate_enabled"] is True
        assert body["rewrite_timeout_ms"] == 6000


def test_mask_secret_formats():
    assert mask_secret("") == ""
    assert mask_secret("short") == "****"
    assert mask_secret("sk-1234567890abcd") == "sk-****abcd"


def test_put_config_persists_atomically_and_keeps_key(make_settings):
    settings = make_settings(siliconflow_api_key="sk-existing-key-11223344")
    client, app, created = make_client(settings)
    with client:
        before_count = len(created)
        r = client.put(
            "/config",
            json={
                "translate_enabled": False,
                "rewrite_timeout_ms": 8000,
                "siliconflow_api_key": "",  # 空值表示保留已存 Key
            },
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["saved"] is True
        assert body["translate_enabled"] is False
        assert body["rewrite_timeout_ms"] == 8000
        assert body["has_api_key"] is True

        # 只改输入法行为，不重建 pipeline，但运行时 settings 已更新
        assert len(created) == before_count
        assert app.state.settings.translate_enabled is False
        assert app.state.settings.siliconflow_api_key == "sk-existing-key-11223344"

        # 用户设置文件存在且优先级高于进程环境变量
        assert user_settings_path().is_file()
        reloaded = load_settings()
        assert reloaded.translate_enabled is False
        assert reloaded.rewrite_timeout_ms == 8000

        # 改模型触发 pipeline 热更新与旧实例关闭
        old_pipe = app.state.pipeline
        r2 = client.put("/config", json={"ollama_model": "custom-model:1b"})
        assert r2.status_code == 200
        assert r2.json()["ollama_model"] == "custom-model:1b"
        assert len(created) == before_count + 1
        assert old_pipe.closed is True
        assert app.state.pipeline is created[-1]


def test_put_config_validation_and_safe_urls(make_settings):
    client, _, _ = make_client(make_settings())
    with client:
        assert client.put("/config", json={"rewrite_timeout_ms": 2000}).status_code == 400
        assert client.put("/config", json={"rewrite_timeout_ms": 20000}).status_code == 400
        assert client.put("/config", json={"embed_dimension": 0}).status_code == 400
        assert client.put("/config", json={"translate_enabled": "yes"}).status_code == 400
        # 禁止局域网明文 HTTP 外泄 Key
        assert (
            client.put(
                "/config",
                json={"llm_provider": "openai", "openai_base_url": "http://192.168.1.50/v1", "openai_model": "m"},
            ).status_code
            == 400
        )
        assert (
            client.put("/config", json={"siliconflow_embed_url": "http://10.0.0.2/embeddings"}).status_code
            == 400
        )
        # 本机 http 与远程 https 均允许
        assert (
            client.put("/config", json={"ollama_base_url": "http://127.0.0.1:11434"}).status_code
            == 200
        )
        # openai 提供方缺 base_url 或 model 拒绝保存
        assert client.put("/config", json={"llm_provider": "openai"}).status_code == 400


def test_index_rebuild_required_detected_from_word_set(make_settings, tmp_path):
    ws = tmp_path / "word_set.json"
    ws.write_text(json.dumps({"embedding_model": "BAAI/bge-large-zh-v1.5", "dimension": 1024}), encoding="utf-8")
    settings = make_settings(word_set_path=ws, embed_provider="siliconflow")
    client, _, _ = make_client(settings)
    with client:
        assert client.get("/config").json()["index_rebuild_required"] is False
        r = client.put("/config", json={"embed_dimension": 768})
        assert r.status_code == 200
        assert r.json()["index_rebuild_required"] is True
        # 模拟用户重新执行 build_index.py 更新了 word_set.json 元数据
        ws.write_text(json.dumps({"embedding_model": "BAAI/bge-large-zh-v1.5", "dimension": 768}), encoding="utf-8")
        assert client.get("/config").json()["index_rebuild_required"] is False


def test_local_embed_provider_requires_no_key_and_flags_stale_index(make_settings, tmp_path):
    ws = tmp_path / "word_set.json"
    # 预构建索引记录的是 SiliconFlow 模型，切到本地 Ollama 默认模型后必须提示重建索引
    ws.write_text(json.dumps({"embedding_model": "BAAI/bge-large-zh-v1.5", "dimension": 1024}), encoding="utf-8")
    settings = make_settings(word_set_path=ws, siliconflow_api_key="", embed_provider="ollama")
    client, _, _ = make_client(settings)
    with client:
        cfg = client.get("/config").json()
        assert cfg["configured"] is True
        assert cfg["embed_provider"] == "ollama"
        assert cfg["index_rebuild_required"] is True
        # 切回 siliconflow 模型名后不再判定为不一致（此处改用 ollama_embed_model 模拟已重建）
        ws.write_text(
            json.dumps({"embedding_model": "quentinz/bge-large-zh-v1.5", "dimension": 1024}),
            encoding="utf-8",
        )
        assert client.get("/config").json()["index_rebuild_required"] is False
        # 非法 embed_provider 拒绝保存
        assert client.put("/config", json={"embed_provider": "unknown"}).status_code == 400


def test_reset_defaults_returns_ollama_default_and_keeps_key(make_settings):
    settings = make_settings(siliconflow_api_key="sk-keep-me-12345678")
    client, _, _ = make_client(settings)
    with client:
        client.put(
            "/config",
            json={"llm_provider": "openai", "openai_base_url": "https://api.example.com/v1", "openai_model": "foo", "siliconflow_api_key": "sk-user-file-key-99998888"},
        )
        r = client.put("/config", json={"reset_defaults": True})
        assert r.status_code == 200
        b = r.json()
        assert b["llm_provider"] == "ollama"
        assert b["ollama_model"] == "openbmb/minicpm5-2b"
        assert b["translate_enabled"] is True
        # Key 仍保留，不因恢复默认而丢失
        assert b["has_api_key"] is True
        assert b["api_key_masked"] != ""


def test_config_verify_target_and_key_preservation(make_settings, monkeypatch):
    captured = {}

    def fake_verify(s: Settings, target: str = "all"):
        captured["target"] = target
        captured["sf_key"] = s.siliconflow_api_key
        captured["model"] = s.openai_model
        return {"llm_ok": True, "llm_message": "ok", "embed_ok": None, "embed_message": "skip"}

    monkeypatch.setattr("app.main.verify_connections", fake_verify)
    settings = make_settings(siliconflow_api_key="sk-env-key-55556666")
    client, _, _ = make_client(settings)
    with client:
        r = client.post(
            "/config/verify",
            json={"target": "llm", "llm_provider": "openai", "openai_base_url": "https://api.foo.com/v1", "openai_model": "bar-model"},
        )
        assert r.status_code == 200
        assert r.json()["embed_ok"] is None
        assert captured["target"] == "llm"
        assert captured["sf_key"] == "sk-env-key-55556666"  # 未重填 Key 时沿用 .env 的 Key
        assert captured["model"] == "bar-model"
        assert "sk-env-key-55556666" not in r.text


def test_settings_html_served(make_settings):
    client, _, _ = make_client(make_settings())
    with client:
        r = client.get("/settings")
        assert r.status_code == 200
        assert "text/html" in r.headers["content-type"]
        for kw in (
            "文绉绉 · 设置", "SiliconFlow API Key", "/config/verify", "文绉绉翻译", "成语接龙热键",
            "恢复默认设置", "/logo.png", 'id="top_k"', 'id="max_candidates"', "#1F8465",
        ):
            assert kw in r.text
        logo = client.get("/logo.png")
        assert logo.status_code == 200
        assert logo.headers["content-type"] == "image/png"


def test_put_config_top_k_and_max_candidates(make_settings):
    settings = make_settings()
    client, _, _ = make_client(settings)
    with client:
        assert client.get("/config").json()["top_k"] == 10
        r = client.put("/config", json={"top_k": 12, "max_candidates": 8})
        assert r.status_code == 200
        assert r.json()["top_k"] == 12
        assert r.json()["max_candidates"] == 8
        assert client.put("/config", json={"top_k": 0}).status_code == 400
        assert client.put("/config", json={"max_candidates": 200}).status_code == 400


def test_health_has_new_fields(make_settings):
    client, _, _ = make_client(make_settings())
    with client:
        h = client.get("/health").json()
        assert h["llm_provider"] == "ollama"
        assert h["configured"] is True
        assert "settings_version" in h
        assert h["index_ready"] is True


def test_corrupted_user_settings_file_is_ignored(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    (cfg_dir / "settings.json").write_text("{broken json", encoding="utf-8")
    monkeypatch.setenv("WZZ_USER_CONFIG_DIR", str(cfg_dir))
    s = load_settings()
    assert s.translate_enabled is True


# -------------------- OpenAI 兼容客户端 --------------------


def test_openai_client_chat_and_url_forms():
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        assert request.headers.get("Authorization") == "Bearer sk-secret-token-1234"
        body = json.loads(request.content.decode("utf-8"))
        assert body["model"] == "my-model"
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "  润色后文本  "}}]})

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    for base, expected in [
        ("https://api.example.com/v1", "https://api.example.com/v1/chat/completions"),
        ("https://api.example.com", "https://api.example.com/v1/chat/completions"),
        ("https://api.example.com/v1/chat/completions", "https://api.example.com/v1/chat/completions"),
    ]:
        c = OpenAIClient(base_url=base, api_key="sk-secret-token-1234", model="my-model", client=http_client)
        out = c.chat([{"role": "user", "content": "测试"}])
        assert out == "润色后文本"
        assert seen_urls[-1] == expected


def test_openai_client_format_fallback_and_safe_error():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        calls.append(body)
        if "response_format" in body:
            return httpx.Response(400, json={"error": "response_format unsupported"})
        return httpx.Response(401, json={"error": "invalid key"})

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    c = OpenAIClient(base_url="https://api.example.com/v1", api_key="sk-topsecret-abcd", model="m", client=http_client)
    with pytest.raises(LLMError) as ei:
        c.chat([{"role": "user", "content": "hi"}])
    assert len(calls) == 2  # 带 response_format 400 后去掉重试
    assert "response_format" not in calls[1]
    assert "sk-topsecret-abcd" not in str(ei.value)


def test_pipeline_from_settings_uses_openai_provider(tmp_path, make_settings, monkeypatch):
    from app.pipeline import RewritePipeline

    ws = tmp_path / "word_set.json"
    ws.write_text(json.dumps({"idioms": ["一丝不苟"], "words": []}), encoding="utf-8")

    class DummyStore:
        def __init__(self, **kwargs):
            pass

        def count(self) -> int:
            return 10

    monkeypatch.setattr("app.pipeline.VectorStore", DummyStore)
    s = make_settings(
        llm_provider="openai",
        openai_base_url="https://api.example.com/v1",
        openai_api_key="sk-test",
        openai_model="gpt-x",
        word_set_path=ws,
    )
    p = RewritePipeline.from_settings(s)
    try:
        assert isinstance(p.llm, OpenAIClient)
    finally:
        p.close()


# -------------------- 个性化模型参数与模型列表拉取 --------------------


def test_put_config_advanced_model_fields_and_hot_reload(make_settings):
    client, app, created = make_client(make_settings(siliconflow_api_key="sk-sf-1234567890"))
    with client:
        before = len(created)
        payload = {
            "llm_provider": "ollama",
            "ollama_base_url": "http://192.168.1.88:11434",  # 局域网 Ollama 允许 http
            "ollama_model": "qwen3.5:4b",
            "ollama_num_ctx": 16384,
            "ollama_keep_alive": "5m",
            "ollama_think_normalize": True,
            "ollama_think_rewrite": True,
            "ollama_thinking_budget": 2048,
            "ollama_seed": -1,
            "llm_temperature": 0.2,
            "ollama_max_tokens_rewrite": 512,
            "ollama_format_json": False,
        }
        r = client.put("/config", json=payload)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ollama_num_ctx"] == 16384
        assert body["ollama_think_rewrite"] is True
        assert body["ollama_seed"] == -1
        assert body["llm_temperature"] == 0.2
        assert body["ollama_format_json"] is False
        assert body["ollama_base_url"] == "http://192.168.1.88:11434"
        assert len(created) == before + 1  # 高级参数变更也触发流水线热更新


def test_new_model_fields_validation_ranges(make_settings):
    client, _, _ = make_client(make_settings())
    with client:
        for bad in (
            {"llm_temperature": 3.0},
            {"ollama_num_ctx": 128},
            {"ollama_seed": -2},
            {"ollama_thinking_budget": -1},
            {"ollama_think_rewrite": "yes"},
            {"openai_reasoning_effort": "extreme"},
            {"ollama_base_url": "http://8.8.8.8:11434"},  # 公网明文 http 仍禁止
        ):
            assert client.put("/config", json=bad).status_code == 400, bad
        ok = client.put("/config", json={"openai_reasoning_effort": "low", "ollama_seed": 0})
        assert ok.status_code == 200
        assert ok.json()["openai_reasoning_effort"] == "low"


def test_post_config_models_ollama_and_openai(make_settings, monkeypatch):
    from app.llm import OllamaClient, OpenAIClient

    monkeypatch.setattr(OllamaClient, "list_models", lambda self, timeout=None: ["qwen3.5:4b", "openbmb/minicpm5-2b:latest"])
    monkeypatch.setattr(OpenAIClient, "list_models", lambda self, timeout=None: ["deepseek-chat", "deepseek-reasoner"])
    monkeypatch.setattr(OllamaClient, "close", lambda self: None)
    monkeypatch.setattr(OpenAIClient, "close", lambda self: None)

    client, _, _ = make_client(make_settings(siliconflow_api_key="sk-sf-123456"))
    with client:
        r = client.post("/config/models", json={"llm_provider": "ollama", "ollama_base_url": "http://localhost:11434"})
        assert r.status_code == 200
        assert r.json()["ok"] is True
        assert "qwen3.5:4b" in r.json()["models"]

        r2 = client.post("/config/models", json={"llm_provider": "openai", "openai_base_url": "https://api.deepseek.com/v1"})
        assert r2.status_code == 200
        assert r2.json()["models"] == ["deepseek-chat", "deepseek-reasoner"]

        # 服务端不可达时不抛 500，而是返回友好 message 且不回显 Key
        def boom(self, timeout=None):
            raise LLMError("无法获取模型列表")

        monkeypatch.setattr(OpenAIClient, "list_models", boom)
        r3 = client.post("/config/models", json={"llm_provider": "openai", "openai_base_url": "https://api.deepseek.com/v1", "openai_api_key": "sk-secret-never-leak"})
        assert r3.status_code == 200
        assert r3.json()["ok"] is False
        assert "sk-secret-never-leak" not in r3.text


def test_settings_html_exposes_advanced_controls(make_settings):
    client, _, _ = make_client(make_settings())
    with client:
        text = client.get("/settings").text
        for kw in ("ollama_num_ctx", "ollama_think_rewrite", "ollama_thinking_budget",
                   "llm_temperature", "openai_reasoning_effort", "/config/models", "拉取模型列表"):
            assert kw in text


# -------------------- 个性化模型参数与模型列表拉取 --------------------


def test_put_config_advanced_model_fields_and_hot_reload(make_settings):
    client, app, created = make_client(make_settings(siliconflow_api_key="sk-sf-1234567890"))
    with client:
        before = len(created)
        payload = {
            "llm_provider": "ollama",
            "ollama_base_url": "http://192.168.1.88:11434",  # 局域网 Ollama 允许 http
            "ollama_model": "qwen3.5:4b",
            "ollama_num_ctx": 16384,
            "ollama_keep_alive": "5m",
            "ollama_think_normalize": True,
            "ollama_think_rewrite": True,
            "ollama_thinking_budget": 2048,
            "ollama_seed": -1,
            "llm_temperature": 0.2,
            "ollama_max_tokens_rewrite": 512,
            "ollama_format_json": False,
        }
        r = client.put("/config", json=payload)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ollama_num_ctx"] == 16384
        assert body["ollama_think_rewrite"] is True
        assert body["ollama_seed"] == -1
        assert body["llm_temperature"] == 0.2
        assert body["ollama_format_json"] is False
        assert body["ollama_base_url"] == "http://192.168.1.88:11434"
        assert len(created) == before + 1  # 高级参数变更也触发流水线热更新


def test_new_model_fields_validation_ranges(make_settings):
    client, _, _ = make_client(make_settings())
    with client:
        for bad in (
            {"llm_temperature": 3.0},
            {"ollama_num_ctx": 128},
            {"ollama_seed": -2},
            {"ollama_thinking_budget": -1},
            {"ollama_think_rewrite": "yes"},
            {"openai_reasoning_effort": "extreme"},
            {"ollama_base_url": "http://8.8.8.8:11434"},  # 公网明文 http 仍禁止
        ):
            assert client.put("/config", json=bad).status_code == 400, bad
        ok = client.put("/config", json={"openai_reasoning_effort": "low", "ollama_seed": 0})
        assert ok.status_code == 200
        assert ok.json()["openai_reasoning_effort"] == "low"


def test_post_config_models_ollama_and_openai(make_settings, monkeypatch):
    from app.llm import OllamaClient, OpenAIClient

    monkeypatch.setattr(OllamaClient, "list_models", lambda self, timeout=None: ["qwen3.5:4b", "openbmb/minicpm5-2b:latest"])
    monkeypatch.setattr(OpenAIClient, "list_models", lambda self, timeout=None: ["deepseek-chat", "deepseek-reasoner"])
    monkeypatch.setattr(OllamaClient, "close", lambda self: None)
    monkeypatch.setattr(OpenAIClient, "close", lambda self: None)

    client, _, _ = make_client(make_settings(siliconflow_api_key="sk-sf-123456"))
    with client:
        r = client.post("/config/models", json={"llm_provider": "ollama", "ollama_base_url": "http://localhost:11434"})
        assert r.status_code == 200
        assert r.json()["ok"] is True
        assert "qwen3.5:4b" in r.json()["models"]

        r2 = client.post("/config/models", json={"llm_provider": "openai", "openai_base_url": "https://api.deepseek.com/v1"})
        assert r2.status_code == 200
        assert r2.json()["models"] == ["deepseek-chat", "deepseek-reasoner"]

        # 服务端不可达时不抛 500，而是返回友好 message 且不回显 Key
        def boom(self, timeout=None):
            raise LLMError("无法获取模型列表")

        monkeypatch.setattr(OpenAIClient, "list_models", boom)
        r3 = client.post("/config/models", json={"llm_provider": "openai", "openai_base_url": "https://api.deepseek.com/v1", "openai_api_key": "sk-secret-never-leak"})
        assert r3.status_code == 200
        assert r3.json()["ok"] is False
        assert "sk-secret-never-leak" not in r3.text


def test_settings_html_exposes_advanced_controls(make_settings):
    client, _, _ = make_client(make_settings())
    with client:
        text = client.get("/settings").text
        for kw in ("ollama_num_ctx", "ollama_think_rewrite", "ollama_thinking_budget",
                   "llm_temperature", "openai_reasoning_effort", "/config/models", "拉取模型列表"):
            assert kw in text


def test_openai_client_available_when_models_list_uses_alias():
    """DeepSeek 等网关 /models 不列 deepseek-chat 别名，但对话可用，健康检查不应误报 degraded。"""
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "deepseek-v4-pro"}, {"id": "deepseek-flash"}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "好"}}]})

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    c = OpenAIClient(base_url="https://api.deepseek.com/v1", api_key="sk-test", model="deepseek-chat", client=http_client)
    assert c.is_available() is True
    assert c.has_model() is True


def test_openai_client_unavailable_when_chat_also_fails():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "other"}]})
        return httpx.Response(401, json={"error": "invalid key"})

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    c = OpenAIClient(base_url="https://api.deepseek.com/v1", api_key="sk-test", model="deepseek-chat", client=http_client)
    assert c.is_available() is False


def test_openai_client_available_when_models_list_uses_alias():
    """DeepSeek 等网关 /models 不列 deepseek-chat 别名，但对话可用，健康检查不应误报 degraded。"""
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "deepseek-v4-pro"}, {"id": "deepseek-flash"}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "好"}}]})

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    c = OpenAIClient(base_url="https://api.deepseek.com/v1", api_key="sk-test", model="deepseek-chat", client=http_client)
    assert c.is_available() is True
    assert c.has_model() is True


def test_openai_client_unavailable_when_chat_also_fails():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "other"}]})
        return httpx.Response(401, json={"error": "invalid key"})

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    c = OpenAIClient(base_url="https://api.deepseek.com/v1", api_key="sk-test", model="deepseek-chat", client=http_client)
    assert c.is_available() is False
