"""在自建评测集上跑端到端评测，输出指标与逐条结果。

用法：
    python scripts/evaluate.py
    python scripts/evaluate.py --limit 10 --output reports/eval_demo.json
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from loguru import logger  # noqa: E402

from app.config import Settings, load_settings, log_safe_settings, setup_logging  # noqa: E402
from app.pipeline import RewritePipeline  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="评测口语→文雅表达改写服务")
    parser.add_argument(
        "--eval-file",
        default=str(PROJECT_ROOT / "tests" / "eval_set.jsonl"),
        help="评测集 jsonl 路径",
    )
    parser.add_argument("--limit", type=int, default=None, help="只评测前 N 条")
    parser.add_argument("--output", default=None, help="报告输出路径（默认 reports/eval_<时间>.json）")
    parser.add_argument("--env-file", default=None, help=".env 路径")
    parser.add_argument("--config", default=None, help="config.yaml 路径")
    return parser.parse_args()


def load_eval_set(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"评测集不存在：{path}")
    cases: list[dict[str, Any]] = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"评测集第 {lineno} 行不是合法 JSON：{exc}") from exc
        if not isinstance(item, dict) or not item.get("input"):
            raise ValueError(f"评测集第 {lineno} 行缺少 input 字段")
        item.setdefault("id", f"line{lineno}")
        item.setdefault("category", "未分类")
        cases.append(item)
    return cases


def _acceptable_idioms(case: dict[str, Any]) -> list[str]:
    values: list[str] = []
    expected = case.get("expected_idiom")
    if expected and expected != "NONE":
        values.append(str(expected))
    for alt in case.get("acceptable_idioms") or []:
        if alt and alt != "NONE" and str(alt) not in values:
            values.append(str(alt))
    return values


def judge(case: dict[str, Any], result: dict[str, Any] | None) -> dict[str, Any]:
    """返回命中判定。expected_idiom 为空表示仅观察、不计命中率。"""
    expected = str(case.get("expected_idiom") or "").strip()
    if result is None:
        return {"evaluable": expected != "", "hit": False, "note": "请求失败"}

    if expected == "":
        return {"evaluable": False, "hit": None, "note": "观察样本，不计命中"}

    if expected == "NONE":
        hit = not bool(result.get("used_idiom"))
        return {"evaluable": True, "hit": hit, "note": "期望不使用成语" if hit else "误用成语"}

    acceptable = _acceptable_idioms(case)
    hit = bool(result.get("used_idiom")) and result.get("idiom") in acceptable
    note = "" if hit else f"期望 {acceptable}，实际 {result.get('idiom')}"
    return {"evaluable": True, "hit": hit, "note": note}


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    k = max(0, min(len(ordered) - 1, math.ceil(pct / 100.0 * len(ordered)) - 1))
    return ordered[k]


def main() -> int:
    args = parse_args()
    settings: Settings = load_settings(env_file=args.env_file, config_file=args.config)
    setup_logging(settings.log_level)
    log_safe_settings(settings)

    eval_path = Path(args.eval_file)
    cases = load_eval_set(eval_path)
    if args.limit is not None:
        cases = cases[: max(0, args.limit)]
    if not cases:
        logger.error("评测集为空：{}", eval_path)
        return 1

    try:
        pipeline = RewritePipeline.from_settings(settings)
    except Exception as exc:
        logger.error("初始化 Pipeline 失败：{}", exc)
        return 1

    results: list[dict[str, Any]] = []
    latencies: list[float] = []
    try:
        for idx, case in enumerate(cases, start=1):
            started = time.perf_counter()
            output: dict[str, Any] | None = None
            error = ""
            try:
                resp = pipeline.rewrite(case["input"])
                output = resp.model_dump()
                latencies.append(float(resp.elapsed_ms))
            except Exception as exc:  # 单条失败不影响整体评测
                error = f"{type(exc).__name__}: {exc}"
                logger.error("case {} 失败：{}", case["id"], error)
            verdict = judge(case, output)
            results.append(
                {
                    "id": case["id"],
                    "input": case["input"],
                    "category": case["category"],
                    "expected_idiom": case.get("expected_idiom", ""),
                    "acceptable_idioms": case.get("acceptable_idioms") or [],
                    "note": case.get("note", ""),
                    "output": output,
                    "error": error,
                    "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
                    **verdict,
                }
            )
            logger.info(
                "[{}/{}] {} used={} idiom={} hit={} elapsed={:.0f}ms",
                idx,
                len(cases),
                case["id"],
                (output or {}).get("used_idiom"),
                (output or {}).get("idiom"),
                verdict["hit"],
                results[-1]["elapsed_ms"],
            )
    finally:
        pipeline.close()

    total = len(results)
    succeeded = sum(1 for r in results if r["output"] is not None)
    used_idiom = sum(1 for r in results if (r["output"] or {}).get("used_idiom"))
    fallback = sum(1 for r in results if (r["output"] or {}).get("fallback"))
    evaluable = [r for r in results if r["evaluable"]]
    hits = sum(1 for r in evaluable if r["hit"])

    by_category: dict[str, dict[str, Any]] = {}
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in results:
        grouped[r["category"]].append(r)
    for cat, items in grouped.items():
        ev = [r for r in items if r["evaluable"]]
        by_category[cat] = {
            "total": len(items),
            "succeeded": sum(1 for r in items if r["output"] is not None),
            "used_idiom": sum(1 for r in items if (r["output"] or {}).get("used_idiom")),
            "evaluable": len(ev),
            "hits": sum(1 for r in ev if r["hit"]),
            "fallback": sum(1 for r in items if (r["output"] or {}).get("fallback")),
            "avg_candidates": round(
                statistics.mean(
                    [len((r["output"] or {}).get("candidates") or []) for r in items]
                ),
                2,
            )
            if items
            else 0.0,
            "avg_latency_ms": round(
                statistics.mean([r["elapsed_ms"] for r in items]), 1
            )
            if items
            else 0.0,
        }

    summary = {
        "total": total,
        "succeeded": succeeded,
        "failed": total - succeeded,
        "success_rate": round(succeeded / total, 4) if total else 0.0,
        "used_idiom_count": used_idiom,
        "used_idiom_rate": round(used_idiom / succeeded, 4) if succeeded else 0.0,
        "fallback_count": fallback,
        "fallback_rate": round(fallback / succeeded, 4) if succeeded else 0.0,
        "evaluable": len(evaluable),
        "hits": hits,
        "hit_rate": round(hits / len(evaluable), 4) if evaluable else 0.0,
        "latency_ms": {
            "avg": round(statistics.mean(latencies), 1) if latencies else 0.0,
            "p50": round(percentile(latencies, 50), 1),
            "p95": round(percentile(latencies, 95), 1),
            "max": round(max(latencies), 1) if latencies else 0.0,
        },
        "by_category": by_category,
    }

    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "eval_file": str(eval_path),
        "model": settings.ollama_model,
        "embedding_model": settings.siliconflow_embed_model,
        "top_k": settings.top_k,
        "max_candidates": settings.max_candidates,
        "summary": summary,
        "cases": results,
    }

    out_path = (
        Path(args.output)
        if args.output
        else PROJECT_ROOT / "reports" / f"eval_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    )
    if not out_path.is_absolute():
        out_path = (PROJECT_ROOT / out_path).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    # 控制台汇总
    print("\n===== 评测汇总 =====")
    print(f"样本总数        : {total}（成功 {succeeded}，失败 {total - succeeded}）")
    print(f"使用成语比例    : {summary['used_idiom_rate'] * 100:.1f}%（{used_idiom}/{succeeded}）")
    print(f"回退比例        : {summary['fallback_rate'] * 100:.1f}%（{fallback}/{succeeded}）")
    print(f"成语命中率      : {summary['hit_rate'] * 100:.1f}%（{hits}/{len(evaluable)} 可判定样本）")
    print(
        f"延迟(ms)        : avg={summary['latency_ms']['avg']} "
        f"p50={summary['latency_ms']['p50']} p95={summary['latency_ms']['p95']} "
        f"max={summary['latency_ms']['max']}"
    )
    print("\n分类统计：")
    print(f"{'类别':<16}{'样本':>5}{'用词':>5}{'命中/可判定':>12}{'回退':>5}{'平均候选':>9}{'平均延迟ms':>11}")
    for cat, s in by_category.items():
        print(
            f"{cat:<16}{s['total']:>5}{s['used_idiom']:>5}"
            f"{s['hits']:>6}/{s['evaluable']:<5}{s['fallback']:>5}"
            f"{s['avg_candidates']:>9}{s['avg_latency_ms']:>11}"
        )
    print(f"\n报告已保存：{out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
