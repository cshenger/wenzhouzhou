from __future__ import annotations

import re
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import ask  # noqa: E402

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def test_game_message_highlights_ai_word_and_expected_char():
    msg = (
        "接上了！你出「视而不见」，AI 接：俭不中礼（jiǎn bù zhōng lǐ）\n"
        "请接末字「礼」（lǐ）——同字或同音即可。"
    )
    try:
        ask.configure_color("always")
        colored = ask.format_game_message(msg, "俭不中礼")
        assert "\x1b[1;93m俭不中礼\x1b[0m" in colored
        assert "\x1b[1;96m礼\x1b[0m" in colored
        # 剥掉颜色码后必须与原文完全一致，不能改坏汉字
        assert ANSI_RE.sub("", colored) == msg
    finally:
        ask.configure_color("never")
    assert ask.format_game_message(msg, "俭不中礼") == msg


def test_game_suggestions_highlighted():
    text = "游戏结束\n1. 礼尚往来\n2. 礼贤下士\n3. 理直气壮\n4. 礼崩乐坏"
    sug = ["礼尚往来", "礼贤下士", "理直气壮", "礼崩乐坏"]
    try:
        ask.configure_color("always")
        out = ask.format_game_message(text, None, sug)
        for w in sug:
            assert f"\x1b[1;92m{w}\x1b[0m" in out
        assert ANSI_RE.sub("", out) == text
    finally:
        ask.configure_color("never")
