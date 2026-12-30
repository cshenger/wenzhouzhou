# -*- coding: utf-8 -*-
"""下载预构建的成语向量索引（chroma_db），免去重新向量化。

默认从 GitHub Release 下载：
    https://github.com/cshenger/wenzhouzhou/releases/download/v1.1.0/chroma_db.zip

用法（在 wzz_rag/ 目录下执行，使用任意 Python 3.10+ 即可，不依赖第三方库）：
    .venv/Scripts/python.exe scripts/download_index.py
    .venv/Scripts/python.exe scripts/download_index.py --force      # 强制重新下载
    .venv/Scripts/python.exe scripts/download_index.py --url <URL>  # 自定义镜像地址

说明：
- 压缩包由默认本地 Ollama 嵌入模型 quentinz/bge-large-zh-v1.5（f16，1024 维）生成，包含清洗合并后的
  46336 条成语向量，适用于默认 EMBED_PROVIDER=ollama；若显式切换 SiliconFlow 或自定义嵌入模型，
  请运行 scripts/build_index.py 重建索引，不要直接使用本预构建索引。
- 压缩包解压后就是 chroma_db/ 的内容（chroma.sqlite3 + 向量段目录）；
- 脚本会校验 SHA256，下载损坏会自动报错；
- 词表 index/word_set.json 已随仓库提交（切换嵌入模型后由 build_index.py 重新导出，以重建后的为准）。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_URL = "https://github.com/cshenger/wenzhouzhou/releases/download/v1.1.0/chroma_db.zip"
DEFAULT_SHA256 = "b0aff56cc3606a2b12247025289f407b05a40fc7a7faf3b2b7d6e9842f6ec9fb"


def _human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return "%.1f %s" % (n, unit)
        n /= 1024.0
    return "%.1f GB" % n


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url: str, target: Path, timeout: float = 30.0) -> None:
    print("下载预构建索引：%s" % url)
    req = urllib.request.Request(url, headers={"User-Agent": "wzz-rag-index-downloader/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        got = 0
        last_pct = -1
        t0 = time.time()
        with open(target, "wb") as f:
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
                if total:
                    pct = int(got * 100 / total)
                    if pct >= last_pct + 5 or pct == 100:
                        last_pct = pct
                        print("  %3d%%  %s / %s" % (pct, _human(got), _human(total)), flush=True)
                else:
                    print("  已下载 %s" % _human(got), flush=True)
        elapsed = max(0.001, time.time() - t0)
        print("下载完成：%s，用时 %.1fs（%.1f MB/s）" % (_human(got), elapsed, got / elapsed / 1024 / 1024))


def extract(zip_path: Path, dest: Path) -> None:
    dest_parent = dest.parent
    dest_parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix=".chroma_extract_", dir=str(dest_parent)))
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for info in zf.infolist():
                name = info.filename
                # 防目录穿越：只允许相对路径
                if name.startswith("/") or ".." in Path(name).parts:
                    raise RuntimeError("压缩包包含非法路径：%s" % name)
            zf.extractall(tmp_dir)
        if not (tmp_dir / "chroma.sqlite3").is_file():
            raise RuntimeError("压缩包内容不完整：缺少 chroma.sqlite3")
        backup = None
        if dest.exists():
            backup = dest.with_name(dest.name + ".old")
            if backup.exists():
                shutil.rmtree(backup)
            os.replace(dest, backup)
        os.replace(tmp_dir, dest)
        if backup is not None:
            shutil.rmtree(backup, ignore_errors=True)
        tmp_dir = None  # type: ignore[assignment]
    finally:
        if tmp_dir is not None and tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="下载预构建的 chroma_db 向量索引")
    parser.add_argument("--url", default=os.environ.get("WZZ_INDEX_URL", DEFAULT_URL), help="索引压缩包下载地址")
    parser.add_argument("--sha256", default=DEFAULT_SHA256, help="期望的 SHA256（传空字符串跳过校验）")
    parser.add_argument("--dest", default=str(PROJECT_ROOT / "chroma_db"), help="解压目标目录（默认 wzz_rag/chroma_db）")
    parser.add_argument("--force", action="store_true", help="已存在索引时也强制重新下载")
    args = parser.parse_args(argv)

    dest = Path(args.dest).expanduser().resolve()
    if not args.force and (dest / "chroma.sqlite3").is_file():
        print("检测到已存在索引：%s" % dest)
        print("跳过下载（如需重新下载请加 --force）。")
        return 0

    expected = (args.sha256 or "").strip().lower()
    with tempfile.TemporaryDirectory(prefix="wzz_index_") as td:
        zip_path = Path(td) / "chroma_db.zip"
        try:
            download(args.url, zip_path)
        except Exception as exc:
            print("下载失败：%s: %s" % (type(exc).__name__, exc))
            print("请检查网络后重试；也可以手动下载该 zip 解压到：%s" % dest)
            return 1
        if expected:
            actual = _sha256_file(zip_path)
            if actual != expected:
                print("SHA256 校验失败：期望 %s，实际 %s" % (expected, actual))
                print("文件可能下载不完整，请重试或手动下载。")
                return 1
            print("SHA256 校验通过：%s" % actual)
        try:
            extract(zip_path, dest)
        except Exception as exc:
            print("解压失败：%s: %s" % (type(exc).__name__, exc))
            return 1

    print("预构建索引已就绪：%s" % dest)
    print("下一步：双击项目根目录 start.bat，或运行 wzz_rag 的启动命令。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
