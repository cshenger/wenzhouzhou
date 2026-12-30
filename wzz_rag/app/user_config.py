"""运行时用户配置：字段白名单/范围校验、脱敏视图、连通性自检。"""
from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlparse

from app.config import (
    Settings,
    load_user_meta,
    load_user_settings,
    mask_secret,
)
from app.embedding import EmbeddingClient
from app.llm import OllamaClient, OpenAIClient

# 允许通过 PUT /config 修改的普通字段
EDITABLE_FIELDS: set[str] = {
    "llm_provider",
    "ollama_base_url",
    "ollama_model",
    "ollama_keep_alive",
    "ollama_timeout",
    "ollama_num_ctx",
    "ollama_think_normalize",
    "ollama_think_rewrite",
    "ollama_format_json",
    "ollama_thinking_budget",
    "ollama_seed",
    "ollama_max_tokens_normalize",
    "ollama_max_tokens_select",
    "ollama_max_tokens_rewrite",
    "ollama_max_tokens_fallback",
    "openai_base_url",
    "openai_model",
    "openai_timeout",
    "openai_reasoning_effort",
    "llm_temperature",
    "embed_provider",
    "ollama_embed_model",
    "ollama_embed_url",
    "top_k",
    "max_candidates",
    "siliconflow_embed_url",
    "siliconflow_embed_model",
    "embed_dimension",
    "embed_timeout",
    "server_port",
    "translate_enabled",
    "hotkey_toggle",
    "hotkey_game",
    "hotkey_settings",
    "rewrite_timeout_ms",
    "loading_style",
    "allow_selected_text_replace",
}

BOOL_FIELDS: set[str] = {
    "translate_enabled",
    "allow_selected_text_replace",
    "ollama_think_normalize",
    "ollama_think_rewrite",
    "ollama_format_json",
}

SECRET_FIELDS: set[str] = {"siliconflow_api_key", "openai_api_key"}

INT_RANGES: dict[str, tuple[int, int]] = {
    "server_port": (1024, 65535),
    "rewrite_timeout_ms": (3000, 15000),
    "embed_dimension": (64, 8192),
    "top_k": (1, 100),
    "max_candidates": (1, 50),
    "ollama_num_ctx": (512, 131072),
    "ollama_thinking_budget": (0, 32768),
    "ollama_seed": (-1, 2147483647),
    "ollama_max_tokens_normalize": (16, 8192),
    "ollama_max_tokens_select": (16, 8192),
    "ollama_max_tokens_rewrite": (32, 32768),
    "ollama_max_tokens_fallback": (32, 32768),
}

FLOAT_RANGES: dict[str, tuple[float, float]] = {
    "ollama_timeout": (5.0, 300.0),
    "openai_timeout": (5.0, 300.0),
    "embed_timeout": (3.0, 60.0),
    "llm_temperature": (0.0, 2.0),
}

STR_LIMITS: dict[str, int] = {
    "ollama_base_url": 300,
    "ollama_model": 120,
    "ollama_keep_alive": 20,
    "openai_base_url": 300,
    "openai_model": 120,
    "ollama_embed_url": 300,
    "ollama_embed_model": 120,
    "siliconflow_embed_url": 300,
    "siliconflow_embed_model": 120,
    "hotkey_toggle": 64,
    "hotkey_game": 64,
    "hotkey_settings": 64,
    "loading_style": 64,
}

URL_FIELDS: set[str] = {
    "ollama_base_url",
    "openai_base_url",
    "siliconflow_embed_url",
}


def validate_service_url(url: str, field_name: str = "URL") -> str:
    """远程 API 地址安全校验：仅允许 https:// 或 http://localhost / http://127.0.0.1。

    防止明文 API Key 经局域网 HTTP 外泄。
    """
    s = (url or "").strip()
    if not s:
        raise ValueError(f"{field_name} 不能为空")
    parsed = urlparse(s)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" and host:
        return s
    if parsed.scheme == "http" and host in {"localhost", "127.0.0.1"}:
        return s
    raise ValueError(
        f"{field_name} 仅允许 https:// 地址或本机 http://localhost / http://127.0.0.1，"
        "禁止通过局域网明文 HTTP 传输 API Key"
    )


def validate_ollama_url(url: str) -> str:
    """Ollama 地址校验：允许 https、本机 http 以及局域网内网 IP http。

    OllamaClient 请求不携带 API Key，局域网自建 Ollama（如另一台台式机/服务器
    http://192.168.x.x:11434）属于常见用法，不应误拦截；公网明文 http 仍禁止。
    """
    s = (url or "").strip()
    if not s:
        raise ValueError("ollama_base_url 不能为空")
    parsed = urlparse(s)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" and host:
        return s
    if parsed.scheme == "http" and (
        host in {"localhost", "::1"}
        or host.startswith("127.")
        or host.startswith("10.")
        or host.startswith("192.168.")
        or host.endswith(".local")
        or host.startswith("169.254.")
        or _is_private_172(host)
    ):
        return s
    raise ValueError(
        "ollama_base_url 仅允许 https:// 地址、本机 http://localhost / 127.0.0.1 "
        "或局域网内网地址（如 http://192.168.x.x:11434）"
    )


def _is_private_172(host: str) -> bool:
    if not host.startswith("172."):
        return False
    parts = host.split(".")
    try:
        second = int(parts[1])
    except (IndexError, ValueError):
        return False
    return 16 <= second <= 31


def validate_overrides(
    data: Any, current_overrides: dict[str, Any] | None = None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """校验 PUT /config 增量 JSON。

    返回 (清洗后的待写入字段, meta 更新)。
    Key 字段传空字符串或 None 表示「保留已存 Key」；显式传 clear_xxx 为 True 才清空。
    """
    if not isinstance(data, dict):
        raise ValueError("请求体必须是 JSON 对象")

    base = dict(current_overrides or load_user_settings())
    meta: dict[str, Any] = {}
    cleaned: dict[str, Any] = {}

    for key, value in data.items():
        if key in {"reset", "reset_defaults", "settings_version", "index_rebuild_required"}:
            continue
        if key in {"clear_siliconflow_api_key", "clear_openai_api_key"}:
            if not isinstance(value, bool):
                raise ValueError(f"{key} 必须是布尔值")
            if value:
                cleaned[key[len("clear_") :]] = ""
            continue
        if key in SECRET_FIELDS:
            if value is None or (isinstance(value, str) and value.strip() == ""):
                continue
            if not isinstance(value, str) or len(value.strip()) > 200:
                raise ValueError(f"{key} 格式不正确")
            cleaned[key] = value.strip()
            continue
        if key not in EDITABLE_FIELDS:
            continue
        if value is None:
            raise ValueError(f"{key} 不能为 null")

        if key in INT_RANGES:
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{key} 必须是整数")
            lo, hi = INT_RANGES[key]
            if not lo <= value <= hi:
                raise ValueError(f"{key} 必须在 {lo}~{hi} 之间")
            cleaned[key] = value
        elif key in FLOAT_RANGES:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{key} 必须是数字")
            fv = float(value)
            lo, hi = FLOAT_RANGES[key]
            if not lo <= fv <= hi:
                raise ValueError(f"{key} 必须在 {lo}~{hi} 之间")
            cleaned[key] = fv
        elif key in BOOL_FIELDS:
            if not isinstance(value, bool):
                raise ValueError(f"{key} 必须是布尔值")
            cleaned[key] = value
        elif key == "llm_provider":
            if not isinstance(value, str) or value.strip().lower() not in {"ollama", "openai"}:
                raise ValueError("llm_provider 只能是 ollama 或 openai")
            cleaned[key] = value.strip().lower()
        elif key == "openai_reasoning_effort":
            if not isinstance(value, str) or value.strip().lower() not in {"", "low", "medium", "high"}:
                raise ValueError("openai_reasoning_effort 只能是空、low、medium 或 high")
            cleaned[key] = value.strip().lower()
        elif key == "embed_provider":
            if not isinstance(value, str) or value.strip().lower() not in {"ollama", "siliconflow"}:
                raise ValueError("embed_provider 只能是 ollama 或 siliconflow")
            cleaned[key] = value.strip().lower()
        else:
            if not isinstance(value, str):
                raise ValueError(f"{key} 必须是字符串")
            s = value.strip()
            limit = STR_LIMITS.get(key, 120)
            if len(s) > limit:
                raise ValueError(f"{key} 长度不能超过 {limit} 字符")
            if key == "ollama_base_url" and s:
                s = validate_ollama_url(s)
            elif key == "ollama_embed_url" and s:
                # 本地 Embedding 不携带 API Key，允许局域网 Ollama 地址；留空表示自动使用 ollama_base_url
                s = validate_ollama_url(s)
            elif key in URL_FIELDS and s:
                s = validate_service_url(s, key)
            if key in {"ollama_base_url", "ollama_model", "ollama_embed_model", "loading_style", "hotkey_toggle", "hotkey_game"} and not s:
                raise ValueError(f"{key} 不能为空")
            cleaned[key] = s

    # 合并已有用户覆盖项做跨字段一致性检查
    merged = dict(base)
    merged.update(cleaned)
    provider = str(merged.get("llm_provider", "ollama")).strip().lower()
    if provider == "openai":
        openai_url = str(merged.get("openai_base_url", "")).strip()
        openai_model = str(merged.get("openai_model", "")).strip()
        if not openai_url or not openai_model:
            raise ValueError("选择 OpenAI 兼容 API 时，必须填写 API Base URL 和模型名")
        validate_service_url(openai_url, "openai_base_url")
    elif provider == "ollama":
        ollama_url = str(merged.get("ollama_base_url", "http://localhost:11434")).strip()
        validate_ollama_url(ollama_url)

    # Embedding 提供方校验（与当前生效配置合并后判断）
    base_full = Settings(**{**Settings().model_dump(), **merged}).model_dump()
    if base_full["embed_provider"] == "ollama":
        validate_ollama_url(str(base_full["ollama_embed_url"] or base_full["ollama_base_url"]))
    else:
        validate_service_url(str(base_full["siliconflow_embed_url"]), "siliconflow_embed_url")

    # 修改 Embedding 模型或维度时，持久化「需重建索引」标记
    return cleaned, meta


def compute_index_rebuild_required(settings: Settings) -> bool:
    """对比已建索引（word_set.json）记录的 Embedding 模型/维度与当前配置是否一致。"""
    ws = settings.word_set_abs
    if ws.is_file():
        try:
            data = json.loads(ws.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                idx_model = data.get("embedding_model")
                idx_dim = data.get("dimension")
                if idx_model and idx_model != settings.effective_embed_model:
                    return True
                if isinstance(idx_dim, int) and idx_dim != int(settings.embed_dimension):
                    return True
                return False
        except Exception:  # pragma: no cover
            pass
    return False


def build_public_config(
    settings: Settings,
    *,
    meta: dict[str, Any] | None = None,
    pipeline_ready: bool = False,
    init_error: str = "",
    health_info: dict[str, Any] | None = None,
    explicit_user_file: bool = True,
) -> dict[str, Any]:
    """生成 GET /config 的脱敏响应，绝不包含任何 Key 明文。"""
    meta = dict(meta or load_user_meta())
    hi = health_info or {}
    index_ready = bool(pipeline_ready and (hi.get("indexed_count", 1) or 0) > 0)
    embed_key = settings.siliconflow_api_key
    openai_key = settings.openai_api_key

    return {
        "configured": settings.embedding_configured(),
        "settings_version": int(meta.get("settings_version", 1)),
        "index_ready": index_ready,
        "index_rebuild_required": compute_index_rebuild_required(settings),
        "pipeline_ready": bool(pipeline_ready),
        "init_error": init_error or "",
        "user_file_enabled": explicit_user_file,
        # 兼容文档顶层字段：默认指 SiliconFlow Embedding Key
        "has_api_key": bool(embed_key.strip()),
        "api_key_masked": mask_secret(embed_key),
        "siliconflow": {
            "has_api_key": bool(embed_key.strip()),
            "api_key_masked": mask_secret(embed_key),
            "url": settings.siliconflow_embed_url,
            "model": settings.siliconflow_embed_model,
            "dimension": settings.embed_dimension,
            "timeout": settings.embed_timeout,
        },
        "llm": {
            "provider": settings.llm_provider,
            "ollama_base_url": settings.ollama_base_url,
            "ollama_model": settings.ollama_model,
            "ollama_keep_alive": settings.ollama_keep_alive,
            "ollama_timeout": settings.ollama_timeout,
            "ollama_num_ctx": settings.ollama_num_ctx,
            "ollama_think_normalize": settings.ollama_think_normalize,
            "ollama_think_rewrite": settings.ollama_think_rewrite,
            "ollama_format_json": settings.ollama_format_json,
            "ollama_thinking_budget": settings.ollama_thinking_budget,
            "ollama_seed": settings.ollama_seed,
            "ollama_max_tokens_normalize": settings.ollama_max_tokens_normalize,
            "ollama_max_tokens_select": settings.ollama_max_tokens_select,
            "ollama_max_tokens_rewrite": settings.ollama_max_tokens_rewrite,
            "ollama_max_tokens_fallback": settings.ollama_max_tokens_fallback,
            "llm_temperature": settings.llm_temperature,
            "openai_base_url": settings.openai_base_url,
            "openai_model": settings.openai_model,
            "openai_timeout": settings.openai_timeout,
            "openai_reasoning_effort": settings.openai_reasoning_effort,
            "has_api_key": bool(openai_key.strip()),
            "api_key_masked": mask_secret(openai_key),
        },
        # 扁平字段便于 PIME 模块与简单脚本读取
        "llm_provider": settings.llm_provider,
        "ollama_base_url": settings.ollama_base_url,
        "ollama_model": settings.ollama_model,
        "ollama_keep_alive": settings.ollama_keep_alive,
        "ollama_timeout": settings.ollama_timeout,
        "ollama_num_ctx": settings.ollama_num_ctx,
        "ollama_think_normalize": settings.ollama_think_normalize,
        "ollama_think_rewrite": settings.ollama_think_rewrite,
        "ollama_format_json": settings.ollama_format_json,
        "ollama_thinking_budget": settings.ollama_thinking_budget,
        "ollama_seed": settings.ollama_seed,
        "ollama_max_tokens_normalize": settings.ollama_max_tokens_normalize,
        "ollama_max_tokens_select": settings.ollama_max_tokens_select,
        "ollama_max_tokens_rewrite": settings.ollama_max_tokens_rewrite,
        "ollama_max_tokens_fallback": settings.ollama_max_tokens_fallback,
        "llm_temperature": settings.llm_temperature,
        "openai_base_url": settings.openai_base_url,
        "openai_model": settings.openai_model,
        "openai_timeout": settings.openai_timeout,
        "openai_reasoning_effort": settings.openai_reasoning_effort,
        "has_openai_api_key": bool(openai_key.strip()),
        "openai_api_key_masked": mask_secret(openai_key),
        "embed_provider": settings.embed_provider,
        "ollama_embed_url": settings.ollama_embed_url,
        "ollama_embed_model": settings.ollama_embed_model,
        "siliconflow_embed_url": settings.siliconflow_embed_url,
        "siliconflow_embed_model": settings.siliconflow_embed_model,
        "embed_dimension": settings.embed_dimension,
        "embed_timeout": settings.embed_timeout,
        "top_k": settings.top_k,
        "max_candidates": settings.max_candidates,
        "server_port": settings.server_port,
        "translate_enabled": settings.translate_enabled,
        "hotkey_toggle": settings.hotkey_toggle,
        "hotkey_game": settings.hotkey_game,
        "hotkey_settings": settings.hotkey_settings,
        "rewrite_timeout_ms": settings.rewrite_timeout_ms,
        "loading_style": settings.loading_style,
        "allow_selected_text_replace": settings.allow_selected_text_replace,
    }


def list_available_models(
    data: dict[str, Any], settings: Settings
) -> dict[str, Any]:
    """根据设置页当前未保存的地址/Key 拉取候选生成模型列表（用于下拉选择，不落盘）。"""
    if not isinstance(data, dict):
        raise ValueError("请求体必须是 JSON 对象")
    provider = str(data.get("llm_provider") or settings.llm_provider).strip().lower()
    if provider not in {"ollama", "openai"}:
        raise ValueError("llm_provider 只能是 ollama 或 openai")

    client: Any = None
    try:
        if provider == "ollama":
            url = str(data.get("ollama_base_url") or settings.ollama_base_url).strip()
            validate_ollama_url(url)
            client = OllamaClient(base_url=url, model="probe", timeout=12.0)
            names = client.list_models(timeout=10.0)
            names = sorted(set(names))
            return {
                "ok": True,
                "provider": provider,
                "models": names,
                "message": (
                    f"找到 {len(names)} 个已安装模型，可在模型名输入框下拉选择"
                    if names
                    else "Ollama 服务可达，但当前没有已拉取的模型，可先用 ollama pull 拉取"
                ),
            }
        url = str(data.get("openai_base_url") or settings.openai_base_url).strip()
        validate_service_url(url, "openai_base_url")
        key = str(data.get("openai_api_key") or "").strip() or settings.openai_api_key
        client = OpenAIClient(base_url=url, api_key=key, model="probe", timeout=20.0)
        names = sorted(set(client.list_models(timeout=15.0)))
        return {
            "ok": True,
            "provider": provider,
            "models": names,
            "message": (
                f"获取到 {len(names)} 个模型，可在模型名输入框下拉选择"
                if names
                else "接口未返回模型列表（部分网关不开放 /models），请手动填写模型名"
            ),
        }
    except ValueError:
        raise
    except Exception as exc:
        # 异常消息不含 Key（llm.py 与 embedding.py 的异常已保证不回显 Key）
        return {"ok": False, "provider": provider, "models": [], "message": str(exc) or type(exc).__name__}
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:  # pragma: no cover
                pass


def verify_connections(settings: Settings, target: str = "all") -> dict[str, Any]:
    """分别测试生成模型与 Embedding 连通性；不回显 Key，不泄露异常堆栈。

    target: "all" | "llm" | "embed"。只测单项时另一项 ok 字段为 None。
    """
    target = (target or "all").strip().lower()
    if target not in {"all", "llm", "embed"}:
        target = "all"

    # ---- LLM ----
    llm_ok: bool | None = None if target == "embed" else False
    llm_message = "未测试（本次仅测试 Embedding）" if target == "embed" else ""
    llm_client: Any = None
    if target != "embed":
      try:
        if settings.llm_provider == "openai":
            llm_client = OpenAIClient(
                base_url=settings.openai_base_url,
                api_key=settings.openai_api_key,
                model=settings.openai_model,
                timeout=min(settings.openai_timeout, 30.0),
            )
            names = llm_client.list_models(timeout=15.0)
            if not names or settings.openai_model in names:
                llm_ok = True
                llm_message = f"OpenAI 兼容接口连接成功（模型：{settings.openai_model}）"
            else:
                # 部分网关 /models 只列部分模型，进一步用极简对话确认目标模型可用
                llm_client.chat(
                    [{"role": "user", "content": "请只回复：好"}],
                    max_tokens=8,
                    format_json=False,
                )
                llm_ok = True
                llm_message = f"远程大模型对话测试成功（模型：{settings.openai_model}）"
        else:
            llm_client = OllamaClient(
                base_url=settings.ollama_base_url,
                model=settings.ollama_model,
                timeout=min(settings.ollama_timeout, 15.0),
                keep_alive=settings.ollama_keep_alive,
            )
            names = llm_client.list_models(timeout=5.0)
            target = settings.ollama_model
            target_latest = target if ":" in target else f"{target}:latest"
            if any(n in {target, target_latest} for n in names):
                llm_ok = True
                llm_message = f"Ollama 连接正常，模型 {target} 已就绪"
            else:
                llm_message = (
                    f"Ollama 服务可达，但未拉取模型 {target}，"
                    f"请执行：ollama pull {target}"
                )
      except Exception as exc:
        llm_message = str(exc) or type(exc).__name__
      finally:
        if llm_client is not None:
            try:
                llm_client.close()
            except Exception:  # pragma: no cover
                pass

    # ---- Embedding ----
    embed_ok: bool | None = None if target == "llm" else False
    embed_message = "未测试（本次仅测试生成模型）" if target == "llm" else ""
    embed_client: EmbeddingClient | None = None
    if target != "llm":
      try:
        embed_client = EmbeddingClient(
            provider=settings.embed_provider,
            api_key=settings.siliconflow_api_key,
            url=settings.effective_embed_url,
            model=settings.effective_embed_model,
            dimension=settings.embed_dimension,
            timeout=min(settings.embed_timeout, 20.0),
            max_retries=0,
            keep_alive=settings.ollama_keep_alive if settings.embed_provider == "ollama" else "",
        )
        vec = embed_client.embed_one("连接测试")
        if len(vec) == settings.embed_dimension:
            embed_ok = True
            embed_message = f"Embedding 连接正常（{settings.effective_embed_model}，{len(vec)} 维）"
        else:
            embed_message = f"Embedding 维度不符：期望 {settings.embed_dimension}，实际 {len(vec)}"
      except Exception as exc:
        embed_message = str(exc) or type(exc).__name__
      finally:
        if embed_client is not None:
            try:
                embed_client.close()
            except Exception:  # pragma: no cover
                pass

    return {
        "llm_ok": llm_ok,
        "llm_message": llm_message,
        "embed_ok": embed_ok,
        "embed_message": embed_message,
    }
