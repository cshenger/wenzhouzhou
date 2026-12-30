"""输出解析与词表校验。

两道关卡：
1. parse_llm_json：2.5B 小模型输出常夹带解释或代码块，需要容错提取 JSON 对象。
2. WordValidator：idiom 非 NONE 时必须在 word_set.json 中，这是硬门槛。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from loguru import logger

_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.DOTALL)
_NONE_TOKENS = {"NONE", "NULL", "N/A", "无", "没有", "未使用", "无合适成语"}
_QUESTION_END_RE = re.compile(r"[?？]\s*$")
# 注意不要包含裸「什么/怎么/如何/哪」：陈述句里常出现「做什么都不顺」「不怎么好」
# 「结果如何不敢保证」「这哪里说得过去」；反问句通常以问号结尾，仍能被 _QUESTION_END_RE 识别
_QUESTION_WORD_RE = re.compile(
    r"(吗|呢|何时|什么时候|多久|几时|(?<!不)怎么|怎样|为什么|为何|谁|多少|"
    r"能不能|可不可以|可以吗|是否|是不是|有没有|要不要|好不好|行不行|对不对)"
)
_REQUEST_RE = re.compile(
    r"(帮我|帮忙|帮一下|麻烦|请帮|请把|请你|请给|请为|劳驾|借我|借你的|借你|借一下|借点|给我|"
    r"能不能|可不可以|可以帮|可以给|谢谢)"
)
# 转述他人言行的叙事句：出现言说动词（说/称/表示/举报/曝光…），并带结果或被动标记
# （然后/结果/后来/随后/于是/因此/被/遭）。这类句子通常只是陈述「某人说了什么、随后怎样」，
# 说话人本人没有明确褒贬；2B 容易把「某人说某产品虚假宣传」误读成「某人散布谣言」并硬套
# 流言惑众/以讹传讹 这类定性成语，因此单独识别出来交给确定性规则处理。
_SPEECH_VERB_RE = re.compile(
    r"(?:(?<!小)说(?!明|服)|声称|宣称|(?<![名赞对])称(?!呼|号|赞|心|职|霸)|表示|反映|举报|"
    r"投诉|爆料|发文|发帖|撰文|曝光|质疑|指出)"
)
_NARRATIVE_RESULT_RE = re.compile(r"(被|遭|然后|结果|后来|随后|于是|因此|因而|以致|所以)")
# 中文汉字（CJK 统一表意文字）：判断输入是否包含中文
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
# 归一化模型「看不懂/无法理解」时的拒答话术（如「抱歉，我无法确定您提到的"cls"具体指什么…」）。
# 只匹配句首或明确针对输入的拒答，避免把正常的「表达抱歉」「陈述不清楚」误判成拒答。
_REFUSAL_RE = re.compile(
    r"^(?:很?抱歉|对不起|我?(?:无法|不能)|您(?:提到|说)的|这(?:个词|句话|段话)?(?:可能)?不是)"
    r"|无法(?:确定|理解|判断|识别|回答|翻译|改写)您"
    r"|不是(?:完整|清晰|明确)的?(?:句子|语句|表达|内容)"
)
# 「吗/呢/么」收尾才算疑问尾（排除 什么/这么/那么/多么/怎么/要么 这类以「么」结尾的陈述词）
_QUESTION_TAIL_RE = re.compile(r"(?:(?<![什这那多怎要])么|吗|呢)\s*[。.!！~～]*\s*$")
# 「问信息」的疑问词（区别于 何不/何愁/岂 这类文言反问修辞）
_INFO_QUESTION_RE = re.compile(
    r"(吗|呢|何时|什么时候|几时|如何|怎样|(?<!不)怎么|多少|什么)"
)
_FIRST_PERSON_RE = re.compile(r"(我|吾|余)")
# 注意不把「其」算进来：「吾…其寝其寐」里的「其」仍指代第一人称主语
_THIRD_PERSON_MARKERS = ("他", "她", "彼")
# 2B 模型偶发中英混杂乱码（如「竟 nearly 误了课程」「ashi」）；原句没有英文时视为异常
_LATIN_RE = re.compile(r"[A-Za-z]{2,}")


def is_question_like(text: str) -> bool:
    """判断句子是否为疑问/询问语气（以问号结尾或含常见疑问词）。用于召回门控，口径偏宽。"""
    t = str(text or "").strip()
    if not t:
        return False
    if _QUESTION_END_RE.search(t):
        return True
    return bool(_QUESTION_WORD_RE.search(t))


def has_question_form(text: str) -> bool:
    """严格判断句子表面是否带疑问形式：以问号结尾，或以「吗/呢/么」收尾。

    校验「原句与改写句语气是否一致」时用严格口径，避免把陈述句里的
    「怎么/哪里/为什么」误判成疑问（如「你怎么总答非所问，还不快走人。」）。
    """
    t = str(text or "").strip()
    if not t:
        return False
    if _QUESTION_END_RE.search(t):
        return True
    return bool(_QUESTION_TAIL_RE.search(t))


def _clean_rewritten(text: str) -> str:
    """去掉小模型偶发输出的 Markdown 加粗星号/代码反引号。"""
    return str(text or "").replace("*", "").replace("`", "").strip()


def _max_rewrite_chars(user_input: str) -> int:
    """改写句长度上限：避免模型把一句短口语扩写成一大段古文。"""
    n = len(user_input or "")
    return max(int(n * 1.6) + 10, n + 16)


def is_info_question(text: str) -> bool:
    """以问号结尾且含「问信息」词（而非 何不/何愁/岂 等反问修辞）的疑问句。"""
    t = str(text or "").strip()
    return bool(_QUESTION_END_RE.search(t)) and bool(_INFO_QUESTION_RE.search(t))


def _person_mismatch(user_input: str, rewritten: str) -> bool:
    """原句是第三人称叙述（有 他/她、无 我/吾/余），改写却把主语写成了 我/吾/余。"""
    src = user_input or ""
    if not any(m in src for m in ("他", "她")) or _FIRST_PERSON_RE.search(src):
        return False
    head = rewritten.lstrip("「『“\"' \t")
    if head.startswith(("我", "吾", "余")):
        return True
    # 「无他念耳」里的「他」不是人称代词，故正文部分也只看开头主语外的 彼/她/他 较少误判
    return bool(_FIRST_PERSON_RE.search(rewritten)) and not any(
        m in rewritten for m in _THIRD_PERSON_MARKERS
    )


def _check_tone_and_length(rewritten: str, user_input: str) -> list[str]:
    errors: list[str] = []
    request = is_request_like(user_input)
    # 请求句用疑问式或祈使式表达都合理（如「烦请借君充电器一用」），不强制疑问形式；
    # 陈述句只拦截「新造信息型疑问句」，允许「何不…」「何愁…」这类文言反问修辞。
    if not request and has_question_form(user_input) and not has_question_form(rewritten):
        errors.append("question_form_lost")
    elif not request and not has_question_form(user_input) and is_info_question(rewritten):
        errors.append("question_form_added")
    if _person_mismatch(user_input, rewritten):
        errors.append("person_mismatch")
    if _LATIN_RE.search(rewritten) and not _LATIN_RE.search(user_input or ""):
        errors.append("latin_noise")
    if len(rewritten) > _max_rewrite_chars(user_input):
        errors.append(f"rewritten_too_long: {len(rewritten)}")
    return errors


def is_request_like(text: str) -> bool:
    """判断句子是否为请求/祈使句（请人帮忙、借东西、关窗等）。"""
    return bool(_REQUEST_RE.search(str(text or "").strip()))


def is_reported_narrative(text: str) -> bool:
    """判断句子是否为「转述他人言行」的叙事/报道句（某人说/称……，然后/结果/被……）。

    例：「这个人说鸿茅药酒虚假宣传而且可能致病，然后就被内蒙古警方请去跨省逮捕了」。
    这类句子只在陈述事实，说话人没有明确评价，不应由 2B 归一化擅自改写成
    「散布虚假信息」，也不应硬套带定性色彩的成语。
    """
    t = str(text or "").strip()
    if not t:
        return False
    return bool(_SPEECH_VERB_RE.search(t)) and bool(_NARRATIVE_RESULT_RE.search(t))


def has_chinese(text: str) -> bool:
    """输入是否包含汉字。纯英文、数字、符号、表情等一律视为不可改写内容，原文返回。"""
    return bool(_CJK_RE.search(str(text or "")))


def looks_like_refusal(text: str) -> bool:
    """归一化输出是否像模型「看不懂/无法理解」的拒答话术（此时应原文返回，而不是继续选词）。"""
    t = str(text or "").strip()
    if not t:
        return False
    return bool(_REFUSAL_RE.search(t))


class LLMJSONError(ValueError):
    """模型输出无法解析为 JSON 对象。"""


class WordSetError(RuntimeError):
    """词表文件缺失或格式错误。"""


def _strip_fences(text: str) -> str:
    match = _FENCE_RE.search(text)
    if match and match.group(1).strip():
        return match.group(1).strip()
    return text


def _scan_balanced_objects(text: str) -> Iterable[str]:
    """扫描所有顶层平衡的 {...} 片段（正确处理字符串内的花括号与转义）。"""
    n = len(text)
    i = 0
    while i < n:
        if text[i] != "{":
            i += 1
            continue
        depth = 0
        in_str = False
        escape = False
        j = i
        while j < n:
            ch = text[j]
            if in_str:
                if escape:
                    escape = False
                elif ch == "\\":
                    escape = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        yield text[i : j + 1]
                        break
            j += 1
        i += 1


def parse_llm_json(raw: str) -> dict[str, Any]:
    """从模型原始输出中解析出 dict。

    1. 直接 json.loads（先去掉 ```json 代码块）
    2. 提取第一个平衡的 {...} 块解析
    3. 退化为首尾花括号截取再试
    失败抛 LLMJSONError。
    """
    if not isinstance(raw, str) or not raw.strip():
        raise LLMJSONError("模型输出为空")

    text = _strip_fences(raw.strip().lstrip("\ufeff"))

    # 1) 直接解析
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except (json.JSONDecodeError, TypeError):
        pass

    # 2) 扫描平衡花括号
    for candidate in _scan_balanced_objects(text):
        try:
            obj = json.loads(candidate)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(obj, dict):
            return obj

    # 3) 首尾花括号截取（兜底）
    first = text.find("{")
    last = text.rfind("}")
    if first != -1 and last > first:
        snippet = text[first : last + 1]
        try:
            obj = json.loads(snippet)
            if isinstance(obj, dict):
                return obj
        except (json.JSONDecodeError, TypeError):
            pass

    preview = " ".join(raw.split())[:120]
    raise LLMJSONError(f"无法解析模型输出为 JSON：{preview}")


def _normalize_idiom_token(value: Any) -> str:
    """去掉空白与常见包裹符号，返回规范化候选词。"""
    if value is None:
        return ""
    token = str(value).strip().strip("「」『』“”\"'`《》【】[]()（）.。 ")
    return token.strip()


def is_none_idiom(value: Any) -> bool:
    token = _normalize_idiom_token(value)
    if not token:
        return True
    return token.upper() in _NONE_TOKENS or token in _NONE_TOKENS


@dataclass
class WordValidator:
    """基于 word_set.json 的词表校验器。"""

    idioms: set[str] = field(default_factory=set)
    words: set[str] = field(default_factory=set)

    @property
    def size(self) -> int:
        return len(self.idioms) + len(self.words)

    def __contains__(self, word: str) -> bool:
        return word in self.idioms or word in self.words

    def is_valid(self, word: str) -> bool:
        return _normalize_idiom_token(word) in self

    @classmethod
    def from_file(cls, path: str | Path) -> "WordValidator":
        p = Path(path)
        if not p.is_file():
            raise WordSetError(
                f"词表文件不存在：{p}（请先运行 scripts/build_index.py 构建索引）"
            )
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise WordSetError(f"词表文件读取失败：{p}（{exc}）") from exc

        if isinstance(data, list):
            idioms = {str(x) for x in data if isinstance(x, str) and x}
            return cls(idioms=idioms, words=set())
        if not isinstance(data, dict):
            raise WordSetError(f"词表文件格式错误：{p}")

        idioms = {str(x) for x in (data.get("idioms") or []) if x}
        words = {str(x) for x in (data.get("words") or []) if x}
        if not idioms and not words:
            raise WordSetError(f"词表为空：{p}")
        return cls(idioms=idioms, words=words)


@dataclass
class ValidationOutcome:
    ok: bool
    rewritten: str
    idiom: str | None = None
    used_idiom: bool = False
    reason: str = ""
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def validate_rank_output(
    data: dict[str, Any] | None,
    validator: WordValidator,
    candidates: Iterable[str] | None = None,
) -> ValidationOutcome:
    """校验精排 JSON：rewritten 非空；idiom 为 NONE 或在词表内；若用成语则改写句必须真的用到它。

    「改写句里必须原样出现该成语」是为了避免模型声称用了成语、实际只写了近义白话。
    """
    if not isinstance(data, dict):
        return ValidationOutcome(ok=False, rewritten="", errors=["输出不是 JSON 对象"])

    errors: list[str] = []
    warnings: list[str] = []

    rewritten = str(data.get("rewritten") or "").strip()
    reason = str(data.get("reason") or "").strip()

    raw_idiom = data.get("idiom", "NONE")
    if is_none_idiom(raw_idiom):
        idiom: str | None = None
        used_idiom = False
    else:
        idiom = _normalize_idiom_token(raw_idiom)
        used_idiom = True
        if idiom not in validator:
            errors.append(f"idiom_not_in_word_set: {idiom}")
        elif candidates is not None and idiom not in set(candidates):
            # 词表内但不在本次候选里：不算硬失败，记录告警便于观察模型行为
            warnings.append(f"idiom_not_in_candidates: {idiom}")

    if not rewritten:
        errors.append("rewritten_empty")
    elif used_idiom and idiom and idiom not in rewritten:
        errors.append(f"idiom_not_in_rewritten: {idiom}")

    # reason 截断不阻断（不影响改写质量），仅记告警便于观察模型输出
    if reason and reason[-1] in "，、与和及并或":
        warnings.append("reason_incomplete")

    return ValidationOutcome(
        ok=not errors,
        rewritten=rewritten,
        idiom=idiom,
        used_idiom=used_idiom,
        reason=reason,
        errors=errors,
        warnings=warnings,
    )


def validate_fallback_output(
    data: dict[str, Any] | None,
    user_input: str | None = None,
) -> ValidationOutcome:
    """校验回退改写 JSON：rewritten 非空；原句与改写句疑问形式一致；不得过度扩写。"""
    if not isinstance(data, dict):
        return ValidationOutcome(ok=False, rewritten="", errors=["输出不是 JSON 对象"])
    rewritten = _clean_rewritten(data.get("rewritten"))
    reason = str(data.get("reason") or "").strip()
    errors: list[str] = []
    if not rewritten:
        errors.append("rewritten_empty")
    elif user_input is not None:
        errors.extend(_check_tone_and_length(rewritten, user_input))
    return ValidationOutcome(ok=not errors, rewritten=rewritten, reason=reason, errors=errors)


def log_validation_failure(stage: str, outcome: ValidationOutcome, raw: str) -> None:
    preview = " ".join(str(raw).split())[:200]
    logger.warning(
        "[{}] 校验失败 errors={} raw={!r}",
        stage,
        outcome.errors,
        preview,
    )


def parse_pick(raw: str, max_pick: int) -> tuple[int | None, str]:
    """解析选词阶段的 {"pick": n}。返回 (pick, error)，pick 范围 0..max_pick。

    0 表示「候选都不合适」。为兼容 2B 模型输出，除了严格 JSON 外还接受
    纯数字文本（如 "2"）以及 pick/index/choice 等字段名。
    """
    if max_pick < 0:
        return None, "invalid_max_pick"
    try:
        data = parse_llm_json(raw)
    except LLMJSONError:
        data = None

    if isinstance(data, dict):
        value: Any = None
        for key in ("pick", "index", "choice", "id"):
            if key in data:
                value = data[key]
                break
        if value is not None:
            if isinstance(value, bool):
                return None, f"pick_invalid: {value!r}"
            try:
                n = int(str(value).strip())
            except (TypeError, ValueError):
                return None, f"pick_invalid: {value!r}"
            if 0 <= n <= max_pick:
                return n, ""
            return None, f"pick_out_of_range: {n}"

    # 兜底：输出里只有一个裸数字（如 "2"）
    m = re.fullmatch(r"\s*(\d+)\s*", raw or "")
    if m:
        n = int(m.group(1))
        if 0 <= n <= max_pick:
            return n, ""
        return None, f"pick_out_of_range: {n}"
    return None, "json_parse_error: 无法从输出中解析 pick"


def validate_idiom_rewrite(
    data: dict[str, Any] | None,
    idiom: str,
    user_input: str | None = None,
) -> ValidationOutcome:
    """校验「指定成语改写」输出：rewritten 非空、原样包含指定成语；原句是疑问句时须保持疑问语气。"""
    if not isinstance(data, dict):
        return ValidationOutcome(ok=False, rewritten="", errors=["输出不是 JSON 对象"])
    rewritten = _clean_rewritten(data.get("rewritten"))
    reason = str(data.get("reason") or "").strip()
    errors: list[str] = []
    if not rewritten:
        errors.append("rewritten_empty")
    else:
        if idiom not in rewritten:
            errors.append(f"idiom_not_in_rewritten: {idiom}")
        if user_input is not None:
            errors.extend(_check_tone_and_length(rewritten, user_input))
    ok = not errors
    return ValidationOutcome(
        ok=ok,
        rewritten=rewritten,
        idiom=idiom if ok else None,
        used_idiom=ok,
        reason=reason,
        errors=errors,
    )


def describe_errors(errors: list[str]) -> str:
    """把英文错误码翻译成 2B 模型也能理解的中文纠错指令。"""
    parts: list[str] = []
    for err in errors:
        code, _, detail = err.partition(": ")
        detail = detail.strip()
        if code == "json_parse_error":
            parts.append("输出不是合法的 JSON 格式")
        elif code == "idiom_not_in_word_set":
            parts.append(
                f"成语“{detail}”不在允许的词表中，不得编造；"
                '请从候选列表中选择，或把 idiom 改为 "NONE"'
            )
        elif code == "idiom_not_in_rewritten":
            parts.append(
                f"改写句 rewritten 里没有原样出现指定的成语“{detail}”；"
                f"必须把“{detail}”这四个字原样写进改写句"
            )
        elif code == "pick_out_of_range":
            parts.append(f"编号 {detail} 超出候选范围")
        elif code == "pick_invalid":
            parts.append("pick 必须是整数编号")
        elif code == "rewritten_empty":
            parts.append("rewritten 为空，必须给出非空的文雅改写句")
        elif code == "rewritten_too_long":
            parts.append(
                f"改写句太长了（{detail} 字），原句并没有这么长；请精炼改写，"
                "不要扩写、不要引用无关古文套话、不要添加原句没有的情节"
            )
        elif code == "person_mismatch":
            parts.append(
                "原句说的是“他/她”（第三人称），改写句却把主语写成了“我/吾/余”；"
                "必须保持原人称（他→彼/其，我→吾），不得改成第一人称"
            )
        elif code == "latin_noise":
            parts.append("改写句里混入了英文单词/字母，请全部用中文重新改写")
        elif code == "question_form_lost":
            parts.append(
                "原句是疑问句，改写句必须保持疑问语气（以问号结尾或含“何时/怎么/吗”等疑问词），不能改成陈述句"
            )
        elif code == "question_form_added":
            parts.append(
                "原句不是疑问句，改写句不能改成疑问句（不要加问号或“吗/呢/何时/如何”等疑问词），要保留原句的陈述/请求语气"
            )
        elif code == "输出不是 JSON 对象":
            parts.append("输出不是一个 JSON 对象")
        else:
            parts.append(err)
    return "；".join(parts)
