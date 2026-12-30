"""核心编排：归一化 → 双路召回 → 选词(编号) → 用指定成语改写 → 校验 → 重试/回退。

针对 2B 小模型把「选词」与「造句」拆成两步，每次只做一件简单的事：
- 选词阶段只输出 {"pick": n}（0 表示候选都不合适），输出短、更稳定；
- 改写阶段给定成语，要求原样写进句子并保留原意与语气；
- 转述他人言行的叙事/报道句（某人说/称……然后/结果/被……）跳过 LLM 归一化与选词，
  走「忠实转述」专用改写，避免 2B 把「某人说」误读成「散布谣言」并丢掉专有名词。
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any

from loguru import logger

from app.config import Settings
from app.documents import is_variant_explanation
from app.embedding import EmbeddingClient
from app.llm import LLMError, OllamaClient, OpenAIClient
from app.prompts import (
    build_factual_messages,
    build_fallback_messages,
    build_normalize_messages,
    build_rewrite_idiom_messages,
    build_select_messages,
)
from app.schemas import Candidate, RewriteResponse
from app.validator import (
    LLMJSONError,
    ValidationOutcome,
    WordValidator,
    describe_errors,
    has_chinese,
    is_question_like,
    is_reported_narrative,
    is_request_like,
    log_validation_failure,
    looks_like_refusal,
    parse_llm_json,
    parse_pick,
    validate_fallback_output,
    validate_idiom_rewrite,
)
from app.vector_store import RetrievedItem, VectorStore, VectorStoreError

NORMALIZED_MAX_CHARS = 40
# 异形词/生僻变体（释义以「同XXX”。」结尾）在排序时降权，避免 见所不见/人贫智短 这类词挤掉常用成语
VARIANT_SCORE_PENALTY = 0.03
# 候选分数明显低于 top1 的尾部直接丢弃（如归一化句 0.63+ 而原句尾部只有 0.44 的噪声），
# 避免 2B 模型在长候选列表里被「傻头傻脑」这类低分项吸引；至少保留前 2 条。
CANDIDATE_SCORE_GAP = 0.10
# 疑问/请求句、转述他人言行的叙事句（某人说/称……然后/结果/被……）如果召回置信度低，
# 说明没有合适成语：不再交给 2B 选词（它容易被「问」字面骗去选 寻消问息/指日可待，
# 也容易把「某人说某产品虚假宣传」误读成造谣而选 流言惑众/江湖骗子），直接走无成语文雅改写。
# 阈值 0.65：普通询问句/叙事句 top1 多在 0.50~0.60（都是字面噪声），而带强烈评价色彩的反问/质问句
# （如「你怎么这么不要脸？」→ 厚颜无耻 0.70）或评价明确的叙事句仍能过线。
NON_EVALUATIVE_IDIOM_MIN_SCORE = 0.65


class PipelineNotReady(RuntimeError):
    """索引/词表等前置资源未准备好。"""


@dataclass
class _Candidate:
    word: str
    score: float
    source: str = "idiom"
    pinyin: str = ""
    explanation: str = ""
    derivation: str = ""
    example: str = ""
    variant: bool = False

    @property
    def rank_score(self) -> float:
        """排序用分数：异形词/生僻变体扣分，原始 score 仍如实返回给调用方。"""
        return self.score - (VARIANT_SCORE_PENALTY if self.variant else 0.0)

    def to_prompt_dict(self) -> dict[str, Any]:
        # 选词阶段只给 成语+释义：候选带例句会让 prompt 多 ~140 字（约 0.7s CPU prefill），
        # 且例句对「从候选里挑编号」帮助很小。
        return {
            "word": self.word,
            "explanation": self.explanation,
            "example": "",
        }

    def to_schema(self) -> Candidate:
        return Candidate(
            word=self.word,
            score=round(self.score, 6),
            source=self.source,
            pinyin=self.pinyin,
            explanation=self.explanation,
        )


def _strip_wrapping(text: str) -> str:
    return text.strip().strip("「」『』“”\"'`《》【】[]()（） \t\r\n")


def _is_near_variant(a: str, b: str) -> bool:
    """等长且同一位置只差一个字（如 言而无信/言而不信、心旷神怡/心旷神飞）。"""
    if len(a) != len(b) or len(a) < 3:
        return False
    same = sum(1 for x, y in zip(a, b) if x == y)
    return same >= len(a) - 1


def _dedupe_near_variants(candidates: list[_Candidate]) -> list[_Candidate]:
    """合并近形异体词，同一词族只保留一条更有代表性的。

    实测候选里经常同时出现同一成语的多种异形写法（言而无信/言而不信、
    心旷神怡/心旷神飞/心悦神怡、筋疲力尽/筋疲力竭/筋疲力倦），既占候选位，
    又会诱导 2B 选到生僻变体（如 心旷神飞、言而不信），随后改写阶段用不出来。
    保留优先级：带例句的（词典里常用词条多带例句，异形变体常为「无」）> 排序分高的。
    """
    kept: list[_Candidate] = []
    for cand in candidates:
        for idx, existing in enumerate(kept):
            if _is_near_variant(cand.word, existing.word):
                cand_key = (bool(cand.example), cand.rank_score)
                existing_key = (bool(existing.example), existing.rank_score)
                if cand_key > existing_key:
                    kept[idx] = cand
                break
        else:
            kept.append(cand)
    kept.sort(key=lambda c: c.rank_score, reverse=True)
    return kept


def _first_line(text: str) -> str:
    for line in str(text).splitlines():
        clean = line.strip()
        if clean:
            return clean
    return ""


def clean_normalized_output(raw: str, fallback: str) -> str:
    """清洗归一化短句：去掉代码块/引号/常见前缀，只取第一行并限制长度。"""
    text = str(raw).strip().strip("\ufeff")
    text = re.sub(r"^```(?:json|text)?\s*", "", text)
    text = re.sub(r"\s*```\s*$", "", text)
    text = _first_line(text)
    text = text.strip("`").strip()
    text = re.sub(
        r"^(归一化(结果|短句)?|交际意图|意图|概括|短句|输出|结果|原句)\s*[:：]\s*",
        "",
        text,
    )
    text = _strip_wrapping(text).strip("。.!！?？;；")
    text = _strip_wrapping(text)
    if not text:
        return fallback
    if len(text) > NORMALIZED_MAX_CHARS:
        text = text[:NORMALIZED_MAX_CHARS]
    return text


def _select_corrective_message(errors: list[str], max_pick: int) -> str:
    detail = describe_errors(errors) if errors else "输出不合格"
    return (
        f"上次输出不合格：{detail}。\n"
        f'请只输出 JSON：{{"pick": 编号}}，编号是 0 到 {max_pick} 之间的整数，0 表示候选都不合适。'
    )


def _rewrite_corrective_message(errors: list[str], idiom: str) -> str:
    detail = describe_errors(errors) if errors else "输出不合格"
    return (
        f"上次输出不合格：{detail}。\n"
        '请只输出 JSON：{"rewritten":"...","reason":"..."}，'
        f"改写句里必须原样包含成语“{idiom}”，并保留原句的语气和意思。"
    )


class RewritePipeline:
    def __init__(
        self,
        settings: Settings,
        embedding: EmbeddingClient,
        vector_store: VectorStore,
        llm: Any,
        validator: WordValidator,
    ) -> None:
        self.settings = settings
        self.embedding = embedding
        self.vector_store = vector_store
        self.llm = llm
        self.validator = validator

    # ------------------------------------------------------------------ 构造/释放
    @classmethod
    def from_settings(cls, settings: Settings) -> "RewritePipeline":
        if not settings.word_set_abs.is_file():
            raise PipelineNotReady(
                f"词表文件不存在：{settings.word_set_abs}，请先运行 scripts/build_index.py"
            )
        validator = WordValidator.from_file(settings.word_set_abs)
        embedding = EmbeddingClient(
            provider=settings.embed_provider,
            api_key=settings.siliconflow_api_key,
            url=settings.effective_embed_url,
            model=settings.effective_embed_model,
            dimension=settings.embed_dimension,
            batch_size=settings.embed_batch_size,
            timeout=settings.embed_timeout,
            max_retries=settings.embed_max_retries,
            backoff_base=settings.embed_backoff_base,
            max_input_chars=settings.embed_max_input_chars,
            keep_alive=settings.ollama_keep_alive if settings.embed_provider == "ollama" else "",
        )
        vector_store = VectorStore(
            persist_dir=settings.chroma_dir_abs,
            collection_name=settings.chroma_collection,
        )
        if settings.llm_provider == "openai":
            llm: Any = OpenAIClient(
                base_url=settings.openai_base_url,
                api_key=settings.openai_api_key,
                model=settings.openai_model,
                timeout=settings.openai_timeout,
                format_json=settings.ollama_format_json,
                reasoning_effort=settings.openai_reasoning_effort,
            )
        else:
            llm = OllamaClient(
                base_url=settings.ollama_base_url,
                model=settings.ollama_model,
                timeout=settings.ollama_timeout,
                num_ctx=settings.ollama_num_ctx,
                think_rewrite=settings.ollama_think_rewrite,
                think_normalize=settings.ollama_think_normalize,
                format_json=settings.ollama_format_json,
                seed=None if settings.ollama_seed < 0 else settings.ollama_seed,
                keep_alive=settings.ollama_keep_alive,
                thinking_budget=settings.ollama_thinking_budget,
            )
        logger.info(
            "Pipeline 初始化完成：collection={} indexed={} word_set={}",
            settings.chroma_collection,
            vector_store.count(),
            validator.size,
        )
        return cls(settings, embedding, vector_store, llm, validator)

    def close(self) -> None:
        for obj in (self.embedding, self.llm):
            close = getattr(obj, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # pragma: no cover
                    pass

    # ------------------------------------------------------------------ 健康检查
    def health(self) -> dict[str, Any]:
        detail = ""
        indexed = 0
        try:
            indexed = self.vector_store.count()
            if indexed == 0:
                detail = "向量库为空，请先运行 scripts/build_index.py"
        except Exception as exc:  # pragma: no cover
            detail = f"向量库不可用：{exc}"
        ollama_ok = bool(getattr(self.llm, "is_available", lambda: False)())
        model_ok = ollama_ok
        if ollama_ok and hasattr(self.llm, "has_model"):
            model_ok = bool(self.llm.has_model())
        active_model = (
            self.settings.openai_model
            if self.settings.llm_provider == "openai"
            else self.settings.ollama_model
        )
        if not ollama_ok:
            addr = (
                self.settings.openai_base_url
                if self.settings.llm_provider == "openai"
                else self.settings.ollama_base_url
            )
            detail = detail or f"无法连接大模型服务（{addr}）"
        elif not model_ok:
            detail = detail or (
                f"大模型服务中未找到模型 {active_model}，"
                f"请检查模型名或执行 ollama pull {active_model}"
            )
        status = "ok" if indexed > 0 and ollama_ok and model_ok and not detail else "degraded"
        return {
            "status": status,
            "model": active_model,
            "embedding_model": self.settings.effective_embed_model,
            "chroma_collection": self.settings.chroma_collection,
            "indexed_count": indexed,
            "word_set_size": self.validator.size,
            "word_data_enabled": self.settings.use_word_data,
            "ollama_available": ollama_ok,
            "detail": detail,
        }

    # ------------------------------------------------------------------ 主流程
    def rewrite(self, text: str, top_k: int | None = None) -> RewriteResponse:
        started = time.perf_counter()
        user_input = (text or "").strip()
        if not user_input:
            raise ValueError("输入文本不能为空")

        # [0] 不可改写内容（纯英文/数字/符号等不含汉字）：不调用任何模型，原文直接返回
        if not has_chinese(user_input):
            elapsed = (time.perf_counter() - started) * 1000
            logger.info("rewrite skip: 非中文内容，原文返回 input={!r}", user_input)
            return self._passthrough_response(user_input, "非中文内容，原文返回。", elapsed)

        # [1] 归一化 query（失败不阻塞，退回原句）
        # 转述他人言行的叙事/报道句不做 LLM 归一化：2B 会把「某人说某产品虚假宣传」
        # 篡改成「散布虚假信息」并丢掉品牌名等专有名词，直接以原句作为检索与展示文本。
        non_evaluative = is_question_like(user_input) or is_request_like(user_input)
        reported_narrative = is_reported_narrative(user_input)
        # 叙事句若同时是疑问/请求句，仍用通用回退 prompt（需保留疑问/请求语气）
        use_factual_rewrite = reported_narrative and not non_evaluative
        if reported_narrative:
            normalized, normalize_ok = user_input, False
            logger.info("转述事实的叙事句，跳过 LLM 归一化，直接使用原句作为查询")
        else:
            normalized, normalize_ok = self._normalize_query(user_input)
            if normalize_ok and looks_like_refusal(normalized):
                # 2B 看不懂输入（拒答话术，如「抱歉，我无法确定您提到的"cls"具体指什么」）：
                # 继续选词会被拒答文本带偏（cls → 含糊不明），直接原文返回。
                elapsed = (time.perf_counter() - started) * 1000
                logger.info(
                    "rewrite skip: 归一化判定无法理解，原文返回 input={!r} normalized={!r}",
                    user_input,
                    normalized,
                )
                return self._passthrough_response(user_input, "无法理解原句，原文返回。", elapsed)
        t_norm = time.perf_counter()
        logger.info(
            "rewrite start input_len={} normalized={!r} normalize_ok={} reported_narrative={}",
            len(user_input),
            normalized,
            normalize_ok,
            reported_narrative,
        )

        # [2] 双路召回（embedding 失败直接抛 EmbeddingError，不静默降级）
        candidates = self._dual_recall(user_input, normalized, top_k or self.settings.top_k)
        t_recall = time.perf_counter()

        def stage_ms(*, t_select: float | None = None, t_rewrite: float | None = None) -> str:
            """各阶段耗时，便于定位 20s+ 的慢点在哪一步。"""
            end = t_rewrite or t_select or time.perf_counter()
            select_end = t_select or end
            return (
                f"norm={(t_norm - started) * 1000:.0f} "
                f"recall={(t_recall - t_norm) * 1000:.0f} "
                f"select={(select_end - t_recall) * 1000:.0f} "
                f"rewrite={(end - select_end) * 1000:.0f}"
            )

        # [3][4][5] 选词(编号) → 用指定成语改写 → 校验 → 重试 / 回退
        if candidates:
            if (
                non_evaluative or reported_narrative
            ) and candidates[0].score < NON_EVALUATIVE_IDIOM_MIN_SCORE:
                # 疑问/请求句、转述事实的叙事句且没有高置信度候选：等同于模型选 0，
                # 直接走无成语文雅改写。叙事句如「某人说某药酒虚假宣传，然后被警方逮捕」，
                # 2B 选词时容易被「江湖骗子/流言惑众」吸引，替说话人给当事人扣造谣的帽子。
                tag = "疑问/请求句" if non_evaluative else "转述事实的叙事句"
                logger.info(
                    "{}且召回置信度低（top1={:.3f} < {:.2f}），跳过选词直接文雅改写",
                    tag,
                    candidates[0].score,
                    NON_EVALUATIVE_IDIOM_MIN_SCORE,
                )
                pick = 0
            else:
                pick = self._select_with_retry(user_input, candidates, normalized)
            t_select = time.perf_counter()
            if pick is not None and pick > 0:
                chosen = candidates[pick - 1]
                rewritten_reason = self._rewrite_with_idiom_with_retry(user_input, chosen)
                t_rewrite = time.perf_counter()
                if rewritten_reason is not None:
                    rewritten, reason = rewritten_reason
                    elapsed = (t_rewrite - started) * 1000
                    logger.info(
                        "rewrite done used_idiom=True idiom={} fallback=False elapsed_ms={:.1f} stage_ms[{}]",
                        chosen.word,
                        elapsed,
                        stage_ms(t_select=t_select, t_rewrite=t_rewrite),
                    )
                    return self._build_response(
                        user_input=user_input,
                        normalized=normalized,
                        rewritten=rewritten,
                        idiom=chosen.word,
                        used_idiom=True,
                        reason=reason,
                        candidates=candidates,
                        fallback=False,
                        elapsed_ms=elapsed,
                    )
                logger.warning("指定成语改写两次尝试均未通过校验，进入回退改写")
            elif pick == 0:
                # 模型主动判断候选都不合适：不指定成语直接书面化改写（正常 NONE 路径）
                rewritten, reason, degraded = self._fallback_rewrite(
                    user_input, factual=use_factual_rewrite
                )
                t_fallback = time.perf_counter()
                elapsed = (t_fallback - started) * 1000
                logger.info(
                    "rewrite done used_idiom=False idiom=None fallback={} elapsed_ms={:.1f} stage_ms[{}]",
                    degraded,
                    elapsed,
                    stage_ms(t_select=t_select, t_rewrite=t_fallback),
                )
                return self._build_response(
                    user_input=user_input,
                    normalized=normalized,
                    rewritten=rewritten,
                    idiom=None,
                    used_idiom=False,
                    reason=reason,
                    candidates=candidates,
                    fallback=degraded,
                    elapsed_ms=elapsed,
                )
            else:
                logger.warning("选词阶段两次尝试均失败，进入回退改写")
        else:
            logger.warning("召回候选为空，直接进入回退改写")

        # [5] 回退：不强制使用成语的文雅改写
        rewritten, reason, _degraded = self._fallback_rewrite(
            user_input, factual=use_factual_rewrite
        )
        elapsed = (time.perf_counter() - started) * 1000
        logger.info(
            "rewrite done used_idiom=False fallback=True elapsed_ms={:.1f}",
            elapsed,
        )
        return self._build_response(
            user_input=user_input,
            normalized=normalized,
            rewritten=rewritten,
            idiom=None,
            used_idiom=False,
            reason=reason,
            candidates=candidates,
            fallback=True,
            elapsed_ms=elapsed,
        )

    # ------------------------------------------------------------------ [1] 归一化
    def _normalize_query(self, user_input: str) -> tuple[str, bool]:
        messages = build_normalize_messages(user_input)
        try:
            raw = self.llm.chat(
                messages,
                think=self.settings.ollama_think_normalize,
                max_tokens=self.settings.ollama_max_tokens_normalize,
                temperature=self.settings.llm_temperature,
                format_json=False,
            )
        except LLMError as exc:
            logger.warning("归一化调用失败，使用原句作为查询：{}", exc)
            return user_input, False
        normalized = clean_normalized_output(raw, fallback=user_input)
        return normalized, True

    # ------------------------------------------------------------------ [2] 双路召回
    def _dual_recall(self, user_input: str, normalized: str, top_k: int) -> list[_Candidate]:
        # 原句与归一化句一次批量编码：少一次 HTTP 往返（SiliconFlow 单次 ~150ms）
        if normalized and normalized != user_input:
            vectors = self.embedding.embed_batch([user_input, normalized])
            queries: list[tuple[str, list[float]]] = [
                ("original", vectors[0]),
                ("normalized", vectors[1]),
            ]
        else:
            queries = [("original", self.embedding.embed_one(user_input))]

        merged: dict[str, _Candidate] = {}
        for tag, vec in queries:
            try:
                items = self.vector_store.query(vec, n_results=top_k)
            except VectorStoreError as exc:
                raise PipelineNotReady(f"向量检索失败：{exc}") from exc
            logger.debug("recall[{}] hit={}", tag, len(items))
            for item in items:
                cand = self._to_candidate(item)
                if cand is None:
                    continue
                existing = merged.get(cand.word)
                if existing is None or cand.rank_score > existing.rank_score:
                    merged[cand.word] = cand

        ranked = sorted(merged.values(), key=lambda c: c.rank_score, reverse=True)
        if ranked:
            cutoff = ranked[0].rank_score - CANDIDATE_SCORE_GAP
            kept = [c for c in ranked if c.rank_score >= cutoff]
            if len(kept) < 2:
                kept = ranked[:2]
            ranked = _dedupe_near_variants(kept)
            # 异形词/生僻变体（释义以「同/亦作…」。结尾或「犹…」开头）不送进选词：
            # 2B 经常被 言信行果/心悦神怡/时运不齐 这类变体吸引，选完又用不出来；
            # 只有当候选里几乎全是变体（<2 条常用词）时才保留它们兜底。
            non_variants = [c for c in ranked if not c.variant]
            if len(non_variants) >= 2:
                ranked = non_variants
        return ranked[: self.settings.max_candidates]

    @staticmethod
    def _to_candidate(item: RetrievedItem) -> _Candidate | None:
        meta = item.metadata or {}
        word = str(meta.get("word") or "").strip()
        if not word:
            # 兜底：从 document 的 "word：explanation" 中取词
            head = item.document.split("：", 1)[0].strip() if item.document else ""
            word = head
        if not word:
            return None
        explanation = str(meta.get("explanation") or "")
        return _Candidate(
            word=word,
            score=float(item.score),
            source=str(meta.get("source") or "idiom"),
            pinyin=str(meta.get("pinyin") or ""),
            explanation=explanation,
            derivation=str(meta.get("derivation") or ""),
            example=str(meta.get("example") or ""),
            variant=is_variant_explanation(explanation),
        )

    # ------------------------------------------------------------------ [3] 选词（只输出编号）
    def _select_with_retry(
        self, user_input: str, candidates: list[_Candidate], normalized: str = ""
    ) -> int | None:
        prompt_candidates = [c.to_prompt_dict() for c in candidates]
        max_pick = len(candidates)
        messages = build_select_messages(
            user_input,
            prompt_candidates,
            max_candidates=self.settings.max_candidates,
            intent=normalized,
        )

        for attempt in (1, 2):
            try:
                raw = self.llm.chat(
                    messages,
                    think=self.settings.ollama_think_rewrite,
                    max_tokens=self.settings.ollama_max_tokens_select,
                    temperature=self.settings.llm_temperature,
                    format_json=self.settings.ollama_format_json,
                )
            except LLMError as exc:
                logger.warning("选词第 {} 次调用失败：{}", attempt, exc)
                return None

            pick, error = parse_pick(raw, max_pick)
            if pick is not None:
                word = candidates[pick - 1].word if pick > 0 else "NONE"
                logger.info("选词结果 pick={} word={}", pick, word)
                return pick

            logger.warning(
                "[select#{}] 解析失败 error={} raw={!r}",
                attempt,
                error,
                " ".join(raw.split())[:150],
            )
            if attempt == 1:
                messages = [
                    *messages,
                    {"role": "assistant", "content": raw[:200]},
                    {"role": "user", "content": _select_corrective_message([error], max_pick)},
                ]
        return None

    # ------------------------------------------------------------------ [4] 用指定成语改写
    def _rewrite_with_idiom_with_retry(
        self, user_input: str, candidate: _Candidate
    ) -> tuple[str, str] | None:
        messages = build_rewrite_idiom_messages(
            user_input, candidate.word, candidate.explanation
        )
        for attempt in (1, 2):
            try:
                raw = self.llm.chat(
                    messages,
                    think=self.settings.ollama_think_rewrite,
                    max_tokens=self.settings.ollama_max_tokens_rewrite,
                    temperature=self.settings.llm_temperature,
                    format_json=self.settings.ollama_format_json,
                )
            except LLMError as exc:
                logger.warning("成语改写第 {} 次调用失败：{}", attempt, exc)
                return None

            try:
                data = parse_llm_json(raw)
                outcome = validate_idiom_rewrite(data, candidate.word, user_input)
            except LLMJSONError as exc:
                outcome = ValidationOutcome(
                    ok=False, rewritten="", errors=[f"json_parse_error: {exc}"]
                )
            if outcome.ok:
                if outcome.warnings:
                    logger.warning("成语改写告警：{}", outcome.warnings)
                return outcome.rewritten, outcome.reason

            log_validation_failure(f"rewrite#{attempt}", outcome, raw)
            if attempt == 1:
                messages = [
                    *messages,
                    {"role": "assistant", "content": raw[:300]},
                    {
                        "role": "user",
                        "content": _rewrite_corrective_message(outcome.errors, candidate.word),
                    },
                ]
        return None

    # ------------------------------------------------------------------ [5] 回退改写
    def _fallback_rewrite(self, user_input: str, factual: bool = False) -> tuple[str, str, bool]:
        """不指定成语的书面化改写。返回 (rewritten, reason, degraded)。

        factual=True 表示原句是转述他人言行的叙事/报道句，使用「忠实转述」专用 prompt：
        保留专有名词与事实、不替说话人下定性（避免 2B 把「某人说」写成「散布谣言」）。

        degraded=True 表示模型两次都没给出可用 JSON，最终退化为纯文本/原句。
        """
        messages = (
            build_factual_messages(user_input)
            if factual
            else build_fallback_messages(user_input)
        )
        last_raw = ""
        for attempt in (1, 2):
            try:
                raw = self.llm.chat(
                    messages,
                    think=False,
                    max_tokens=self.settings.ollama_max_tokens_fallback,
                    temperature=self.settings.llm_temperature,
                    format_json=self.settings.ollama_format_json,
                )
            except LLMError as exc:
                # 回退阶段模型也不可用：抛出由 API 层转 503，而不是返回错误内容
                logger.error("回退改写调用失败：{}", exc)
                raise
            last_raw = raw
            try:
                data = parse_llm_json(raw)
                outcome = validate_fallback_output(data, user_input)
            except LLMJSONError as exc:
                outcome = ValidationOutcome(
                    ok=False, rewritten="", errors=[f"json_parse_error: {exc}"]
                )
            if outcome.ok:
                reason = outcome.reason or "候选均不合适，直接文雅改写。"
                return outcome.rewritten, reason, False

            log_validation_failure(f"fallback#{attempt}", outcome, raw)
            if attempt == 1:
                detail = describe_errors(outcome.errors) if outcome.errors else "输出不合格"
                messages = [
                    *messages,
                    {"role": "assistant", "content": raw[:500]},
                    {
                        "role": "user",
                        "content": (
                            f"上次输出不合格：{detail}。\n"
                            '请只输出一个合法 JSON 对象：{"rewritten":"...","reason":"..."}，'
                            "rewritten 不能为空，并保留原句语气（原句是疑问句则改写句仍是疑问句）。"
                        ),
                    },
                ]

        # 两次都没拿到 JSON：若模型给了纯文本，清洗后直接作为改写结果
        cleaned = _strip_wrapping(_first_line(last_raw))
        if cleaned and not cleaned.startswith("{"):
            return cleaned, "模型未按要求输出 JSON，已采用其纯文本改写结果。", True
        return user_input, "模型输出不可用，保留原句。", True

    # ------------------------------------------------------------------ 响应组装
    def _passthrough_response(
        self, user_input: str, reason: str, elapsed_ms: float
    ) -> RewriteResponse:
        """不可改写内容（非中文 / 模型看不懂）：不做任何改写，原样返回原句。"""
        return self._build_response(
            user_input=user_input,
            normalized=user_input,
            rewritten=user_input,
            idiom=None,
            used_idiom=False,
            reason=reason,
            candidates=[],
            fallback=False,
            elapsed_ms=elapsed_ms,
        )

    def _build_response(
        self,
        *,
        user_input: str,
        normalized: str,
        rewritten: str,
        idiom: str | None,
        used_idiom: bool,
        reason: str,
        candidates: list[_Candidate],
        fallback: bool,
        elapsed_ms: float,
    ) -> RewriteResponse:
        return RewriteResponse(
            input=user_input,
            normalized_query=normalized,
            rewritten=rewritten,
            idiom=idiom if used_idiom else None,
            used_idiom=used_idiom,
            reason=reason,
            candidates=[c.to_schema() for c in candidates],
            fallback=fallback,
            embedding_fallback=False,
            elapsed_ms=round(elapsed_ms, 1),
        )
