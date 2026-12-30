"""FastAPI 入口：/rewrite、/game、/health、/config、/config/verify、/settings。"""
from __future__ import annotations

import json
import os
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from loguru import logger

from app import __version__
from app.config import (
    PROJECT_ROOT,
    Settings,
    atomic_write_user_settings,
    load_settings,
    load_user_meta,
    load_user_settings,
    log_safe_settings,
    setup_logging,
    user_config_dir,
)
from app.embedding import EmbeddingError
from app.idiom_chain import START_COMMAND, IdiomChainGame, clean_guess
from app.llm import LLMError
from app.pipeline import PipelineNotReady, RewritePipeline
from app.schemas import (
    GameRequest,
    GameResponse,
    HealthResponse,
    RewriteRequest,
    RewriteResponse,
)
from app.settings_page import SETTINGS_HTML
from app.user_config import (
    build_public_config,
    compute_index_rebuild_required,
    list_available_models,
    validate_overrides,
    verify_connections,
)
from app.vector_store import VectorStoreError

# 影响 Pipeline 构建的字段：只有这些字段变更时才需要重建 LLM / Embedding / Pipeline
PIPELINE_FIELDS = {
    "llm_provider",
    "ollama_base_url",
    "ollama_model",
    "ollama_timeout",
    "ollama_num_ctx",
    "ollama_keep_alive",
    "ollama_format_json",
    "ollama_think_normalize",
    "ollama_think_rewrite",
    "ollama_thinking_budget",
    "ollama_seed",
    "ollama_max_tokens_normalize",
    "ollama_max_tokens_select",
    "ollama_max_tokens_rewrite",
    "ollama_max_tokens_fallback",
    "llm_temperature",
    "openai_base_url",
    "openai_api_key",
    "openai_model",
    "openai_timeout",
    "openai_reasoning_effort",
    "embed_provider",
    "ollama_embed_model",
    "ollama_embed_url",
    "siliconflow_api_key",
    "siliconflow_embed_url",
    "siliconflow_embed_model",
    "embed_dimension",
    "embed_batch_size",
    "embed_timeout",
    "embed_max_retries",
    "embed_backoff_base",
    "embed_max_input_chars",
}


def create_app(
    settings: Settings | None = None,
    pipeline_factory: Callable[[Settings], Any] | None = None,
    game_factory: Callable[[Settings], Any] | None = None,
) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        cur_settings = app.state.settings
        setup_logging(cur_settings.log_level)
        log_safe_settings(cur_settings)
        factory = app.state.pipeline_factory
        try:
            app.state.pipeline = factory(cur_settings)
            app.state.init_error = ""
            logger.info("服务启动完成，模型={}（提供方 {}）", cur_settings.ollama_model, cur_settings.llm_provider)
        except Exception as exc:  # 索引未构建/Key 未配置等：仍启动，便于 /health 暴露问题与在线改配置
            app.state.pipeline = None
            app.state.init_error = str(exc)
            logger.error("Pipeline 初始化失败：{}", exc)
        try:
            yield
        finally:
            pipeline = getattr(app.state, "pipeline", None)
            close = getattr(pipeline, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # pragma: no cover
                    pass

    app = FastAPI(
        title="口语→文雅表达 RAG 改写服务",
        description="从本地成语向量库检索候选，由本地 MiniCPM5-2B 选出最贴合的表达并改写成文雅说法。",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.settings = settings
    # 若调用方显式传入了 settings（如测试注入 tmp 路径/自定义对象），记录相对 load_settings() 的差异字段，
    # 使后续 PUT /config 重载文件配置时不丢失这些注入项；默认 uvicorn 启动（settings=None）时为空。
    injected_base: dict[str, Any] = {}
    if settings is not None:
        try:
            defaults_now = load_settings().model_dump()
            cur_dump = settings.model_dump()
            injected_base = {k: v for k, v in cur_dump.items() if defaults_now.get(k) != v}
        except Exception:  # pragma: no cover
            injected_base = {}
    app.state.injected_base = injected_base

    def _reload_effective_settings(overrides: dict[str, Any]) -> Settings:
        reloaded = load_settings().model_dump()
        for k, v in app.state.injected_base.items():
            if k not in overrides:
                reloaded[k] = v
        reloaded.update(overrides)
        return Settings(**reloaded)

    app.state.reload_settings = _reload_effective_settings
    app.state.pipeline = None
    app.state.init_error = ""
    app.state.pipeline_factory = pipeline_factory or RewritePipeline.from_settings
    _config_lock = threading.Lock()

    # 成语接龙引擎懒加载：只有用户输入 cyjl 或主动调用 /game 时才读词库；
    # 普通改写与接龙完全隔离，接龙也不依赖 Ollama / Embedding / Chroma 是否就绪。
    _game_lock = threading.Lock()
    game_holder: dict[str, Any] = {"instance": None}

    def _get_game() -> IdiomChainGame:
        inst = game_holder["instance"]
        if inst is not None:
            return inst
        with _game_lock:
            inst = game_holder["instance"]
            if inst is None:
                try:
                    factory = game_factory or (
                        lambda s: IdiomChainGame(s.idiom_chain_path_abs)
                    )
                    inst = factory(app.state.settings)
                except Exception as exc:
                    logger.error("成语接龙词库初始化失败：{}", exc)
                    raise HTTPException(
                        status_code=503, detail=f"成语接龙词库不可用：{exc}"
                    ) from exc
                game_holder["instance"] = inst
                app.state.idiom_chain = inst
        return inst

    def _game_to_rewrite_response(text: str, res: GameResponse, elapsed_ms: float) -> RewriteResponse:
        return RewriteResponse(
            input=text,
            normalized_query="成语接龙",
            rewritten=res.message,
            idiom=res.ai_idiom,
            used_idiom=bool(res.ai_idiom),
            reason=res.explanation or f"成语接龙（{res.event}）",
            candidates=[],
            fallback=False,
            embedding_fallback=False,
            elapsed_ms=elapsed_ms,
            mode="game",
            game_active=res.active,
            game_event=res.event,
            suggestions=res.suggestions,
        )

    # ---------------- 异常映射 ----------------
    @app.exception_handler(EmbeddingError)
    async def _embedding_error(_: Request, exc: EmbeddingError) -> JSONResponse:
        logger.error("Embedding 调用失败：{}", exc)
        return JSONResponse(status_code=502, content={"detail": str(exc), "error": "embedding_error"})

    @app.exception_handler(LLMError)
    async def _llm_error(_: Request, exc: LLMError) -> JSONResponse:
        logger.error("Ollama 调用失败：{}", exc)
        return JSONResponse(status_code=503, content={"detail": str(exc), "error": "llm_error"})

    @app.exception_handler(PipelineNotReady)
    async def _not_ready(_: Request, exc: PipelineNotReady) -> JSONResponse:
        logger.error("服务未就绪：{}", exc)
        return JSONResponse(status_code=503, content={"detail": str(exc), "error": "not_ready"})

    @app.exception_handler(VectorStoreError)
    async def _vector_error(_: Request, exc: VectorStoreError) -> JSONResponse:
        logger.error("向量库异常：{}", exc)
        return JSONResponse(status_code=503, content={"detail": str(exc), "error": "vector_store_error"})

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("未处理异常：{}", type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content={"detail": "服务内部错误，请查看服务端日志", "error": "internal_error"},
        )

    # ---------------- 路由 ----------------
    @app.get("/", include_in_schema=False)
    async def root() -> dict[str, str]:
        return {"service": "wzz-rag", "version": __version__, "docs": "/docs"}

    def _extra_health_flags(pipeline_ready: bool, indexed_count: int = 0) -> dict[str, Any]:
        cur = app.state.settings
        meta = load_user_meta()
        return {
            "llm_provider": cur.llm_provider,
            "configured": cur.embedding_configured(),
            "settings_version": int(meta.get("settings_version", 1)),
            "index_ready": bool(pipeline_ready and indexed_count > 0),
            "index_rebuild_required": compute_index_rebuild_required(cur),
        }

    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        cur = app.state.settings
        pipeline = app.state.pipeline
        if pipeline is None:
            return HealthResponse(
                status="degraded",
                version=__version__,
                model=cur.openai_model if cur.llm_provider == "openai" else cur.ollama_model,
                embedding_model=cur.effective_embed_model,
                chroma_collection=cur.chroma_collection,
                word_data_enabled=cur.use_word_data,
                detail=app.state.init_error or "服务尚未初始化",
                **_extra_health_flags(False),
            )
        try:
            info = pipeline.health()
        except Exception as exc:  # pragma: no cover
            logger.error("健康检查失败：{}", exc)
            info = {"status": "degraded", "detail": f"健康检查失败：{exc}"}
        payload = {
            "version": __version__,
            "model": cur.openai_model if cur.llm_provider == "openai" else cur.ollama_model,
            "embedding_model": cur.effective_embed_model,
            "chroma_collection": cur.chroma_collection,
            "word_data_enabled": cur.use_word_data,
        }
        payload.update(info or {})
        payload.update(_extra_health_flags(True, int(payload.get("indexed_count") or 0)))
        return HealthResponse(**payload)

    @app.post("/rewrite", response_model=RewriteResponse)
    def rewrite(req: RewriteRequest) -> RewriteResponse:
        t0 = time.perf_counter()
        # 成语接龙路由：cyjl 开局，或对局进行中该 session 的所有输入都视为接龙内容（含 gg）。
        # 这样 ask.py / curl / PIME 客户端不需要改协议就能连续对局；gg 后自动恢复普通改写。
        is_start = clean_guess(req.text).lower() == START_COMMAND
        existing_game = game_holder["instance"]
        in_game = existing_game is not None and existing_game.is_active(req.session_id)
        if is_start or in_game:
            game = _get_game()
            res = game.play(req.text, session_id=req.session_id)
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
            logger.info(
                "成语接龙 session={} event={} active={} round={}",
                req.session_id, res.event, res.active, res.round,
            )
            return _game_to_rewrite_response(req.text, res, elapsed_ms)

        pipeline = app.state.pipeline
        if pipeline is None:
            raise PipelineNotReady(app.state.init_error or "服务尚未初始化")
        logger.info("POST /rewrite input_len={}", len(req.text))
        return pipeline.rewrite(req.text)

    @app.post("/game", response_model=GameResponse)
    def game(req: GameRequest) -> GameResponse:
        """成语接龙独立接口（结构化返回，支持自定义 session_id 多局并行）。"""
        instance = _get_game()
        return instance.play(req.text, session_id=req.session_id)

    # ---------------- 运行时配置与设置页 ----------------
    def _tray_conflicts() -> list[str]:
        try:
            p = user_config_dir() / "tray_status.json"
            if p.is_file():
                raw = json.loads(p.read_text(encoding="utf-8"))
                conflicts = raw.get("hotkey_conflicts") if isinstance(raw, dict) else None
                if isinstance(conflicts, list):
                    return [str(c) for c in conflicts][:10]
        except Exception:  # pragma: no cover
            pass
        return []

    def _public_view() -> dict[str, Any]:
        cur = app.state.settings
        pipeline = app.state.pipeline
        indexed = 0
        if pipeline is not None:
            try:
                indexed = int(pipeline.vector_store.count())  # type: ignore[attr-defined]
            except Exception:
                # FakePipeline 等没有 vector_store 时按 pipeline 存活视为索引可用
                indexed = 1 if pipeline is not None else 0
        view = build_public_config(
            cur,
            meta=load_user_meta(),
            pipeline_ready=pipeline is not None,
            init_error=app.state.init_error,
            health_info={"indexed_count": indexed},
        )
        view["hotkey_conflicts"] = _tray_conflicts()
        return view

    def _rebuild_pipeline(cur_settings: Settings) -> tuple[bool, str]:
        factory = app.state.pipeline_factory
        old_pipeline = app.state.pipeline
        try:
            new_pipeline = factory(cur_settings)
        except Exception as exc:
            logger.error("热更新 Pipeline 初始化失败：{}", exc)
            app.state.pipeline = None
            app.state.init_error = str(exc)
            close = getattr(old_pipeline, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # pragma: no cover
                    pass
            return False, str(exc)

        app.state.pipeline = new_pipeline
        app.state.init_error = ""
        close = getattr(old_pipeline, "close", None)
        if callable(close) and old_pipeline is not new_pipeline:
            try:
                close()
            except Exception:  # pragma: no cover
                pass
        return True, ""

    @app.get("/config")
    async def get_config() -> dict[str, Any]:
        return _public_view()

    @app.put("/config")
    async def put_config(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")

        with _config_lock:
            old_settings = app.state.settings
            prev_user_overrides = load_user_settings()

            # 恢复默认：清除行为类覆盖，回到默认本地 Ollama + openbmb/minicpm5-2b；保留已存 Key 不丢配置
            if payload.get("reset_defaults") or payload.get("reset"):
                preserved_keys: dict[str, Any] = {}
                for k in ("siliconflow_api_key", "openai_api_key"):
                    if k in prev_user_overrides:
                        preserved_keys[k] = prev_user_overrides[k]
                new_overrides = {
                    **preserved_keys,
                    "llm_provider": "ollama",
                    "ollama_base_url": "http://localhost:11434",
                    "ollama_model": "openbmb/minicpm5-2b",
                    "embed_provider": "ollama",
                    "ollama_embed_model": "quentinz/bge-large-zh-v1.5",
                    "ollama_embed_url": "",
                    "translate_enabled": True,
                    "rewrite_timeout_ms": 6000,
                    "loading_style": "文绉绉 ⠋",
                    "allow_selected_text_replace": False,
                }
                try:
                    atomic_write_user_settings(
                        new_overrides,
                        meta={"settings_version": int(load_user_meta().get("settings_version", 1)) + 1, "index_rebuild_required": False},
                    )
                    new_settings = app.state.reload_settings(new_overrides)
                except Exception as exc:
                    raise HTTPException(status_code=400, detail=f"恢复默认失败：{exc}") from exc
                app.state.settings = new_settings
                ready, msg = _rebuild_pipeline(new_settings)
                view = _public_view()
                view.update({"saved": True, "pipeline_ready": ready, "detail": msg or "已恢复默认设置"})
                return view

            try:
                cleaned, meta_update = validate_overrides(payload, prev_user_overrides)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            merged_overrides = dict(prev_user_overrides)
            merged_overrides.update(cleaned)

            # 检测当前生效的 Embedding 模型或维度是否变更
            old_model = old_settings.effective_embed_model
            old_dim = old_settings.embed_dimension
            cand = old_settings.model_dump()
            cand.update(merged_overrides)
            cand_provider = cand.get("embed_provider", "ollama")
            cand_model = (
                cand.get("ollama_embed_model")
                if cand_provider == "ollama"
                else cand.get("siliconflow_embed_model")
            )
            model_changed = (cand_model != old_model) or (int(cand.get("embed_dimension", old_dim)) != old_dim)
            if model_changed:
                meta_update["index_rebuild_required"] = True
            elif "index_rebuild_required" in payload and isinstance(payload["index_rebuild_required"], bool):
                meta_update["index_rebuild_required"] = payload["index_rebuild_required"]

            prev_meta = load_user_meta()
            meta_update.setdefault("settings_version", int(prev_meta.get("settings_version", 1)) + 1)

            try:
                atomic_write_user_settings(merged_overrides, meta=meta_update)
                new_settings = app.state.reload_settings(merged_overrides)
            except Exception as exc:
                # 回滚用户设置文件，避免写入非法值后服务卡在坏配置
                try:
                    atomic_write_user_settings(prev_user_overrides, meta=prev_meta)
                except Exception:  # pragma: no cover
                    pass
                raise HTTPException(status_code=400, detail=f"配置校验失败：{exc}") from exc

            app.state.settings = new_settings
            if new_settings.model_dump() != old_settings.model_dump():
                old_pb = old_settings.model_dump()
                new_pb = new_settings.model_dump()
                pipeline_changed = any(old_pb.get(k) != new_pb.get(k) for k in PIPELINE_FIELDS)
            else:  # pragma: no cover
                pipeline_changed = False

            ready = app.state.pipeline is not None
            msg = ""
            if pipeline_changed or (app.state.pipeline is None and new_settings.embedding_configured()):
                ready, msg = _rebuild_pipeline(new_settings)
            elif app.state.pipeline is not None:
                app.state.pipeline.settings = new_settings

            logger.info(
                "运行时配置已更新，pipeline_changed={} pipeline_ready={} settings_version={}",
                pipeline_changed,
                ready,
                meta_update["settings_version"],
            )
            view = _public_view()
            view.update({"saved": True, "pipeline_ready": ready, "detail": msg or "配置已保存并生效"})
            return view

    @app.post("/config/verify")
    async def config_verify(payload: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
        body = dict(payload or {})
        target = str(body.get("target") or "all").strip().lower()
        try:
            cleaned, _ = validate_overrides(body, load_user_settings())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        cur = app.state.settings
        merged = cur.model_dump()
        # Key 未在页面重填时，沿用当前运行时（含 .env / 环境变量）的 Key
        merged.update(cleaned)
        try:
            temp_settings = Settings(**merged)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"参数无效：{exc}") from exc
        return verify_connections(temp_settings, target=target)

    @app.post("/config/models")
    async def config_models(payload: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
        try:
            return list_available_models(payload or {}, app.state.settings)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/settings", response_class=HTMLResponse)
    async def settings_page() -> HTMLResponse:
        return HTMLResponse(content=SETTINGS_HTML, headers={"Cache-Control": "no-store"})

    def _logo_file() -> Path | None:
        localappdata = (os.environ.get("LOCALAPPDATA") or "").strip()
        candidates = [PROJECT_ROOT.parent / "images" / "logo.png"]
        if localappdata:
            candidates.append(Path(localappdata) / "wzz_tool" / "logo.png")
        for path in candidates:
            if path.is_file():
                return path
        return None

    @app.get("/logo.png")
    async def logo_png() -> FileResponse:
        path = _logo_file()
        if path is not None:
            return FileResponse(
                str(path),
                media_type="image/png",
                headers={"Cache-Control": "public, max-age=86400"},
            )
        raise HTTPException(status_code=404, detail="logo not found")

    @app.get("/favicon.ico")
    async def favicon() -> FileResponse:
        return await logo_png()

    return app


app = create_app()
