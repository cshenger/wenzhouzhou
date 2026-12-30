"""成语接龙游戏引擎：纯本地词典 + 拼音索引，不依赖 Ollama / Embedding。

规则：
1. 输入「cyjl」开局（对局中再次输入视为重新开局）；AI 先出一个常用四字成语。
2. 用户接一个成语：首字与上一轮 AI 成语末字「同字」或「同音（拼音字母相同、声调不限）」即可；
   成语必须在词库中且本局未出现过。接不上时提示原因并让用户继续输入。
3. AI 在用户接上后继续接；若词库中已无可接的新成语，AI 认输并结束游戏。
4. 输入「gg」表示认输/不想玩了：结束游戏，并给出「最后一轮 AI 出的成语」可以接的 4 个成语。
"""
from __future__ import annotations

import gzip
import json
import random
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from loguru import logger

from app.documents import clip_text, clean_text, is_variant_explanation
from app.schemas import GameResponse

START_COMMAND = "cyjl"
QUIT_COMMAND = "gg"
DEFAULT_SESSION_ID = "default"
# 对局闲置超时（秒）：超过后视为已结束，避免长期占用内存
SESSION_TTL_SECONDS = 30 * 60
MAX_SESSIONS = 1000

# 去声调时把 ü 系列映射成 v，避免 NFD 分解后 ü 与 u 混淆（如 绿 lǜ 与 路 lù 不能算同音）
_V_UMLAUT_TRANS = str.maketrans(
    {"ü": "v", "ǘ": "v", "ǚ": "v", "ǜ": "v", "Ü": "v", "Ǘ": "v", "Ǚ": "v", "Ǜ": "v"}
)
_STRIP_CHARS = " \t\r\n　「」『』“”\"'`《》【】[]()（）,，.。!！?？、;；:："


def normalize_syllable(syllable: str) -> str:
    """把带声调拼音转成无声调字母串（ü 记作 v），用于同音判定。"""
    s = (syllable or "").strip().lower().translate(_V_UMLAUT_TRANS)
    return "".join(
        ch for ch in unicodedata.normalize("NFD", s) if not unicodedata.combining(ch)
    )


def clean_guess(text: Any) -> str:
    """去掉用户输入首尾空白、引号与标点，保留成语主体。"""
    return str(text or "").strip().strip(_STRIP_CHARS)


def _is_hanzi_word(word: str) -> bool:
    return bool(word) and all("一" <= ch <= "鿿" for ch in word)


def read_chain_json(path: str | Path) -> Any:
    """读取接龙词库；支持 .gz 压缩文件与普通 .json。"""
    p = Path(path)
    opener = gzip.open if p.suffix == ".gz" else open
    with opener(p, "rt", encoding="utf-8") as f:
        return json.load(f)


def parse_chain_records(raw: Any) -> list[dict[str, Any]]:
    """从原始 idiom.json 或精简接龙词库提取接龙所需字段并去重。

    精简词库只保留 word / pinyin / explanation / has_example，不依赖外部数据源；
    同时兼容原始 idiom.json 数据中用 example 判断是否有例句的格式。
    """
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        word = clean_text(item.get("word"))
        pinyin = clean_text(item.get("pinyin"))
        syllables_raw = tuple(pinyin.split())
        explanation = clean_text(item.get("explanation"))
        if not word or not _is_hanzi_word(word) or len(word) < 3:
            continue
        # 要求拼音音节数与字数一致，确保首末字拼音准确
        if len(syllables_raw) != len(word):
            continue
        if word in seen:
            continue
        if any(not normalize_syllable(s) for s in syllables_raw):
            continue
        if "has_example" in item:
            has_example = bool(item["has_example"])
        else:
            example = clean_text(item.get("example"))
            has_example = example not in ("", "无")
        seen.add(word)
        records.append(
            {
                "word": word,
                "pinyin": pinyin,
                "explanation": explanation,
                "has_example": has_example,
            }
        )
    return records


@dataclass(frozen=True)
class ChainEntry:
    word: str
    pinyin: str
    raw_syllables: tuple[str, ...]
    syllables: tuple[str, ...]
    explanation: str
    has_example: bool
    is_variant: bool

    @property
    def first_char(self) -> str:
        return self.word[0]

    @property
    def last_char(self) -> str:
        return self.word[-1]

    @property
    def first_syl(self) -> str:
        return self.syllables[0]

    @property
    def last_syl(self) -> str:
        return self.syllables[-1]

    @property
    def last_syl_raw(self) -> str:
        return self.raw_syllables[-1]

    @property
    def first_syl_raw(self) -> str:
        return self.raw_syllables[0]

    @property
    def is_standard_four(self) -> bool:
        return len(self.word) == 4 and not self.is_variant


@dataclass
class _Session:
    active: bool = False
    used: set[str] = field(default_factory=set)
    last_ai_idiom: str = ""
    round: int = 0  # 用户成功接上的次数
    updated_at: float = field(default_factory=time.time)


class IdiomChainGame:
    """成语接龙对局管理器（线程安全，支持多 session_id 并发对局）。"""

    def __init__(
        self,
        idiom_path: str | Path,
        *,
        rng: random.Random | None = None,
        session_ttl: float = SESSION_TTL_SECONDS,
    ) -> None:
        self.idiom_path = Path(idiom_path)
        self.rng = rng or random.Random()
        self.session_ttl = session_ttl
        self._lock = threading.RLock()
        self._sessions: dict[str, _Session] = {}
        self._next_cache: dict[tuple[str, str], list[str]] = {}

        self.entries: dict[str, ChainEntry] = {}
        self.by_first_syl: dict[str, list[str]] = {}
        self.by_first_char: dict[str, list[str]] = {}
        self._load()

    # ------------------------------------------------------------------ 词库加载与索引
    def _load(self) -> None:
        for item in parse_chain_records(read_chain_json(self.idiom_path)):
            word = item["word"]
            syllables_raw = tuple(item["pinyin"].split())
            syllables = tuple(normalize_syllable(s) for s in syllables_raw)
            explanation = item["explanation"]
            entry = ChainEntry(
                word=word,
                pinyin=item["pinyin"],
                raw_syllables=syllables_raw,
                syllables=syllables,
                explanation=explanation,
                has_example=item["has_example"],
                is_variant=is_variant_explanation(explanation),
            )
            self.entries[word] = entry
            self.by_first_syl.setdefault(entry.first_syl, []).append(word)
            self.by_first_char.setdefault(entry.first_char, []).append(word)
        logger.info(
            "成语接龙词库加载完成：{} 个可用成语（文件 {}）",
            len(self.entries),
            self.idiom_path,
        )

    def _matching_words(self, last_char: str, last_syl: str) -> list[str]:
        """所有能接在 (last_char, last_syl) 后面的成语（首字同字或首音节同音），带缓存。"""
        key = (last_char, last_syl)
        cached = self._next_cache.get(key)
        if cached is not None:
            return cached
        seen: set[str] = set()
        out: list[str] = []
        for w in self.by_first_char.get(last_char, []) + self.by_first_syl.get(last_syl, []):
            if w not in seen:
                seen.add(w)
                out.append(w)
        self._next_cache[key] = out
        return out

    def _preferred_pool(self, words: Iterable[str], exclude: set[str]) -> list[str]:
        """过滤已用词并分层优先：常用标准四字（非异形+有例句）> 非异形 > 全部。"""
        tier1: list[str] = []
        tier2: list[str] = []
        tier3: list[str] = []
        for w in words:
            if w in exclude:
                continue
            e = self.entries[w]
            if e.is_standard_four and e.has_example:
                tier1.append(w)
            elif e.is_standard_four:
                tier2.append(w)
            else:
                tier3.append(w)
        return tier1 or tier2 or tier3

    def _pick_ai_word(self, last_char: str, last_syl: str, used: set[str]) -> str | None:
        """AI 选一个成语：优先常用词，并尽量不挑死胡同尾音（后面至少还有几个可接词）。"""
        pool = self._preferred_pool(
            self._matching_words(last_char, last_syl), used
        )
        if not pool:
            return None
        open_pool = [
            w
            for w in pool
            if self._has_outgoing(self.entries[w], used, min_next=6)
        ]
        choices = open_pool or pool
        return self.rng.choice(choices)

    def _has_outgoing(self, entry: ChainEntry, used: set[str], min_next: int) -> bool:
        count = 0
        for w in self._matching_words(entry.last_char, entry.last_syl):
            if w not in used and w != entry.word:
                count += 1
                if count >= min_next:
                    return True
        return False

    def _suggestions_for(self, word: str, used: set[str], limit: int = 4) -> list[str]:
        """找出能接在指定成语后面的最多 limit 个成语（优先本局未用过的常用词）。"""
        e = self.entries[word]
        all_next = [w for w in self._matching_words(e.last_char, e.last_syl) if w != word]
        unused_preferred = self._preferred_pool(all_next, used)
        preferred_set = set(unused_preferred)
        unused_rest = [w for w in all_next if w not in used and w not in preferred_set]

        picked: list[str] = []
        for bucket in (unused_preferred, unused_rest, all_next):
            if len(picked) >= limit:
                break
            # 同层内打乱，避免每次提示都固定是前四个字
            candidates = [w for w in bucket if w not in picked]
            self.rng.shuffle(candidates)
            for w in candidates:
                if w not in picked:
                    picked.append(w)
                    if len(picked) >= limit:
                        break
        return picked

    # ------------------------------------------------------------------ 会话管理
    def _prune_locked(self) -> None:
        now = time.time()
        expired = [
            sid
            for sid, s in self._sessions.items()
            if not s.active or (now - s.updated_at) > self.session_ttl
        ]
        for sid in expired:
            del self._sessions[sid]
        if len(self._sessions) > MAX_SESSIONS:
            oldest = sorted(self._sessions.items(), key=lambda kv: kv[1].updated_at)
            for sid, _ in oldest[: len(self._sessions) - MAX_SESSIONS]:
                if not self._sessions[sid].active:
                    del self._sessions[sid]

    def is_active(self, session_id: str = DEFAULT_SESSION_ID) -> bool:
        with self._lock:
            s = self._sessions.get(session_id or DEFAULT_SESSION_ID)
            if s is None or not s.active:
                return False
            if time.time() - s.updated_at > self.session_ttl:
                del self._sessions[session_id or DEFAULT_SESSION_ID]
                return False
            return True

    def active_session_count(self) -> int:
        with self._lock:
            return sum(1 for s in self._sessions.values() if s.active)

    # ------------------------------------------------------------------ 主入口
    def play(self, text: str, session_id: str = DEFAULT_SESSION_ID) -> GameResponse:
        sid = (session_id or DEFAULT_SESSION_ID).strip() or DEFAULT_SESSION_ID
        raw = clean_guess(text)
        cmd = raw.lower()

        with self._lock:
            self._prune_locked()
            session = self._sessions.get(sid)
            if session is None:
                session = _Session()
                self._sessions[sid] = session
            session.updated_at = time.time()

            if cmd == START_COMMAND:
                return self._start_locked(session, sid, restart=session.active)

            if not session.active:
                if cmd == QUIT_COMMAND:
                    return GameResponse(
                        session_id=sid,
                        active=False,
                        event="idle",
                        message="当前没有正在进行的成语接龙，输入「cyjl」即可开局。",
                    )
                return GameResponse(
                    session_id=sid,
                    active=False,
                    event="idle",
                    message="当前不在成语接龙对局中。输入「cyjl」开始游戏，或直接输入中文句子进行文雅改写。",
                )

            if cmd == QUIT_COMMAND:
                return self._quit_locked(session, sid)

            return self._step_locked(session, sid, raw)

    # ------------------------------------------------------------------ 各分支逻辑
    def _start_locked(self, session: _Session, sid: str, restart: bool) -> GameResponse:
        # 开局候选：优先常用标准四字且结尾拼音不太冷门（小词库不满足冷门过滤时退化为常用四字）
        preferred = self._preferred_pool(self.entries.keys(), set())
        openers = [
            w for w in preferred
            if len(self._matching_words(self.entries[w].last_char, self.entries[w].last_syl)) >= 20
        ]
        word = self.rng.choice(openers or preferred or list(self.entries.keys()))
        e = self.entries[word]

        session.active = True
        session.used = {word}
        session.last_ai_idiom = word
        session.round = 0
        session.updated_at = time.time()

        prefix = "已重新开局！" if restart else "成语接龙开始！"
        message = (
            f"{prefix}AI 先出：{e.word}（{e.pinyin}）\n"
            f"请接末字「{e.last_char}」（{e.last_syl_raw}）——下一个成语首字与它同字或同音（声调不限）即可。"
            f"输入 gg 认输/结束并查看可接成语。"
        )
        return GameResponse(
            session_id=sid,
            active=True,
            event="restart" if restart else "start",
            message=message,
            ai_idiom=e.word,
            last_ai_idiom=e.word,
            pinyin=e.pinyin,
            explanation=clip_text(e.explanation, 50),
            expected_char=e.last_char,
            expected_pinyin=e.last_syl_raw,
            round=0,
        )

    def _quit_locked(self, session: _Session, sid: str) -> GameResponse:
        last_ai = session.last_ai_idiom
        suggestions = self._suggestions_for(last_ai, session.used, limit=4) if last_ai else []

        session.active = False
        session.updated_at = time.time()

        if suggestions:
            numbered = "\n".join(f"{i}. {w}" for i, w in enumerate(suggestions, 1))
            message = (
                f"游戏结束（你输入了 gg，本局认输/退出）。\n"
                f"最后一轮 AI 出的成语是「{last_ai}」，它可以接这 {len(suggestions)} 个成语：\n"
                f"{numbered}"
            )
        else:
            message = (
                f"游戏结束（你输入了 gg，本局认输/退出）。\n"
                f"最后一轮 AI 出的成语「{last_ai}」在词典里也没有其他可接的成语了，这局不怪你！"
            )

        return GameResponse(
            session_id=sid,
            active=False,
            event="gg",
            message=message,
            ai_idiom=None,
            last_ai_idiom=last_ai,
            pinyin=self.entries[last_ai].pinyin if last_ai in self.entries else "",
            suggestions=suggestions,
            round=session.round,
        )

    def _step_locked(self, session: _Session, sid: str, guess_raw: str) -> GameResponse:
        last_ai = session.last_ai_idiom
        prev = self.entries[last_ai]

        def wrong(message: str, code: str) -> GameResponse:
            session.updated_at = time.time()
            return GameResponse(
                session_id=sid,
                active=True,
                event="user_wrong",
                message=message,
                ai_idiom=None,
                last_ai_idiom=last_ai,
                pinyin=prev.pinyin,
                expected_char=prev.last_char,
                expected_pinyin=prev.last_syl_raw,
                error_code=code,
                round=session.round,
            )

        if not guess_raw:
            return wrong(
                f"输入为空哦，请输入能接「{prev.last_char}」（{prev.last_syl_raw}）的成语。",
                "empty",
            )

        entry = self.entries.get(guess_raw)
        if entry is None:
            return wrong(
                f"「{guess_raw}」不在成语词库里（需为词典收录的完整成语），不算哦。\n"
                f"请继续接「{prev.word}」的末字「{prev.last_char}」（{prev.last_syl_raw}），输入 gg 认输/结束。",
                "not_idiom",
            )

        if guess_raw in session.used:
            return wrong(
                f"「{guess_raw}」本局已经出过了，不能重复用，换一个吧。\n"
                f"请接末字「{prev.last_char}」（{prev.last_syl_raw}），输入 gg 认输/结束。",
                "repeated",
            )

        if entry.first_char != prev.last_char and entry.first_syl != prev.last_syl:
            return wrong(
                f"接不上哦：「{prev.word}」的末字是「{prev.last_char}」（{prev.last_syl_raw}），"
                f"而「{entry.word}」的首字是「{entry.first_char}」（{entry.first_syl_raw}），既不同字也不同音。\n"
                f"请继续输入能接上的成语，输入 gg 认输/结束并查看提示。",
                "wrong_link",
            )

        # 用户接上了
        session.used.add(guess_raw)
        session.round += 1
        session.updated_at = time.time()

        ai_word = self._pick_ai_word(entry.last_char, entry.last_syl, session.used)
        if ai_word is None:
            # AI 也接不上了，认输
            session.active = False
            return GameResponse(
                session_id=sid,
                active=False,
                event="ai_give_up",
                message=(
                    f"你接的「{guess_raw}」太厉害了！AI 翻遍词库也找不到能接「{entry.last_char}」（{entry.last_syl_raw}）的新成语，"
                    f"这局 AI 认输，游戏结束！你赢了。\n"
                    f"想再来一局输入「cyjl」即可。"
                ),
                ai_idiom=None,
                last_ai_idiom=last_ai,
                pinyin=prev.pinyin,
                round=session.round,
            )

        ai_entry = self.entries[ai_word]
        session.used.add(ai_word)
        session.last_ai_idiom = ai_word
        message = (
            f"接上了！你出「{guess_raw}」，AI 接：{ai_entry.word}（{ai_entry.pinyin}）\n"
            f"请接末字「{ai_entry.last_char}」（{ai_entry.last_syl_raw}）——同字或同音（声调不限）即可。"
            f"输入 gg 认输/结束并查看提示。"
        )
        return GameResponse(
            session_id=sid,
            active=True,
            event="ai_move",
            message=message,
            ai_idiom=ai_entry.word,
            last_ai_idiom=ai_entry.word,
            pinyin=ai_entry.pinyin,
            explanation=clip_text(ai_entry.explanation, 50),
            expected_char=ai_entry.last_char,
            expected_pinyin=ai_entry.last_syl_raw,
            round=session.round,
        )
