"""配置加载：默认值 < config.yaml < .env < 环境变量。

所有模型名、路径、API Key、Top-K、超时均从这里注入，业务代码不得硬编码。
"""
from __future__ import annotations

import getpass
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import yaml
from dotenv import dotenv_values
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field, field_validator

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseModel):
    """全局配置。字段名小写，对应环境变量为大写同名。"""

    # repr=False：避免任何日志/异常信息意外打印出 API Key
    model_config = ConfigDict(repr=False, extra="ignore")

    # ---------- 数据（前两项仅供 build_index 离线建索引；服务运行与接龙均不读取） ----------
    idiom_data_path: Path = Path("../chinese-idiom/data/idiom_merged.json")
    word_data_path: Path = Path("../chinese-xinhua/data/word.json")
    # word.json 是单字字典（16000+ 单字，释义很长），对成语改写增益有限，默认不建索引
    use_word_data: bool = False
    # 成语接龙自包含词库（随机库提交，由 scripts/build_chain_data.py 离线一次性导出）
    idiom_chain_data_path: Path = Path("./data/idiom_chain.json.gz")

    # ---------- Embedding（默认本地 Ollama，可切回 SiliconFlow） ----------
    embed_provider: str = "ollama"  # ollama | siliconflow
    ollama_embed_model: str = "quentinz/bge-large-zh-v1.5"
    ollama_embed_url: str = ""  # 留空则使用 {ollama_base_url}/api/embed
    siliconflow_api_key: str = Field(default="", repr=False)  # 不进 repr/日志
    siliconflow_embed_url: str = "https://api.siliconflow.cn/v1/embeddings"
    siliconflow_embed_model: str = "BAAI/bge-large-zh-v1.5"
    embed_dimension: int = Field(default=1024, ge=1)
    embed_batch_size: int = Field(default=32, ge=1, le=32)
    embed_timeout: float = Field(default=10.0, gt=0)
    embed_max_retries: int = Field(default=2, ge=0, le=5)
    embed_backoff_base: float = Field(default=0.5, ge=0)
    # BGE 最大 512 token，中文近似 1 字 1 token，留余量做头部截断
    embed_max_input_chars: int = Field(default=480, ge=16)

    # ---------- Chroma ----------
    chroma_persist_dir: Path = Path("./chroma_db")
    chroma_collection: str = "idiom_rewrite"

    # ---------- Ollama ----------
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "openbmb/minicpm5-2b"
    ollama_timeout: float = Field(default=60.0, gt=0)
    ollama_num_ctx: int = Field(default=4096, ge=512)
    ollama_think_rewrite: bool = False
    ollama_think_normalize: bool = False
    ollama_format_json: bool = True
    ollama_max_tokens_normalize: int = Field(default=64, ge=8)
    ollama_max_tokens_select: int = Field(default=48, ge=8)
    # 正常改写输出约 25~35 token；给 160 足够，同时限制异常长输出（CPU 上约 70ms/token，512 会拖出 30s+ 长尾）
    ollama_max_tokens_rewrite: int = Field(default=160, ge=32)
    ollama_max_tokens_fallback: int = Field(default=128, ge=32)
    # 模型驻留时长（Ollama 默认 5m；间隔使用会重新加载模型，约 1.7s）
    ollama_keep_alive: str = "30m"
    # 开启思考模式时额外追加给 num_predict 的思考 token 预算，避免思考耗尽额度导致正文为空
    ollama_thinking_budget: int = Field(default=1024, ge=0, le=32768)
    # 随机种子：默认 42 保证可复现；-1 表示不固定种子（每次随机）
    ollama_seed: int = Field(default=42, ge=-1, le=2147483647)

    # ---------- 检索 ----------
    top_k: int = Field(default=10, ge=1, le=100)
    max_candidates: int = Field(default=15, ge=1, le=50)

    # ---------- 生成模型提供方与 OpenAI 兼容 API ----------
    llm_provider: str = Field(default="ollama")  # ollama | openai
    # 采样温度（Ollama 与 OpenAI 兼容接口共用）：0 最稳定，调大更发散但可能选词漂移
    llm_temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    openai_base_url: str = Field(default="")
    openai_api_key: str = Field(default="", repr=False)
    openai_model: str = Field(default="")
    openai_timeout: float = Field(default=60.0, gt=0)
    # OpenAI 兼容推理强度（reasoning_effort）：空=服务端默认 / low / medium / high
    openai_reasoning_effort: str = Field(default="")

    # ---------- 输入法行为与服务端口（用户设置页可改，存 %LOCALAPPDATA%\wzz_rag\settings.json） ----------
    server_port: int = Field(default=8765, ge=1024, le=65535)
    translate_enabled: bool = Field(default=True)
    hotkey_toggle: str = Field(default="Ctrl+Shift+W", max_length=64)
    hotkey_game: str = Field(default="Ctrl+Shift+G", max_length=64)
    hotkey_settings: str = Field(default="Ctrl+Shift+S", max_length=64)
    rewrite_timeout_ms: int = Field(default=6000, ge=3000, le=15000)
    loading_style: str = Field(default="文绉绉 ⠋", max_length=64)
    allow_selected_text_replace: bool = Field(default=False)

    # ---------- 校验 / 日志 ----------
    word_set_path: Path = Path("./index/word_set.json")
    log_level: str = "INFO"

    @field_validator("llm_provider")
    @classmethod
    def _valid_provider(cls, v: str) -> str:
        v = (v or "ollama").strip().lower()
        if v not in {"ollama", "openai"}:
            raise ValueError("llm_provider 只能是 ollama 或 openai")
        return v

    @field_validator("embed_provider")
    @classmethod
    def _valid_embed_provider(cls, v: str) -> str:
        v = (v or "ollama").strip().lower()
        if v not in {"ollama", "siliconflow"}:
            raise ValueError("embed_provider 只能是 ollama 或 siliconflow")
        return v

    @field_validator("openai_reasoning_effort")
    @classmethod
    def _valid_reasoning_effort(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in {"", "low", "medium", "high"}:
            raise ValueError("openai_reasoning_effort 只能是空、low、medium 或 high")
        return v

    @field_validator("log_level")
    @classmethod
    def _upper_log_level(cls, v: str) -> str:
        v = (v or "INFO").upper()
        if v not in {"TRACE", "DEBUG", "INFO", "SUCCESS", "WARNING", "ERROR", "CRITICAL"}:
            return "INFO"
        return v

    @field_validator(
        "idiom_data_path",
        "word_data_path",
        "idiom_chain_data_path",
        "chroma_persist_dir",
        "word_set_path",
        mode="before",
    )
    @classmethod
    def _to_path(cls, v: Any) -> Any:
        if isinstance(v, str):
            return Path(v)
        return v

    # ----- 路径解析 -----
    def resolved(self, path: Path) -> Path:
        """相对路径一律相对项目根目录（wzz_rag/）解析，而不是当前工作目录。"""
        p = Path(path).expanduser()
        if p.is_absolute():
            return p
        return (PROJECT_ROOT / p).resolve()

    @property
    def idiom_path_abs(self) -> Path:
        return self.resolved(self.idiom_data_path)

    @property
    def word_path_abs(self) -> Path:
        return self.resolved(self.word_data_path)

    @property
    def idiom_chain_path_abs(self) -> Path:
        return self.resolved(self.idiom_chain_data_path)

    @property
    def chroma_dir_abs(self) -> Path:
        return self.resolved(self.chroma_persist_dir)

    @property
    def word_set_abs(self) -> Path:
        return self.resolved(self.word_set_path)

    # ----- 当前生效的 Embedding 参数 -----
    @property
    def effective_embed_model(self) -> str:
        return self.ollama_embed_model if self.embed_provider == "ollama" else self.siliconflow_embed_model

    @property
    def effective_embed_url(self) -> str:
        if self.embed_provider == "ollama":
            custom = (self.ollama_embed_url or "").strip()
            if custom:
                return custom
            return f"{self.ollama_base_url.rstrip('/')}/api/embed"
        return self.siliconflow_embed_url

    def embedding_configured(self) -> bool:
        """当前 Embedding 提供方是否具备运行条件（本地 Ollama 无需 API Key）。"""
        if self.embed_provider == "ollama":
            return bool(self.effective_embed_url and self.effective_embed_model.strip())
        return bool(self.siliconflow_api_key.strip() and self.effective_embed_url)

    def masked_dict(self) -> dict[str, Any]:
        """可安全打印的配置摘要（Key 只显示是否已配置）。"""
        data = self.model_dump(mode="json")
        data["siliconflow_api_key"] = "***已配置***" if self.siliconflow_api_key else "***未配置***"
        data["openai_api_key"] = "***已配置***" if self.openai_api_key else "***未配置***"
        return data


# 环境变量名 -> 字段名（与 .env 示例保持一致，字段名大写即变量名）
ENV_KEYS = [name.upper() for name in Settings.model_fields]


def _parse_bool(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low in {"1", "true", "yes", "on"}:
            return True
        if low in {"0", "false", "no", "off", ""}:
            return False
    return value


def _coerce_env_values(raw: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    bool_fields = {k for k, f in Settings.model_fields.items() if f.annotation is bool}
    for key, value in raw.items():
        if value is None:
            continue
        field = key.lower()
        if field in bool_fields:
            value = _parse_bool(value)
        out[field] = value
    return out


def load_settings(
    env_file: str | os.PathLike[str] | None = None,
    config_file: str | os.PathLike[str] | None = None,
) -> Settings:
    """按 默认值 -> config.yaml -> .env -> 进程环境变量 的顺序合并配置。

    Args:
        env_file: .env 路径，默认项目根目录下 .env
        config_file: config.yaml 路径，默认项目根目录下 config.yaml（存在才加载）
    """
    merged: dict[str, Any] = {}

    cfg_path = Path(config_file) if config_file else PROJECT_ROOT / "config.yaml"
    if cfg_path.is_file():
        loaded = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        if isinstance(loaded, dict):
            merged.update({str(k).lower(): v for k, v in loaded.items() if v is not None})

    env_path = Path(env_file) if env_file else PROJECT_ROOT / ".env"
    if env_path.is_file():
        env_values = dotenv_values(env_path)
        merged.update(
            _coerce_env_values(
                {k: v for k, v in env_values.items() if k.upper() in ENV_KEYS}
            )
        )

    # 进程环境变量优先级较高（仅低于用户设置文件）
    proc_env = {k: os.environ[k] for k in ENV_KEYS if k in os.environ}
    merged.update(_coerce_env_values(proc_env))

    # 用户级运行时设置（设置页保存）：优先级最高，不覆盖项目 .env 模板
    user_overrides = load_user_settings()
    merged.update(user_overrides)

    return Settings(**merged)


# ---------------------------------------------------------------------- 用户级设置文件

SETTINGS_VERSION = 1


def user_config_dir() -> Path:
    """用户配置目录：优先 WZZ_USER_CONFIG_DIR（测试用），否则 %LOCALAPPDATA%\\wzz_rag。

    兼容旧版本：如果新目录还没有 settings.json，但旧目录 %LOCALAPPDATA%\\wzz_ime 有，
    首次读取时自动复制迁移一份到新目录。
    """
    custom = os.environ.get("WZZ_USER_CONFIG_DIR", "").strip()
    if custom:
        return Path(custom)
    base = os.environ.get("LOCALAPPDATA", "").strip()
    root = Path(base) if base else (Path.home() / "AppData" / "Local")
    target = root / "wzz_rag"
    legacy = root / "wzz_ime"
    if not (target / "settings.json").is_file() and (legacy / "settings.json").is_file():
        try:
            target.mkdir(parents=True, exist_ok=True)
            shutil.copy2(legacy / "settings.json", target / "settings.json")
        except OSError:
            return legacy
    return target


def user_settings_path() -> Path:
    return user_config_dir() / "settings.json"


def _clean_user_raw(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    for k, v in raw.items():
        field = k.lower()
        if field in Settings.model_fields and v is not None:
            out[field] = v
    return _coerce_env_values(out)


def load_user_settings(path: Path | None = None) -> dict[str, Any]:
    """读取用户设置文件中的字段覆盖项；文件不存在或损坏时安全返回空字典。"""
    p = Path(path) if path else user_settings_path()
    if not p.is_file():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("用户设置文件读取失败或格式损坏，已忽略：{}", p)
        return {}
    return _clean_user_raw(raw)


def load_user_meta(path: Path | None = None) -> dict[str, Any]:
    """读取用户设置文件中的元信息（如 settings_version、index_rebuild_required）。"""
    p = Path(path) if path else user_settings_path()
    if not p.is_file():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    meta = raw.get("_meta")
    return dict(meta) if isinstance(meta, dict) else {}


def restrict_file_acl(path: Path) -> None:
    """尽量把配置文件 ACL 收紧为仅当前用户可读写；失败仅告警不抛异常。"""
    try:
        if os.name == "nt":
            user = os.environ.get("USERNAME") or getpass.getuser()
            subprocess.run(
                ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(F)"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
            )
        else:  # pragma: no cover - 非 Windows 环境
            os.chmod(path, 0o600)
    except Exception as exc:  # pragma: no cover
        logger.warning("设置文件 ACL 设置失败（不影响功能）：{}", type(exc).__name__)


def atomic_write_user_settings(
    fields: dict[str, Any], meta: dict[str, Any] | None = None, path: Path | None = None
) -> Path:
    """原子写入用户设置（临时文件 + os.replace），保留 _meta 元信息。"""
    target = Path(path) if path else user_settings_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {k: v for k, v in fields.items() if k in Settings.model_fields}
    merged_meta: dict[str, Any] = {
        "settings_version": SETTINGS_VERSION,
        "index_rebuild_required": False,
    }
    merged_meta.update(load_user_meta(target))
    merged_meta.update(meta or {})

    fd, tmp_name = tempfile.mkstemp(prefix=".settings_", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        restrict_file_acl(Path(tmp_name))
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


def mask_secret(secret: str) -> str:
    """Key 脱敏：sk-****abcd 形式，绝不返回完整明文。"""
    s = (secret or "").strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "****"
    return f"{s[:3]}****{s[-4:]}"


def setup_logging(level: str = "INFO") -> None:
    """初始化 loguru 日志（只输出到 stderr，不落盘，避免意外留存敏感信息）。"""
    logger.remove()
    logger.add(
        sys.stderr,
        level=level.upper(),
        format=(
            "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
            "<level>{level: <7}</level> | "
            "<cyan>{name}:{function}:{line}</cyan> - <level>{message}</level>"
        ),
        backtrace=False,
        diagnose=False,
    )


def log_safe_settings(settings: Settings) -> None:
    """启动时打印脱敏后的配置摘要。"""
    summary = settings.masked_dict()
    for k, v in summary.items():
        logger.debug("config {}={}", k, v)
