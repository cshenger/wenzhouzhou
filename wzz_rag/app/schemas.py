"""API 请求/响应与内部数据结构。"""
from __future__ import annotations

from typing import Any

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator


class RewriteRequest(BaseModel):
    """POST /rewrite 请求体。兼容 text / query / input 三种字段名。"""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    text: str = Field(
        ...,
        min_length=1,
        max_length=500,
        validation_alias=AliasChoices("text", "query", "input"),
        description="现代口语中文原句；输入 cyjl 可开始成语接龙",
        examples=["他做事特别认真，一点都不马虎。"],
    )
    session_id: str = Field(
        default="default",
        max_length=64,
        description="会话标识，用于隔离多个并发成语接龙对局（普通改写不使用）",
    )

    @field_validator("text")
    @classmethod
    def _strip_text(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("text 不能为空")
        return v


class Candidate(BaseModel):
    """检索候选（对外返回 word + score，附带来源与简短释义便于排查）。"""

    word: str
    score: float = Field(description="余弦相似度，1 - Chroma cosine distance")
    source: str = "idiom"
    pinyin: str = ""
    explanation: str = ""


class RewriteResponse(BaseModel):
    input: str
    normalized_query: str
    rewritten: str
    idiom: str | None = Field(default=None, description="使用的成语/词语；未使用时为 null")
    used_idiom: bool = False
    reason: str = ""
    candidates: list[Candidate] = Field(default_factory=list)
    fallback: bool = Field(default=False, description="是否走了回退改写路径")
    embedding_fallback: bool = Field(
        default=False,
        description="是否因嵌入失败降级（当前策略不降级，保留字段用于兼容）",
    )
    elapsed_ms: float = 0.0
    # 成语接龙扩展字段（普通改写时保持默认值，不影响原有客户端）
    mode: str = Field(default="rewrite", description="rewrite=普通改写，game=成语接龙")
    game_active: bool = Field(default=False, description="本次响应后成语接龙是否仍在进行")
    game_event: str = Field(default="", description="接龙事件：start/restart/ai_move/user_wrong/ai_give_up/gg/idle")
    suggestions: list[str] = Field(
        default_factory=list,
        description="gg 结束时给出的「最后一轮 AI 成语」可接成语（最多 4 个）",
    )


class GameRequest(BaseModel):
    """POST /game 请求体。"""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    text: str = Field(..., min_length=1, max_length=100, description="cyjl 开局 / 要接的成语 / gg 结束")
    session_id: str = Field(default="default", max_length=64)

    @field_validator("text")
    @classmethod
    def _strip_text(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("text 不能为空")
        return v


class GameResponse(BaseModel):
    """成语接龙单步响应。"""

    session_id: str = "default"
    active: bool = Field(description="本步之后游戏是否仍在进行")
    event: str = Field(
        description="start/restart/ai_move/user_wrong/ai_give_up/gg/idle"
    )
    message: str = Field(description="可直接展示给用户的完整中文提示")
    ai_idiom: str | None = Field(default=None, description="AI 本轮新出的成语（非出牌步为 null）")
    last_ai_idiom: str = Field(default="", description="截至目前 AI 出的最后一个成语")
    pinyin: str = ""
    explanation: str = ""
    expected_char: str = Field(default="", description="用户下一步需要接的末字")
    expected_pinyin: str = Field(default="", description="需要接的末字拼音（带声调）")
    suggestions: list[str] = Field(
        default_factory=list, description="gg 结束时给出的可接成语（最多 4 个）"
    )
    error_code: str = Field(
        default="", description="user_wrong 时的原因：not_idiom/wrong_link/repeated/empty"
    )
    round: int = 0


class HealthResponse(BaseModel):
    status: str = "ok"
    version: str = "2.0.0"
    model: str = ""
    embedding_model: str = ""
    chroma_collection: str = ""
    indexed_count: int = 0
    word_set_size: int = 0
    word_data_enabled: bool = False
    ollama_available: bool = False
    detail: str = ""
    llm_provider: str = "ollama"
    configured: bool = False
    settings_version: int = 1
    index_ready: bool = False
    index_rebuild_required: bool = False


class IndexRecord(BaseModel):
    """build_index 使用的单条入库记录。"""

    id: str
    word: str
    pinyin: str = ""
    explanation: str
    derivation: str = ""
    example: str = ""
    source: str = "idiom"  # idiom | word
    document: str = ""

    def metadata(self) -> dict[str, str]:
        # Chroma metadata 只支持标量，统一存字符串
        return {
            "word": self.word,
            "pinyin": self.pinyin,
            "explanation": self.explanation,
            "derivation": self.derivation,
            "example": self.example,
            "source": self.source,
        }


class LLMRankOutput(BaseModel):
    """精排模型期望输出（校验前）。"""

    idiom: str = "NONE"
    rewritten: str = ""
    reason: str = ""

    @classmethod
    def from_raw(cls, data: dict[str, Any]) -> "LLMRankOutput":
        def _s(key: str) -> str:
            val = data.get(key)
            if val is None:
                return ""
            return str(val).strip()

        return cls(idiom=_s("idiom") or "NONE", rewritten=_s("rewritten"), reason=_s("reason"))
