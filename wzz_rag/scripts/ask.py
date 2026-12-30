"""命令行测试脚本：直接输入中文原句调用 /rewrite，或输入 cyjl 玩成语接龙。

专门解决 Windows PowerShell 5.1 下 Invoke-RestMethod 的中文乱码问题
（请求体被按 Latin-1 编码成 ???、响应被按 Latin-1 解码成 mojibake）。

用法：
    # 1) 交互模式：启动后逐行输入，回车即可；输入 q / quit 退出脚本
    #    成语接龙：输入 cyjl 开局 → 输入成语接龙 → 输入 gg 认输/结束并查看 4 个可接成语
    .venv/Scripts/python.exe scripts/ask.py

    # 2) 直接传一句话（cyjl / 接龙成语 / gg 均可，服务端按会话保持对局状态）
    .venv/Scripts/python.exe scripts/ask.py "他做事特别认真，一点都不马虎。"
    .venv/Scripts/python.exe scripts/ask.py cyjl

    # 3) 自定义服务地址或会话 ID（多个会话可同时玩多局）
    .venv/Scripts/python.exe scripts/ask.py --url http://127.0.0.1:8000/rewrite --session my1
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

_COLOR_ENABLED = False
_EXPECTED_CHAR_RE = re.compile(r"(请接末字「)([^」]+)(」)")


def _enable_windows_vt() -> bool:
    """在 Windows 控制台开启 ANSI/VT 转义支持（Windows Terminal / Win10+ conhost 均支持）。"""
    if os.name != "nt":
        return True
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_ulong()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        # ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:
        return False


def configure_color(mode: str = "auto") -> bool:
    """mode: auto（终端且未设 NO_COLOR 才开）/ always / never。"""
    global _COLOR_ENABLED
    if mode == "always":
        _enable_windows_vt()
        _COLOR_ENABLED = True
    elif mode == "never":
        _COLOR_ENABLED = False
    else:
        _COLOR_ENABLED = (
            not os.environ.get("NO_COLOR")
            and bool(sys.stdout.isatty())
            and _enable_windows_vt()
        )
    return _COLOR_ENABLED


def _c(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _COLOR_ENABLED else text


def format_game_message(text: str, ai_idiom: str | None, suggestions: list[str] | None = None) -> str:
    """给接龙提示加高亮：AI 出的成语亮黄加粗，需接的末字亮青加粗，gg 的 4 个建议亮绿加粗。"""
    out = text
    if ai_idiom and ai_idiom in out:
        # 只高亮 AI 出牌位置（避免误改用户成语；AI 出牌句里 AI 词紧跟在 AI 先出/AI 接 后面）
        for label in ("AI 先出：", "AI 接："):
            marker = f"{label}{ai_idiom}"
            if marker in out:
                out = out.replace(marker, f"{label}{_c(ai_idiom, '1;93')}", 1)
                break
        else:
            out = out.replace(ai_idiom, _c(ai_idiom, "1;93"), 1)
    out = _EXPECTED_CHAR_RE.sub(lambda m: f"{m.group(1)}{_c(m.group(2), '1;96')}{m.group(3)}", out)
    for i, w in enumerate(suggestions or [], 1):
        line = f"{i}. {w}"
        if line in out:
            out = out.replace(line, f"{i}. {_c(w, '1;92')}", 1)
    return out


def _is_game_payload(data: dict) -> bool:
    return data.get("mode") == "game" or ("event" in data and "active" in data and "suggestions" in data)


def pretty_print(data: dict, candidates_limit: int = 5) -> None:
    if _is_game_payload(data):
        active = data.get("game_active", data.get("active"))
        active_text = _c("进行中", "1;92") if active else _c("已结束", "1;90")
        event = data.get("game_event") or data.get("event")
        ai_idiom = data.get("ai_idiom") if "ai_idiom" in data else data.get("idiom")
        body = format_game_message(data.get("rewritten") or data.get("message") or "", ai_idiom, data.get("suggestions"))
        print("-" * 64)
        print(f"{_c('【成语接龙】', '1;96')} 状态：{active_text}   事件：{event}")
        print(body)
        if data.get("used_idiom") and data.get("reason") and not str(data["reason"]).startswith("成语接龙"):
            print(f"成语释义   : {data['reason']}")
        if data.get("elapsed_ms") is not None:
            print(f"耗时       : {data['elapsed_ms']} ms")
        print("-" * 64)
        return

    print("-" * 64)
    print(f"原句       : {data.get('input')}")
    print(f"归一化     : {data.get('normalized_query')}")
    print(f"改写句     : {data.get('rewritten')}")
    idiom = data.get("idiom")
    print(f"所用成语   : {idiom if idiom else '(未使用)'}   used_idiom={data.get('used_idiom')}")
    print(f"理由       : {data.get('reason')}")
    print(
        f"回退       : {data.get('fallback')}   "
        f"耗时       : {data.get('elapsed_ms')} ms"
    )
    cands = data.get("candidates") or []
    if cands:
        top = ", ".join(f"{c['word']}({c['score']:.3f})" for c in cands[:candidates_limit])
        print(f"候选 Top{min(candidates_limit, len(cands))} : {top}")
    print("-" * 64)


def ask_once(
    client: httpx.Client,
    url: str,
    text: str,
    session_id: str = "default",
    use_game_api: bool = False,
) -> None:
    payload = {"text": text, "session_id": session_id}
    if use_game_api and url.rstrip("/").endswith("/rewrite"):
        url = url.rstrip("/")[: -len("/rewrite")] + "/game"
    try:
        resp = client.post(url, json=payload)
    except httpx.HTTPError as exc:
        print(f"请求失败：{type(exc).__name__} - {exc}（服务是否已在 8000 端口运行？）")
        return
    if resp.status_code != 200:
        print(f"HTTP {resp.status_code}：{resp.text[:300]}")
        return
    pretty_print(resp.json())


def main() -> int:
    parser = argparse.ArgumentParser(description="口语→文雅表达 改写测试客户端（输入 cyjl 玩成语接龙）")
    parser.add_argument("text", nargs="?", default=None, help="要改写的原句，或 cyjl 开局（不传则进入交互模式）")
    parser.add_argument("--url", default="http://127.0.0.1:8000/rewrite", help="rewrite 接口地址")
    parser.add_argument("--timeout", type=float, default=90.0, help="请求超时秒数")
    parser.add_argument("--session", default="default", help="会话 ID（用于区分多个同时进行的接龙对局）")
    parser.add_argument("--game", action="store_true", help="单次强制走 /game 接口（结构化接龙接口）")
    parser.add_argument("--color", choices=["auto", "always", "never"], default="auto", help="是否给接龙结果上色（默认 auto）")
    args = parser.parse_args()
    configure_color(args.color)

    with httpx.Client(timeout=args.timeout) as client:
        if args.text:
            ask_once(client, args.url, args.text, session_id=args.session, use_game_api=args.game)
            return 0

        print("已进入测试模式：直接输入中文原句回车即可改写；输入 cyjl 开始成语接龙，对局中输入 gg 结束，输入 q / quit 退出脚本。")
        print("提示：首次改写会加载模型稍慢；成语接龙纯本地词库判定，响应毫秒级。")
        while True:
            try:
                text = input("\n请输入 > ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\n已退出。")
                break
            if text.lower() in {"q", "quit", "exit"}:
                break
            if not text:
                continue
            ask_once(client, args.url, text, session_id=args.session)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
