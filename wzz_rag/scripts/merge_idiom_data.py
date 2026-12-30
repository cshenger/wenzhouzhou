"""清洗扩展成语词库并与现有基底词库合并（增量更新的数据准备步骤）。

设计原则：
- 基底词库（默认 chinese-xinhua/data/idiom.json）条目**原样保留**，不以扩展库覆盖，
  保证已入库 Chroma 向量的 document / metadata 与数据源完全一致，可安全使用
  ``build_index.py --resume`` 只向量化清洗后的新增条目。
- 扩展词库（默认 chinese-idiom/data/idiom.json，爬自 hanyuguoxue.com）中仅接纳
  高质量、规范的四字成语，剔除异形词、参见/典故拼接、非四字、叠词、口语化词条等噪声；
  允许含生僻字的成语；对释义超长（>160 字）的条目先剥离词典尾注、提取核心释义并精简改写，
  改写后合格的正常入库，只有纯异形词/参见条或无法安全精简的才剔除。

用法：
    python scripts/merge_idiom_data.py
    python scripts/merge_idiom_data.py --dry-run       # 只统计，不写合并文件
    python scripts/merge_idiom_data.py --base X.json --extra Y.json --output Z.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from loguru import logger  # noqa: E402

from app.documents import MAX_EXPLANATION_CHARS, clean_text, is_variant_explanation  # noqa: E402

# 仅接纳纯汉字四字成语（避开生僻扩展区汉字、标点、谚语长句）
_HANZI4_RE = re.compile(r"^[\u4e00-\u9fff]{4}$")
# 词典交叉引用 / 异形词 / 典故拼接标记
_NOISE_RE = re.compile(
    r"参见|见[「“『\[]|【典故】|[△※]|同[“「]|即[“「]|亦作|(?:谚语|俗语|口语|方言)"
)
# 释义中混入的英文/数字多为词典版本注记或引用编号
_LATIN_DIGIT_RE = re.compile(r"[A-Za-z0-9]")
# 仅描述贺辞/挽辞用途的词条，不适合日常口语润色
_CEREMONIAL_RE = re.compile(r"^用于(?:祝贺|哀挽|吊唁|祝寿|贺)")
MIN_EXPLANATION_CHARS = 6

# 少数长释义以整段典故开头、无现成核心句可抽，给出忠实原词典的凝练释义
EXPLICIT_REWRITES: dict[str, str] = {
    "董龙鸡狗": "指斥佞臣或行为卑污的人。",
    "见仁见知": "泛指人们从不同角度对同一对象所持看法各异。",
    "麻衣相法": "旧时托名麻衣道者所传的相术、相书，后泛指看相算命之术。",
    "呕出心肝": "形容费尽心血、苦苦思索，多指诗文创作极为用心。",
    "上屋抽梯": "诱人上屋后抽去梯子，使其进退两难、被迫就范。",
    "桃符换旧": "旧时指除夕更换桃符（春联），比喻除旧迎新。",
    "堂间处燕": "比喻处在危险之中而不自知。",
    "悬壶济世": "指行医治病、救人济世。",
    "为法自毙": "比喻自己制定的法令、办法反使自己受害。",
}


def _finish_explanation(text: str) -> str | None:
    """收尾清理：去脚注/参见残留/重复标点，补句号并校验长度。"""
    text = clean_text(re.sub(r"\[\d+\]", "", text))
    text = re.sub(r"(?:参|参见)[。；]?\s*$", "", text)
    text = re.sub(r"。”。$", "。”", text.strip()).rstrip("；，、 ")
    if len(text) < MIN_EXPLANATION_CHARS:
        return None
    if text[-1] not in "。！？”":
        text += "。"
    return text if len(text) <= MAX_EXPLANATION_CHARS else None


def rewrite_long_explanation(word: str, explanation: str) -> str | None:
    """把超长释义精简到 MAX_EXPLANATION_CHARS 以内；无法安全精简时返回 None。"""
    if word in EXPLICIT_REWRITES:
        return EXPLICIT_REWRITES[word]
    text = clean_text(explanation)
    if len(text) <= MAX_EXPLANATION_CHARS:
        return text

    # 若有【释义】/【释义一】标签，优先提取核心释义段
    match = re.search(r"【释义(?:一|二)?】(.+?)(?=【|$)", text)
    if match:
        text = clean_text(match.group(1))
    else:
        # 剥离词典尾注（典故、参见、例句、引文等）
        text = clean_text(re.split(r"【典故】|见[「“『\[]|●|○|出处[：:]", text)[0])
    text = clean_text(re.sub(r"\[\d+\]", "", text))
    if len(text) <= MAX_EXPLANATION_CHARS:
        return _finish_explanation(text)

    # 按完整句保留，避免截断半句
    sentences = [s.strip() for s in re.split(r"(?<=[。！？；])", text) if s.strip()]
    kept: list[str] = []
    for sentence in sentences:
        candidate = "".join(kept) + sentence
        if len(candidate) > MAX_EXPLANATION_CHARS:
            break
        kept.append(sentence)
    if kept:
        return _finish_explanation("".join(kept))

    # 首句本身超长：按逗号/顿号切分保留前半
    parts = [
        p.strip()
        for p in re.split(r"(?<=[，、；])", sentences[0] if sentences else text)
        if p.strip()
    ]
    kept = []
    for part in parts:
        candidate = "".join(kept) + part
        if len(candidate) > MAX_EXPLANATION_CHARS - 1:
            break
        kept.append(part)
    return _finish_explanation("".join(kept)) if kept else None


def rejection_reason(raw: dict[str, Any]) -> str | None:
    """返回拒绝原因；None 表示这条新增成语质量合格可入库。"""
    word = clean_text(raw.get("word"))
    explanation = clean_text(raw.get("explanation"))
    pinyin = clean_text(raw.get("pinyin"))

    if not _HANZI4_RE.match(word):
        return "非纯汉字四字"
    if len(pinyin.split()) != len(word):
        return "拼音音节数与字数不符"
    if len(explanation) < MIN_EXPLANATION_CHARS:
        return f"释义过短(<{MIN_EXPLANATION_CHARS}字)"
    if len(explanation) > MAX_EXPLANATION_CHARS:
        return f"释义过长(>{MAX_EXPLANATION_CHARS}字)"
    if _NOISE_RE.search(explanation):
        return "交叉引用/异形词/典故拼接/口语标记"
    if is_variant_explanation(explanation):
        return "异形词释义(同/亦作/犹)"
    if len(explanation) <= 45 and re.search(r"(?:犹|即|同|亦作|义犹|义同|义仿)[“「『]", explanation):
        return "异形词/参见释义"
    if _LATIN_DIGIT_RE.search(explanation):
        return "释义含英文或数字"
    if len(word) == 4 and word[0] == word[1] and word[2] == word[3]:
        return "AABB 叠词（非成语口语）"
    if _CEREMONIAL_RE.search(explanation):
        return "纯用途贺辞/挽辞"
    return None


def load_json_list(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not all(isinstance(x, dict) for x in data):
        raise ValueError(f"数据文件应为 JSON 对象数组：{path}")
    return data


def merge(
    base: list[dict[str, Any]],
    extra: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """合并词库并返回 (合并结果, 清洗统计报告)。"""
    base_words = {clean_text(d.get("word")) for d in base}
    accepted: list[dict[str, Any]] = []
    rejected: Counter[str] = Counter()
    rejected_samples: list[dict[str, str]] = []
    rewritten_samples: list[dict[str, str]] = []
    rewritten_count = 0
    seen_extra: set[str] = set()

    for raw in extra:
        word = clean_text(raw.get("word"))
        if not word or word in base_words:
            continue
        if word in seen_extra:
            rejected["扩展库内重复"] += 1
            continue
        seen_extra.add(word)

        candidate = dict(raw)
        original_explanation = clean_text(raw.get("explanation"))
        rewritten = False
        if len(original_explanation) > MAX_EXPLANATION_CHARS:
            short = rewrite_long_explanation(word, original_explanation)
            if not short:
                rejected["释义过长且无法精简"] += 1
                if len(rejected_samples) < 20:
                    rejected_samples.append(
                        {"word": word, "reason": "释义过长且无法精简", "explanation": original_explanation[:80]}
                    )
                continue
            candidate["explanation"] = short
            rewritten = True

        reason = rejection_reason(candidate)
        if reason:
            rejected[reason] += 1
            if len(rejected_samples) < 20:
                rejected_samples.append(
                    {"word": word, "reason": reason, "explanation": original_explanation[:80]}
                )
            continue
        if rewritten:
            rewritten_count += 1
            if len(rewritten_samples) < 40:
                rewritten_samples.append(
                    {
                        "word": word,
                        "before": original_explanation[:120],
                        "after": candidate["explanation"],
                    }
                )
        accepted.append(candidate)

    merged = list(base) + accepted
    overlap_with_base = sum(1 for d in extra if clean_text(d.get("word")) in base_words)
    report = {
        "base_count": len(base),
        "extra_count": len(extra),
        "overlap_with_base": overlap_with_base,
        "extra_unique": len(seen_extra),
        "accepted_count": len(accepted),
        "rewritten_count": rewritten_count,
        "rejected_count": sum(rejected.values()),
        "rejected_reasons": dict(rejected.most_common()),
        "merged_count": len(merged),
        "accepted_samples": [
            {"word": clean_text(d.get("word")), "explanation": clean_text(d.get("explanation"))[:80]}
            for d in accepted[:15]
        ],
        "rewritten_samples": rewritten_samples,
        "rejected_samples": rejected_samples,
    }
    return merged, report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="清洗扩展成语词库并与现有基底词库合并")
    parser.add_argument(
        "--base",
        type=Path,
        default=PROJECT_ROOT.parent / "chinese-xinhua" / "data" / "idiom.json",
        help="基底词库（原样保留）",
    )
    parser.add_argument(
        "--extra",
        type=Path,
        default=PROJECT_ROOT.parent / "chinese-idiom" / "data" / "idiom.json",
        help="扩展词库（清洗后仅取新增高质量条目）",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT.parent / "chinese-idiom" / "data" / "idiom_merged.json",
        help="合并后的 JSON 输出路径",
    )
    parser.add_argument("--report", type=Path, default=None, help="清洗报告 JSON 路径（可选）")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不写输出文件")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    base = load_json_list(args.base)
    extra = load_json_list(args.extra)
    merged, report = merge(base, extra)

    logger.info(
        "基底 {} 条，扩展 {} 条（与基底重合 {}），清洗接纳 {} 条（含释义精简改写 {} 条）、剔除 {} 条，合并后 {} 条",
        report["base_count"],
        report["extra_count"],
        report["overlap_with_base"],
        report["accepted_count"],
        report["rewritten_count"],
        report["rejected_count"],
        report["merged_count"],
    )
    for reason, count in report["rejected_reasons"].items():
        logger.info("  剔除 {}: {} 条", reason, count)

    if not args.dry_run:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(merged, ensure_ascii=False), encoding="utf-8")
        logger.info("合并词库已写入 {}（{:.1f} MB）", args.output, args.output.stat().st_size / 1024 / 1024)
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            logger.info("清洗报告已写入 {}", args.report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
