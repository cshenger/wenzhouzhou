"""Ollama 客户端封装（/api/chat），默认模型 openbmb/minicpm5-2b。"""
from __future__ import annotations

from typing import Any, Sequence

import httpx
from loguru import logger


class LLMError(RuntimeError):
    """Ollama 调用失败（连接不上、超时、HTTP 错误、响应格式异常）。"""


class OllamaClient:
    def __init__(
        self,
        base_url: str = "http://localhost:11434",
        model: str = "openbmb/minicpm5-2b",
        timeout: float = 60.0,
        num_ctx: int = 4096,
        think_rewrite: bool = False,
        think_normalize: bool = False,
        format_json: bool = True,
        seed: int | None = 42,
        keep_alive: str | int = "30m",
        thinking_budget: int = 1024,
        client: httpx.Client | None = None,
    ) -> None:
        if not base_url:
            raise LLMError("OLLAMA_BASE_URL 未配置")
        if not model:
            raise LLMError("OLLAMA_MODEL 未配置")
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.num_ctx = num_ctx
        self.think_rewrite = think_rewrite
        self.think_normalize = think_normalize
        self.format_json = format_json
        self.seed = seed
        self.keep_alive = keep_alive
        self.thinking_budget = max(0, int(thinking_budget))
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "OllamaClient":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ------------------------------------------------------------------ 核心调用
    def chat(
        self,
        messages: Sequence[dict[str, str]],
        *,
        think: bool = False,
        max_tokens: int = 384,
        temperature: float = 0.0,
        num_ctx: int | None = None,
        format_json: bool | None = None,
    ) -> str:
        """调用 /api/chat 并返回助手文本内容。

        兼容处理：
        - 旧版 Ollama 不认识 think/format 字段时会返回 400，此时去掉这些字段重试一次；
        - 部分思考模型把内容放在 message.thinking，content 为空时回退取 thinking。
        """
        use_format = self.format_json if format_json is None else format_json
        # 思考模型会先消耗 reasoning token 再输出正文；不额外加预算时 64/160 的额度会被思考耗尽
        num_predict = max_tokens + (self.thinking_budget if think else 0)
        options: dict[str, Any] = {
            "temperature": temperature,
            "num_ctx": num_ctx or self.num_ctx,
            "num_predict": num_predict,
        }
        if self.seed is not None:
            # 固定随机种子，减少同一请求多次调用结果漂移（2B 模型偶发选词/归一化不稳定）
            options["seed"] = self.seed
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": list(messages),
            "stream": False,
            "think": bool(think),
            "options": options,
        }
        if self.keep_alive not in (None, ""):
            # Ollama 默认 5 分钟无请求就卸载模型，再次调用需重新加载（实测 ~1.7s）；
            # 间隔使用时延长驻留可避免这次冷启动。传 -1 表示常驻。
            payload["keep_alive"] = self.keep_alive
        if use_format:
            payload["format"] = "json"

        data = self._post_chat(payload, allow_legacy_retry=True)
        message = data.get("message")
        if not isinstance(message, dict):
            raise LLMError("Ollama 响应缺少 message 字段")

        content = str(message.get("content") or "").strip()
        if not content and not think:
            # 非显式思考调用时兼容个别模型把结果放进 thinking 的行为；
            # 显式 think=True 时 content 为空说明思考耗尽预算，thinking 是推理草稿而非答案，不能当正文返回
            thinking = str(message.get("thinking") or "").strip()
            if thinking:
                logger.warning("Ollama 返回 content 为空，回退使用 thinking 字段")
                content = thinking
        if not content:
            if think:
                raise LLMError(
                    f"模型 {self.model} 思考后未输出正文（思考预算可能被耗尽），"
                    "可调大思考额外 token 预算或关闭思考模式"
                )
            raise LLMError("Ollama 返回了空内容")
        return content

    def _post_chat(self, payload: dict[str, Any], allow_legacy_retry: bool) -> dict[str, Any]:
        url = f"{self.base_url}/api/chat"
        try:
            resp = self._client.post(url, json=payload, timeout=self.timeout)
        except httpx.TimeoutException as exc:
            raise LLMError(
                f"Ollama 生成超时（>{self.timeout}s），模型 {self.model}"
            ) from exc
        except httpx.HTTPError as exc:
            raise LLMError(
                f"无法连接 Ollama（{self.base_url}）：{type(exc).__name__}。"
                "请确认已执行 `ollama serve` 并拉取模型。"
            ) from exc

        if resp.status_code == 400 and allow_legacy_retry:
            # 旧版本可能不支持 think / format，降级重试一次
            legacy = {
                k: v
                for k, v in payload.items()
                if k not in {"think", "format"}
            }
            logger.warning("Ollama 返回 400，去掉 think/format 字段后重试：{}", self._snippet(resp))
            return self._post_chat(legacy, allow_legacy_retry=False)

        if resp.status_code != 200:
            raise LLMError(
                f"Ollama 调用失败（HTTP {resp.status_code}）：{self._snippet(resp)}"
            )
        try:
            data = resp.json()
        except ValueError as exc:
            raise LLMError("Ollama 返回了非 JSON 响应") from exc
        if not isinstance(data, dict):
            raise LLMError("Ollama 响应格式异常")
        if data.get("error"):
            raise LLMError(f"Ollama 返回错误：{data['error']}")
        return data

    # ------------------------------------------------------------------ 可用性探测
    def list_models(self, timeout: float | None = None) -> list[str]:
        url = f"{self.base_url}/api/tags"
        try:
            resp = self._client.get(url, timeout=timeout or min(self.timeout, 3.0))
            resp.raise_for_status()
            body = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise LLMError(f"无法获取 Ollama 模型列表：{type(exc).__name__}") from exc
        models = body.get("models") if isinstance(body, dict) else None
        names: list[str] = []
        if isinstance(models, list):
            for item in models:
                if isinstance(item, dict):
                    name = item.get("name") or item.get("model")
                    if name:
                        names.append(str(name))
        return names

    def is_available(self, timeout: float | None = None) -> bool:
        try:
            self.list_models(timeout=timeout)
            return True
        except LLMError:
            return False

    def has_model(self, timeout: float | None = None) -> bool:
        """检查目标模型是否已拉取（兼容 name 带或不带 :latest 后缀）。"""
        try:
            names = self.list_models(timeout=timeout)
        except LLMError:
            return False
        target = self.model
        target_latest = target if ":" in target else f"{target}:latest"
        return any(n in {target, target_latest} for n in names)

    @staticmethod
    def _snippet(resp: httpx.Response) -> str:
        try:
            text = resp.text or ""
        except Exception:  # pragma: no cover
            text = ""
        return " ".join(text.split())[:200] or "(空响应)"


class OpenAIClient:
    """OpenAI 兼容 Chat Completions 客户端（与 OllamaClient.chat 接口对齐）。

    API Key 只放入 Authorization 请求头，不写入日志或异常消息。
    """

    def __init__(
        self,
        base_url: str = "",
        api_key: str = "",
        model: str = "",
        timeout: float = 60.0,
        format_json: bool = True,
        reasoning_effort: str = "",
        client: httpx.Client | None = None,
    ) -> None:
        if not base_url or not base_url.strip():
            raise LLMError("OpenAI 兼容 API Base URL 未配置")
        if not model or not model.strip():
            raise LLMError("OpenAI 兼容 API 模型名未配置")
        self.base_url = base_url.strip().rstrip("/")
        self.api_key = (api_key or "").strip()
        self.model = model.strip()
        self.timeout = timeout
        self.format_json = format_json
        self.reasoning_effort = (reasoning_effort or "").strip().lower()
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "OpenAIClient":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def _url(self, kind: str) -> str:
        # 支持用户填写 https://api.xxx.com/v1、完整 endpoint 或裸域名三种形式
        if kind == "chat":
            if self.base_url.endswith("/chat/completions"):
                return self.base_url
            if self.base_url.endswith("/v1"):
                return f"{self.base_url}/chat/completions"
            return f"{self.base_url}/v1/chat/completions"
        if self.base_url.endswith("/chat/completions"):
            return self.base_url[: -len("/chat/completions")] + "/models"
        if self.base_url.endswith("/v1"):
            return f"{self.base_url}/models"
        return f"{self.base_url}/v1/models"

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def chat(
        self,
        messages: Sequence[dict[str, str]],
        *,
        think: bool = False,
        max_tokens: int = 384,
        temperature: float = 0.0,
        num_ctx: int | None = None,
        format_json: bool | None = None,
    ) -> str:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": list(messages),
            "stream": False,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        use_format = self.format_json if format_json is None else format_json
        if use_format:
            payload["response_format"] = {"type": "json_object"}
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        return self._chat_with_retry(payload, allow_param_retry=True)

    def _chat_with_retry(self, payload: dict[str, Any], allow_param_retry: bool) -> str:
        url = self._url("chat")
        try:
            resp = self._client.post(
                url, json=payload, headers=self._headers(), timeout=self.timeout
            )
        except httpx.TimeoutException as exc:
            raise LLMError(f"远程大模型请求超时（>{self.timeout}s）") from exc
        except httpx.HTTPError as exc:
            raise LLMError(
                f"无法连接远程大模型服务：{type(exc).__name__}（请检查 API Base URL 与网络）"
            ) from exc

        # 部分 OpenAI 兼容网关不支持 response_format / reasoning_effort，遇 400 去掉重试一次
        if resp.status_code == 400 and allow_param_retry and (
            "response_format" in payload or "reasoning_effort" in payload
        ):
            retry_payload = {
                k: v for k, v in payload.items()
                if k not in {"response_format", "reasoning_effort"}
            }
            return self._chat_with_retry(retry_payload, allow_param_retry=False)

        if resp.status_code != 200:
            raise LLMError(
                f"远程大模型调用失败（HTTP {resp.status_code}）：{OllamaClient._snippet(resp)}"
            )
        try:
            data = resp.json()
        except ValueError as exc:
            raise LLMError("远程大模型返回了非 JSON 响应") from exc
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            raise LLMError("远程大模型响应缺少 choices 字段")
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        if not isinstance(message, dict):
            raise LLMError("远程大模型响应缺少 message 字段")
        content = str(message.get("content") or "").strip()
        if not content:
            raise LLMError("远程大模型返回了空内容")
        return content

    def list_models(self, timeout: float | None = None) -> list[str]:
        try:
            resp = self._client.get(
                self._url("models"), headers=self._headers(), timeout=timeout or min(self.timeout, 8.0)
            )
            resp.raise_for_status()
            body = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise LLMError(f"无法获取远程模型列表：{type(exc).__name__}") from exc
        data = body.get("data") if isinstance(body, dict) else None
        names: list[str] = []
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and item.get("id"):
                    names.append(str(item["id"]))
        return names

    def is_available(self, timeout: float | None = None) -> bool:
        if not self.model:
            return True
        try:
            names = self.list_models(timeout=timeout)
            if any(n == self.model or n.startswith(self.model) for n in names):
                return True
            # 部分网关的 /models 只列新模型名、不列兼容别名（如 deepseek-chat），
            # 不能据此判定不可用，再用极简对话确认一次
        except LLMError:
            pass
        try:
            self.chat(
                [{"role": "user", "content": "你好，请回复：好"}],
                max_tokens=8,
                format_json=False,
            )
            return True
        except LLMError:
            return False

    def has_model(self, timeout: float | None = None) -> bool:
        return self.is_available(timeout=timeout)
