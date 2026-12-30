"""Embedding 客户端：默认本地 Ollama（POST /api/embed），兼容 SiliconFlow（POST /v1/embeddings）。

要点：
- 批量请求（batch <= 32），网络错误 / 429 / 5xx 自动重试（最多 2 次，指数退避）
- 校验返回条数与向量维度
- 超长文本按头部截断（成语 + 释义核心在 document 前部，不会被截掉）
- API Key 只放在请求头（仅 SiliconFlow 需要），不写日志、不出现在异常信息里
"""
from __future__ import annotations

import time
from typing import Any, Callable, Sequence

import httpx
from loguru import logger


class EmbeddingError(RuntimeError):
    """Embedding 调用失败（配置缺失、网络错误、响应异常等）。"""


class EmbeddingClient:
    def __init__(
        self,
        api_key: str = "",
        url: str = "",
        model: str = "BAAI/bge-large-zh-v1.5",
        dimension: int = 1024,
        batch_size: int = 32,
        timeout: float = 10.0,
        max_retries: int = 2,
        backoff_base: float = 0.5,
        max_input_chars: int = 480,
        provider: str = "siliconflow",
        keep_alive: str = "",
        client: httpx.Client | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.provider = (provider or "siliconflow").strip().lower()
        if self.provider not in {"ollama", "siliconflow"}:
            raise EmbeddingError(f"未知 Embedding provider：{provider}")
        if self.provider == "siliconflow" and (not api_key or not api_key.strip()):
            raise EmbeddingError(
                "SILICONFLOW_API_KEY 未配置，请在 wzz_rag/.env 中设置后重试（或将 EMBED_PROVIDER 设为 ollama）"
            )
        if self.provider == "ollama":
            url = self._normalize_ollama_url(url)
            if not model or not model.strip():
                raise EmbeddingError("OLLAMA_EMBED_MODEL 未配置")
        elif not url:
            raise EmbeddingError("SILICONFLOW_EMBED_URL 未配置")
        if dimension <= 0:
            raise EmbeddingError("EMBED_DIMENSION 必须为正整数")
        if not 1 <= batch_size <= 32:
            raise EmbeddingError("EMBED_BATCH_SIZE 必须在 1~32 之间（bge-large-zh-v1.5 限制）")

        self._api_key = (api_key or "").strip()
        self.url = url
        self.keep_alive = keep_alive
        self.model = model
        self.dimension = dimension
        self.batch_size = batch_size
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self.backoff_base = max(0.0, backoff_base)
        self.max_input_chars = max_input_chars
        self._sleep = sleep_fn
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout)
        self._closed = False

    # ------------------------------------------------------------------ 公开接口
    def embed_one(self, text: str) -> list[float]:
        """在线查询用：单条编码。失败直接抛 EmbeddingError，不静默降级。"""
        return self.embed_batch([text])[0]

    def embed_batch(self, texts: Sequence[str]) -> list[list[float]]:
        """批量编码，内部按 batch_size 分批，保持与输入同序。"""
        if texts is None:
            raise EmbeddingError("embed_batch 需要文本列表")
        if len(texts) == 0:
            return []

        prepared: list[str] = []
        for idx, text in enumerate(texts):
            if not isinstance(text, str):
                raise EmbeddingError(f"第 {idx} 条文本不是字符串")
            clean = self.prepare_text(text)
            if not clean:
                raise EmbeddingError(f"第 {idx} 条文本为空，无法编码")
            prepared.append(clean)

        vectors: list[list[float]] = []
        total_batches = (len(prepared) + self.batch_size - 1) // self.batch_size
        for batch_idx, start in enumerate(range(0, len(prepared), self.batch_size), start=1):
            chunk = prepared[start : start + self.batch_size]
            logger.debug(
                "embedding batch {}/{} size={} chars~{}",
                batch_idx,
                total_batches,
                len(chunk),
                sum(len(t) for t in chunk),
            )
            vectors.extend(self._request_batch(chunk))
        if len(vectors) != len(prepared):
            raise EmbeddingError(
                f"向量数量不匹配：期望 {len(prepared)}，实际 {len(vectors)}"
            )
        return vectors

    def prepare_text(self, text: str) -> str:
        """规范化空白并按字符上限截断（保留头部，即 word/explanation 核心）。"""
        clean = " ".join(str(text).split())
        if len(clean) > self.max_input_chars:
            clean = clean[: self.max_input_chars]
        return clean

    def close(self) -> None:
        if self._owns_client and not self._closed:
            self._client.close()
            self._closed = True

    def __enter__(self) -> "EmbeddingClient":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ------------------------------------------------------------------ 内部实现
    @staticmethod
    def _normalize_ollama_url(url: str) -> str:
        s = (url or "http://localhost:11434").strip().rstrip("/")
        if not s.endswith("/api/embed"):
            s = f"{s}/api/embed"
        return s

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.provider == "siliconflow":
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _request_batch(self, texts: list[str]) -> list[list[float]]:
        if self.provider == "ollama":
            payload: dict[str, Any] = {"model": self.model, "input": texts}
            if self.keep_alive:
                payload["keep_alive"] = self.keep_alive
        else:
            payload = {
                "model": self.model,
                "input": texts,
                "encoding_format": "float",
            }
        label = self._label()
        last_error: EmbeddingError | None = None

        for attempt in range(self.max_retries + 1):
            try:
                resp = self._client.post(
                    self.url,
                    json=payload,
                    headers=self._headers(),
                    timeout=self.timeout,
                )
            except httpx.TimeoutException:
                last_error = EmbeddingError(
                    f"{label} 请求超时（>{self.timeout}s）"
                )
            except httpx.HTTPError as exc:
                # 只记录异常类型，避免请求头等细节进入日志
                last_error = EmbeddingError(
                    f"{label} 网络错误：{type(exc).__name__}"
                )
            else:
                status = resp.status_code
                if status == 200:
                    return self._parse_response(resp, len(texts))
                snippet = self._safe_body(resp)
                if status == 429 or status >= 500:
                    last_error = EmbeddingError(
                        f"{label} 服务异常（HTTP {status}）：{snippet}"
                    )
                else:
                    # 4xx（除 429）属于配置/请求错误，重试无意义
                    raise EmbeddingError(
                        f"{label} 请求被拒绝（HTTP {status}）：{snippet}"
                    )

            if attempt < self.max_retries:
                delay = self.backoff_base * (2**attempt)
                logger.warning(
                    "Embedding 第 {} 次尝试失败（{}），{:.2f}s 后重试",
                    attempt + 1,
                    last_error,
                    delay,
                )
                if delay > 0:
                    self._sleep(delay)

        assert last_error is not None
        raise EmbeddingError(f"Embedding 重试 {self.max_retries} 次后仍失败：{last_error}")

    def _label(self) -> str:
        return "Ollama Embedding" if self.provider == "ollama" else "SiliconFlow Embedding"

    def _parse_response(self, resp: httpx.Response, expected_count: int) -> list[list[float]]:
        label = self._label()
        try:
            body = resp.json()
        except ValueError as exc:
            raise EmbeddingError(f"{label} 返回了非 JSON 响应") from exc

        if self.provider == "ollama":
            raw_list = body.get("embeddings") if isinstance(body, dict) else None
            if not isinstance(raw_list, list):
                raise EmbeddingError(f"{label} 响应缺少 embeddings 字段（请确认 Ollama 已启动且模型已拉取）")
            if len(raw_list) != expected_count:
                raise EmbeddingError(f"{label} 返回条数不符：期望 {expected_count}，实际 {len(raw_list)}")
            vectors: list[list[float]] = []
            for emb in raw_list:
                if not isinstance(emb, list) or len(emb) != self.dimension:
                    got = len(emb) if isinstance(emb, list) else "N/A"
                    raise EmbeddingError(f"Embedding 维度不符：期望 {self.dimension}，实际 {got}")
                vectors.append([float(x) for x in emb])
            return vectors

        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, list):
            raise EmbeddingError("SiliconFlow Embedding 响应缺少 data 字段")
        if len(data) != expected_count:
            raise EmbeddingError(
                f"SiliconFlow Embedding 返回条数不符：期望 {expected_count}，实际 {len(data)}"
            )

        # 按 index 排序（OpenAI 兼容接口不保证顺序）
        try:
            data_sorted = sorted(data, key=lambda item: int(item.get("index", 0)))
            vectors: list[list[float]] = []
            for item in data_sorted:
                emb = item.get("embedding")
                if not isinstance(emb, list) or len(emb) != self.dimension:
                    got = len(emb) if isinstance(emb, list) else "N/A"
                    raise EmbeddingError(
                        f"Embedding 维度不符：期望 {self.dimension}，实际 {got}"
                    )
                vectors.append([float(x) for x in emb])
        except EmbeddingError:
            raise
        except (TypeError, ValueError, AttributeError) as exc:
            raise EmbeddingError("SiliconFlow Embedding 响应格式异常") from exc
        return vectors

    @staticmethod
    def _safe_body(resp: httpx.Response) -> str:
        """提取响应片段用于报错；只取前 200 字符，避免刷屏。"""
        try:
            text = resp.text or ""
        except Exception:  # pragma: no cover - 极端情况
            text = ""
        text = " ".join(text.split())
        return text[:200] if text else "(空响应)"
