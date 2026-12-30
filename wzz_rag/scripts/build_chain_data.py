"""离线一次性导出成语接龙自包含词库（默认从原始 idiom.json 提取接龙所需字段）。

用法：
    python scripts/build_chain_data.py                    # 从 IDIOM_DATA_PATH 导出到 data/idiom_chain.json.gz
    python scripts/build_chain_data.py --source X.json    # 指定原始成语数据
    python scripts/build_chain_data.py --output Y.json    # 输出明文 JSON（非 .gz 后缀即不压缩）

只在需要更新接龙词库时运行；服务运行时只读 wzz_rag/data/ 下的产物。
"""
from __future__ import annotations

import argparse
import gzip
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import load_settings
from app.idiom_chain import parse_chain_records, read_chain_json


def main() -> int:
    settings = load_settings()
    parser = argparse.ArgumentParser(description="导出成语接龙自包含词库")
    parser.add_argument(
        "--source",
        type=Path,
        default=settings.idiom_path_abs,
        help="原始成语数据路径（默认 IDIOM_DATA_PATH，仅构建时使用）",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=settings.idiom_chain_path_abs,
        help="输出路径（默认 IDIOM_CHAIN_DATA_PATH；.gz 后缀压缩）",
    )
    args = parser.parse_args()

    raw = read_chain_json(args.source)
    records = parse_chain_records(raw)
    if not records:
        print(f"没有可用的接龙词条，请检查源数据：{args.source}")
        return 1

    args.output.parent.mkdir(parents=True, exist_ok=True)
    opener = gzip.open if args.output.suffix == ".gz" else open
    with opener(args.output, "wt", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, separators=(",", ":"))

    print(
        f"源数据：{args.source}（{len(raw) if isinstance(raw, list) else 0} 条）\n"
        f"接龙词条：{len(records)} 条\n"
        f"输出：{args.output}（{args.output.stat().st_size / 1024:.1f} KB）"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
