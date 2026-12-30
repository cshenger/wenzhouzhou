"""原始数据加载与检索文本（document）构造，供 build_index 与单测使用。"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from loguru import logger

from app.schemas import IndexRecord

_WS_RE = re.compile(r"\s+")
# 原始数据里表示「没有」的占位值（如 derivation/example 为 "无"）
_EMPTY_PLACEHOLDERS = {"无", "暂无", "没有", "无。", "-", "—", "/", "空"}
# 例句里的 ～ / ~ 是成语本身的占位符（如「服其～」），直接 embed 是噪声，替换回成语
_TILDE_RE = re.compile(r"[～~]")
# 释义以「同XXX”。」「亦作XXX”。」结尾，或以「犹XXX」开头的是异形词/生僻变体
# （如 见所不见 同见所未见、时运不齐 亦作时运不济、心悦神怡 犹心旷神怡），排序时降权/过滤
_VARIANT_END_RE = re.compile(r"(?:同|亦作)[^。；]{1,12}”。?\s*$")
_VARIANT_START_RE = re.compile(r"^犹(?!豫)")

# 字段别名探测：不同版本原始成语数据字段名略有差异
_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "word": ("word", "ci", "name"),
    "pinyin": ("pinyin",),
    "explanation": ("explanation", "meaning", "explain"),
    "derivation": ("derivation", "source", "origin", "from"),
    "example": ("example", "lizi"),
}

# 入库文本的长度上限：保证 word + explanation 核心完整，同时给出处/例句留空间，
# 总长控制在 embedding 的 480 字输入上限内。
MAX_EXPLANATION_CHARS = 160
MAX_DERIVATION_CHARS = 120
MAX_EXAMPLE_CHARS = 120


@dataclass
class LoadStats:
    idiom_total: int = 0
    word_total: int = 0
    skipped_empty: int = 0
    skipped_duplicate: int = 0
    included_idioms: int = 0
    included_words: int = 0
    extra: dict[str, Any] = field(default_factory=dict)


def clean_text(value: Any) -> str:
    """折叠所有空白（含换行）为单个空格并去首尾空白。"""
    if value is None:
        return ""
    return _WS_RE.sub(" ", str(value)).strip()


def clip_text(text: str, limit: int) -> str:
    clean = clean_text(text)
    if len(clean) <= limit:
        return clean
    return clean[:limit].rstrip()


def _pick(raw: dict[str, Any], field_name: str) -> str:
    for key in _FIELD_ALIASES[field_name]:
        if key in raw and raw[key] not in (None, ""):
            return clean_text(raw[key])
    return ""


def _clean_optional(value: str) -> str:
    """可选字段（出处/例句）：把「无」等占位值视为空，避免写入「出处：无。例句：无」这种噪声。"""
    clean = clean_text(value)
    if clean.strip("。. ") in _EMPTY_PLACEHOLDERS:
        return ""
    return clean


def fill_example_word(example: str, word: str) -> str:
    """把例句中的 ～ / ~ 占位符替换成成语本身，让例句真正包含该成语。"""
    if not example or not word:
        return example
    return _TILDE_RE.sub(word, example)


def is_variant_explanation(explanation: Any) -> bool:
    """释义是否为异形词/生僻变体（以「同/亦作XXX”。」结尾，或以「犹XXX」开头）。"""
    text = clean_text(explanation)
    return bool(_VARIANT_END_RE.search(text) or _VARIANT_START_RE.search(text))


def build_document(
    word: str,
    explanation: str,
) -> str:
    """用于 embedding 的检索文本：只保留 {word}：{explanation}。

    实测把出处（文言引文）和例句拼进去会显著稀释语义向量（文档长短不一、引文与口语 query 无关）：
    12 条成语贴合池内重排 Hit@5 从 10/12 掉到 3/12、平均排名从 3.08 掉到 8.17。
    因此出处/例句不参与 embedding，只保存在 metadata 里供选词 prompt 展示。
    """
    return f"{word}：{explanation}"


def _load_json_list(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"数据文件不存在：{path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"数据文件不是合法 JSON：{path}（{exc}）") from exc
    if not isinstance(data, list):
        raise ValueError(f"数据文件应为 JSON 数组：{path}")
    return [item for item in data if isinstance(item, dict)]


def load_index_records(
    idiom_path: str | Path,
    word_path: str | Path | None = None,
    include_words: bool = False,
    *,
    max_explanation_chars: int = MAX_EXPLANATION_CHARS,
    max_derivation_chars: int = MAX_DERIVATION_CHARS,
    max_example_chars: int = MAX_EXAMPLE_CHARS,
    limit: int | None = None,
) -> tuple[list[IndexRecord], LoadStats]:
    """读取 idiom.json（及可选 word.json），映射字段、过滤空值、去重、构造 document。"""
    stats = LoadStats()
    records: list[IndexRecord] = []
    seen: set[tuple[str, str]] = set()

    def _collect(path: Path, source: str, prefix: str) -> None:
        raw_list = _load_json_list(path)
        if source == "idiom":
            stats.idiom_total = len(raw_list)
        else:
            stats.word_total = len(raw_list)

        for raw in raw_list:
            word = _pick(raw, "word")
            explanation = _pick(raw, "explanation")
            if not word or not explanation:
                stats.skipped_empty += 1
                continue
            key = (source, word)
            if key in seen:
                stats.skipped_duplicate += 1
                continue
            seen.add(key)

            pinyin = _pick(raw, "pinyin")
            derivation = clip_text(_clean_optional(_pick(raw, "derivation")), max_derivation_chars)
            example = clip_text(
                fill_example_word(_clean_optional(_pick(raw, "example")), word),
                max_example_chars,
            )
            explanation_clipped = clip_text(explanation, max_explanation_chars)
            document = build_document(word, explanation_clipped)

            records.append(
                IndexRecord(
                    id=f"{prefix}_{word}",
                    word=word,
                    pinyin=pinyin,
                    explanation=explanation_clipped,
                    derivation=derivation,
                    example=example,
                    source=source,
                    document=document,
                )
            )
            if source == "idiom":
                stats.included_idioms += 1
            else:
                stats.included_words += 1

            if limit is not None and len(records) >= limit:
                break

    idiom_p = Path(idiom_path)
    _collect(idiom_p, "idiom", "idiom")

    if include_words and word_path:
        if limit is None or len(records) < limit:
            word_p = Path(word_path)
            if word_p.is_file():
                _collect(word_p, "word", "word")
            else:
                logger.warning("WORD_DATA_PATH 不存在，已跳过 word.json：{}", word_p)

    if limit is not None:
        records = records[:limit]
    logger.info(
        "数据加载完成：idiom 总 {} 条，word 总 {} 条，跳过空值 {}，跳过重复 {}，入库 {} 条",
        stats.idiom_total,
        stats.word_total,
        stats.skipped_empty,
        stats.skipped_duplicate,
        len(records),
    )
    return records, stats
