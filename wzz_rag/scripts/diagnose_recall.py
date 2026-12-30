"""召回诊断：单独评估「Embedding + Chroma」的候选质量，不经过 LLM 选词/改写。

用来判断问题到底出在「向量化/召回」还是「小模型选词」：
  python scripts/diagnose_recall.py                  # 跑 tests/eval_set.jsonl 的召回指标
  python scripts/diagnose_recall.py --show-misses 20 # 同时打印未命中的案例
  python scripts/diagnose_recall.py --normalize      # 额外用 Ollama 归一化句做双路召回（需 Ollama 在跑）
  python scripts/diagnose_recall.py --query "我从来没见过像你这么弱智的" --query "这个快递什么时候能到啊？"
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_settings, setup_logging  # noqa: E402
from app.embedding import EmbeddingClient  # noqa: E402
from app.llm import LLMError, OllamaClient  # noqa: E402
from app.pipeline import clean_normalized_output  # noqa: E402
from app.prompts import build_normalize_messages  # noqa: E402
from app.vector_store import RetrievedItem, VectorStore  # noqa: E402


def word_of(item: RetrievedItem) -> str:
    meta = item.metadata or {}
    word = str(meta.get("word") or "").strip()
    if not word and item.document:
        word = item.document.split("：", 1)[0].strip()
    return word


def query_store(
    embedding: EmbeddingClient,
    store: VectorStore,
    text: str,
    top_k: int,
) -> list[RetrievedItem]:
    vec = embedding.embed_one(text)
    return store.query(vec, n_results=top_k)


def dual_recall(
    embedding: EmbeddingClient,
    store: VectorStore,
    llm: OllamaClient | None,
    text: str,
    top_k: int,
) -> tuple[list[RetrievedItem], str]:
    """可选归一化后的双路召回，返回合并排序后的列表与归一化句。"""
    merged: dict[str, RetrievedItem] = {}
    normalized = ""
    queries = [text]
    if llm is not None:
        try:
            raw = llm.chat(
                build_normalize_messages(text),
                think=False,
                max_tokens=64,
                temperature=0.0,
                format_json=False,
            )
            normalized = clean_normalized_output(raw, fallback="")
        except LLMError:
            normalized = ""
        if normalized and normalized != text:
            queries.append(normalized)
    for q in queries:
        for item in query_store(embedding, store, q, top_k):
            w = word_of(item)
            if not w:
                continue
            old = merged.get(w)
            if old is None or item.score > old.score:
                merged[w] = item
    ranked = sorted(merged.values(), key=lambda it: it.score, reverse=True)
    return ranked, normalized


def run_queries(args: argparse.Namespace, settings, embedding, store, llm) -> None:
    for text in args.query:
        ranked, normalized = dual_recall(embedding, store, llm, text, args.top_k)
        print(f"\n===== 查询：{text}")
        if normalized:
            print(f"归一化：{normalized}")
        for idx, item in enumerate(ranked[: args.max_candidates], start=1):
            w = word_of(item)
            expl = str((item.metadata or {}).get("explanation") or "").replace("\n", " ")
            print(f"  {idx:>2}. {w:<8} score={item.score:.4f}  {expl[:42]}")


def run_eval(args: argparse.Namespace, settings, embedding, store, llm) -> None:
    eval_path = Path(args.eval_file)
    if not eval_path.is_absolute():
        eval_path = ROOT / eval_path
    cases = []
    excluded_none = 0
    for line in eval_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        case = json.loads(line)
        expected = str(case.get("expected_idiom") or "").strip()
        if not expected:
            continue
        # 期望「不用成语」的用例没有可命中的成语，不计入 Hit@k
        if expected.upper() == "NONE":
            excluded_none += 1
            continue
        cases.append(case)
    if not cases:
        print("评测集中没有带 expected_idiom 的用例")
        return

    print(
        f"评测集：{eval_path}，参与召回的用例：{len(cases)}"
        f"（已排除 {excluded_none} 条期望不用成语的用例），top_k={args.top_k}"
    )
    print(f"归一化：{'开（Ollama 双路）' if llm is not None else '关（仅原句）'}\n")

    ranks: list[int | None] = []
    top1_scores: list[float] = []
    gaps: list[float] = []
    misses: list[tuple[str, str, list[str], list[str]]] = []
    category_stats: dict[str, list[int | None]] = {}

    for case in cases:
        text = case["input"]
        acceptable = [str(case["expected_idiom"]).strip()]
        for alt in case.get("acceptable_idioms") or []:
            if alt and alt not in acceptable:
                acceptable.append(str(alt).strip())

        ranked, normalized = dual_recall(embedding, store, llm, text, args.top_k)
        ranked = ranked[: args.max_candidates]
        words = [word_of(it) for it in ranked]

        rank: int | None = None
        for i, w in enumerate(words, start=1):
            if w in acceptable:
                rank = i
                break
        ranks.append(rank)
        if ranked:
            top1_scores.append(ranked[0].score)
            if len(ranked) > 1:
                gaps.append(ranked[0].score - ranked[1].score)
        cat = str(case.get("category") or "未分类")
        category_stats.setdefault(cat, []).append(rank)

        status = f"rank={rank}" if rank else "MISS"
        top1 = f"{words[0]}({ranked[0].score:.3f})" if words else "-"
        line = f"[{case.get('id', '?')}] {status:<8} 期望={acceptable}  top1={top1}  原句={text}"
        if normalized:
            line += f"  归一化={normalized}"
        print(line)
        if rank is None:
            misses.append((text, ",".join(acceptable), words[:10], [f"{it.score:.3f}" for it in ranked[:10]]))

    def hit_at(k: int) -> float:
        return sum(1 for r in ranks if r is not None and r <= k) / len(ranks)

    print("\n===== 召回指标 =====")
    for k in (1, 3, 5, args.max_candidates):
        print(f"Hit@{k:<2}: {hit_at(k) * 100:5.1f}%  ({sum(1 for r in ranks if r and r <= k)}/{len(ranks)})")
    if top1_scores:
        print(
            f"top1 score: 均值 {statistics.mean(top1_scores):.4f}  "
            f"最小 {min(top1_scores):.4f}  最大 {max(top1_scores):.4f}"
        )
    if gaps:
        print(f"top1-top2 分差: 均值 {statistics.mean(gaps):.4f}  最小 {min(gaps):.4f}  最大 {max(gaps):.4f}")

    print("\n按类别：")
    for cat, rs in category_stats.items():
        valid = [r for r in rs if r is not None]
        hit5 = sum(1 for r in rs if r and r <= 5)
        print(f"  {cat:<14} 共 {len(rs):>2} 条，进入前 5 的 {hit5:>2} 条，平均排名 "
              f"{statistics.mean(valid):.1f}" if valid else f"  {cat:<14} 共 {len(rs)} 条，前 5 命中 0 条")

    if misses and args.show_misses > 0:
        print(f"\n===== 未命中案例（最多显示 {args.show_misses} 条） =====")
        for text, expected, words, scores in misses[: args.show_misses]:
            print(f"\n原句：{text}")
            print(f"期望：{expected}")
            print("召回 Top10：")
            for i, (w, s) in enumerate(zip(words, scores), start=1):
                print(f"  {i:>2}. {w:<8} {s}")


def main() -> int:
    parser = argparse.ArgumentParser(description="召回诊断（不走 LLM 选词/改写）")
    parser.add_argument("--eval-file", default="tests/eval_set.jsonl")
    parser.add_argument("--top-k", type=int, default=10, help="单路 Chroma 检索条数（默认 10）")
    parser.add_argument("--max-candidates", type=int, default=15, help="合并后最多展示/统计的候选数")
    parser.add_argument("--normalize", action="store_true", help="启用 Ollama 归一化做双路召回")
    parser.add_argument("--show-misses", type=int, default=0, help="打印未命中案例的 Top10")
    parser.add_argument("--query", action="append", default=[], help="直接诊断指定句子，可重复传入")
    parser.add_argument("--config", default=None)
    parser.add_argument("--env-file", default=None)
    args = parser.parse_args()

    settings = load_settings(env_file=args.env_file, config_file=args.config)
    setup_logging("WARNING")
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
    store = VectorStore(
        persist_dir=settings.chroma_dir_abs,
        collection_name=settings.chroma_collection,
    )
    print(f"集合：{settings.chroma_collection}  条数：{store.count()}  模型：{settings.effective_embed_model}")

    llm: OllamaClient | None = None
    if args.normalize:
        llm = OllamaClient(
            base_url=settings.ollama_base_url,
            model=settings.ollama_model,
            timeout=settings.ollama_timeout,
            num_ctx=settings.ollama_num_ctx,
            think_rewrite=settings.ollama_think_rewrite,
            think_normalize=settings.ollama_think_normalize,
            format_json=settings.ollama_format_json,
        )
        if not llm.is_available():
            print("警告：Ollama 不可用，--normalize 将被忽略")
            llm = None

    try:
        if args.query:
            run_queries(args, settings, embedding, store, llm)
        else:
            run_eval(args, settings, embedding, store, llm)
    finally:
        embedding.close()
        if llm is not None:
            llm.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
