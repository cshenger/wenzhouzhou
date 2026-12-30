"""构建 Chroma 索引并导出合法词表 index/word_set.json。

流式逐批写入：每批（batch_size 条）embed 成功后立即落盘到 Chroma，因此可随时按
Ctrl+C 中断或用 --resume 断点续做，已完成的进度不会丢失。

用法：
    python scripts/build_index.py                 # 全量构建（默认先清空旧集合）
    python scripts/build_index.py --limit 20      # 只取前 20 条，验证 SiliconFlow 连通性
    python scripts/build_index.py --include-words # 同时索引 word.json（单字字典，默认关闭）
    python scripts/build_index.py --resume        # 断点续做：跳过已入库的条目，继续剩余部分
    python scripts/build_index.py --dry-run       # 只解析数据、不调用 Embedding/Chroma
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from loguru import logger  # noqa: E402

from app.config import Settings, load_settings, log_safe_settings, setup_logging  # noqa: E402
from app.documents import load_index_records  # noqa: E402
from app.embedding import EmbeddingClient, EmbeddingError  # noqa: E402
from app.vector_store import VectorStore  # noqa: E402

UPSERT_BATCH_SIZE = 128
PROGRESS_EVERY_BATCHES = 10  # 每 10 批打一次 INFO 进度


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="构建成语改写 RAG 的 Chroma 索引")
    parser.add_argument("--limit", type=int, default=None, help="只处理前 N 条（小批量验证用）")
    parser.add_argument(
        "--include-words",
        action="store_true",
        default=None,
        help="同时索引 word.json（覆盖 USE_WORD_DATA）",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="断点续做：不清空集合，跳过已入库条目，只处理剩余部分",
    )
    parser.add_argument(
        "--no-reset",
        action="store_true",
        help="不清空旧集合，直接 upsert（等价于 --resume，保留旧参数兼容）",
    )
    parser.add_argument("--dry-run", action="store_true", help="只加载并拼接文本，不调用远程 API")
    parser.add_argument("--env-file", default=None, help=".env 路径（默认项目根目录 .env）")
    parser.add_argument("--config", default=None, help="config.yaml 路径")
    return parser.parse_args()


def log_document_preview(records) -> None:
    for rec in records[:3]:
        logger.info("示例 id={} source={} doc={}", rec.id, rec.source, rec.document[:100])


def export_word_set(
    settings: Settings,
    records: list,
    stored_ids: set[str],
    *,
    limit: int | None,
    interrupted: bool = False,
) -> tuple[int, int]:
    """按当前实际入库的 id 导出词表，保证 word_set 与 Chroma 内容一致。"""
    word_by_id = {r.id: r for r in records}
    idioms = sorted(
        {word_by_id[i].word for i in stored_ids if i in word_by_id and word_by_id[i].source == "idiom"}
    )
    words = sorted(
        {word_by_id[i].word for i in stored_ids if i in word_by_id and word_by_id[i].source == "word"}
    )
    word_set_path = settings.word_set_abs
    word_set_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "built_at": datetime.now(timezone.utc).isoformat(),
        "collection": settings.chroma_collection,
        "embedding_model": settings.effective_embed_model,
        "dimension": settings.embed_dimension,
        "limit": limit,
        "partial": interrupted,
        "count": len(idioms) + len(words),
        "idioms": idioms,
        "words": words,
    }
    word_set_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    logger.info("词表已导出：{}（idioms={} words={}）", word_set_path, len(idioms), len(words))
    return len(idioms), len(words)


def main() -> int:
    args = parse_args()
    settings: Settings = load_settings(env_file=args.env_file, config_file=args.config)
    setup_logging(settings.log_level)
    log_safe_settings(settings)

    include_words = settings.use_word_data if args.include_words is None else args.include_words
    if args.limit is not None and args.limit <= 0:
        logger.error("--limit 必须为正整数")
        return 2

    resume = args.resume or args.no_reset
    started = time.perf_counter()

    # 1~3. 读取数据、映射字段、过滤、拼接 document
    records, stats = load_index_records(
        idiom_path=settings.idiom_path_abs,
        word_path=settings.word_path_abs if include_words else None,
        include_words=include_words,
        limit=args.limit,
    )
    if not records:
        logger.error("没有可入库的记录，请检查数据文件：{}", settings.idiom_path_abs)
        return 1
    log_document_preview(records)

    if args.dry_run:
        logger.info(
            "[dry-run] 共 {} 条待入库，最长 document {} 字，未调用 Embedding/Chroma",
            len(records),
            max(len(r.document) for r in records),
        )
        return 0

    # 4. 准备 Chroma 与断点状态
    store = VectorStore(
        persist_dir=settings.chroma_dir_abs,
        collection_name=settings.chroma_collection,
    )
    if resume:
        done_ids = store.existing_ids()
        pending = [r for r in records if r.id not in done_ids]
        logger.info(
            "断点续做：集合中已有 {} 条，本次待处理 {} 条",
            len(done_ids),
            len(pending),
        )
    else:
        store.reset()
        done_ids = set()
        pending = records

    if not pending:
        logger.info("所有条目均已入库，无需重复构建")
        export_word_set(settings, records, done_ids, limit=args.limit)
        return 0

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
    bs = settings.embed_batch_size
    total_batches = (len(pending) + bs - 1) // bs
    logger.info(
        "开始调用 Embedding（{}）：model={} 待处理={} batch_size={} 批数={}"
        "（每批成功后立即写入 Chroma，可 Ctrl+C 中断并用 --resume 续做）",
        settings.embed_provider,
        settings.effective_embed_model,
        len(pending),
        bs,
        total_batches,
    )

    def flush(buffer: list[tuple]) -> None:
        if not buffer:
            return
        store.upsert(
            ids=[r.id for r, _ in buffer],
            documents=[r.document for r, _ in buffer],
            embeddings=[v for _, v in buffer],
            metadatas=[r.metadata() for r, _ in buffer],
            batch_size=UPSERT_BATCH_SIZE,
        )
        done_ids.update(r.id for r, _ in buffer)
        buffer.clear()

    embed_started = time.perf_counter()
    written = 0
    failed_batch = 0
    interrupted = False
    buffer: list[tuple] = []
    try:
        for batch_idx, start in enumerate(range(0, len(pending), bs), start=1):
            chunk = pending[start : start + bs]
            try:
                vectors = embedding.embed_batch([r.document for r in chunk])
            except KeyboardInterrupt:
                raise
            except EmbeddingError as exc:
                failed_batch = batch_idx
                logger.error(
                    "第 {}/{} 批 Embedding 失败（重试已耗尽）：{}", batch_idx, total_batches, exc
                )
                break
            except Exception as exc:  # pragma: no cover
                failed_batch = batch_idx
                logger.error("第 {}/{} 批发生未预期异常：{}", batch_idx, total_batches, exc)
                break

            buffer.extend(zip(chunk, vectors))
            written += len(chunk)
            if len(buffer) >= UPSERT_BATCH_SIZE or batch_idx == total_batches:
                flush(buffer)

            elapsed = time.perf_counter() - embed_started
            if batch_idx % PROGRESS_EVERY_BATCHES == 0 or batch_idx == total_batches:
                rate = written / elapsed if elapsed > 0 else 0.0
                eta = (len(pending) - written) / rate if rate > 0 else 0.0
                logger.info(
                    "进度 {}/{} 批（本轮 {}/{} 条，集合累计 {} 条）耗时 {:.0f}s，预计剩余 {:.0f}s",
                    batch_idx,
                    total_batches,
                    written,
                    len(pending),
                    len(done_ids),
                    elapsed,
                    eta,
                )
    except KeyboardInterrupt:
        interrupted = True
        logger.warning("收到中断信号，已停止；正在落盘已完成批次")
    finally:
        # 无论正常结束、中断还是某批失败，都把缓冲区里已 embed 的条目落盘
        try:
            flush(buffer)
        finally:
            embedding.close()

    total_in_store = store.count()
    export_word_set(settings, records, done_ids, limit=args.limit, interrupted=interrupted or bool(failed_batch))
    elapsed = time.perf_counter() - started
    skipped = stats.skipped_empty + stats.skipped_duplicate

    if interrupted or failed_batch:
        reason = "用户中断" if interrupted else f"第 {failed_batch} 批 Embedding 失败"
        print(
            f"\n===== 构建已中断（{reason}）=====\n"
            f"本次新写入    : {written} 条\n"
            f"集合当前共    : {total_in_store} 条（{settings.chroma_collection}）\n"
            f"已导出词表    : {settings.word_set_abs}（含当前已入库条目）\n"
            f"总耗时        : {elapsed:.1f}s\n"
            f"\n已完成部分已落盘，下次运行可加 --resume 从断点继续：\n"
            f"    .venv/Scripts/python.exe scripts/build_index.py --resume\n"
        )
        return 130 if interrupted else 1

    print(
        "\n===== 构建完成 =====\n"
        f"数据源      : {settings.idiom_path_abs}"
        + (f" + {settings.word_path_abs}" if include_words else "")
        + "\n"
        f"原始条数    : idiom {stats.idiom_total}"
        + (f" / word {stats.word_total}" if include_words else "")
        + "\n"
        f"入库条数    : {written}\n"
        f"跳过条数    : {skipped}（空值 {stats.skipped_empty}，重复 {stats.skipped_duplicate}）\n"
        f"集合总数    : {total_in_store}（{settings.chroma_collection}）\n"
        f"词表文件    : {settings.word_set_abs}\n"
        f"总耗时      : {elapsed:.1f}s\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
