from __future__ import annotations

import json
import random
import time

import pytest

from app.idiom_chain import IdiomChainGame, normalize_syllable
from app.main import create_app
from fastapi.testclient import TestClient


class FixedRng(random.Random):
    """确定性随机源：choice 取第一个、shuffle 不打乱，便于测试断言。"""

    def choice(self, seq):
        return seq[0]

    def shuffle(self, x) -> None:
        return None


def _item(word: str, pinyin: str, example: str = "这是一个例句。") -> dict:
    return {"word": word, "pinyin": pinyin, "explanation": f"解释{word}。", "example": example}


# 默认小型词库：一心一意(意 yi) → 意气风发(发 fa) → 发扬光大(大 da) → 大公无私(私 si)...
DEFAULT_ITEMS = [
    _item("一心一意", "yī xīn yī yì"),
    _item("意气风发", "yì qì fēng fā"),
    _item("意气相投", "yì qì xiāng tóu"),
    _item("意味深长", "yì wèi shēn cháng"),
    _item("义薄云天", "yì bó yún tiān"),
    _item("义无反顾", "yì wú fǎn gù"),
    _item("艺高胆大", "yì gāo dǎn dà"),
    _item("发扬光大", "fā yáng guāng dà"),
    _item("大公无私", "dà gōng wú sī"),
    _item("大功告成", "dà gōng gào chéng"),
    _item("大材小用", "dà cái xiǎo yòng"),
    _item("大刀阔斧", "dà dāo kuò fǔ"),
    _item("四通八达", "sì tōng bā dá"),
    _item("道听途说", "dào tīng tú shuō"),
    _item("一心一意", "yī xīn yī yì", example="重复的第二条应被去重。"),
    _item("心口不一", "xīn kǒu bù yī"),  # 与 意气风发 不同音的首字，用于 wrong_link
    _item("举一反三", "jǔ yī fǎn sān"),  # 与 意 不同音，与 心 也不同音
]


@pytest.fixture
def small_dict(tmp_path):
    p = tmp_path / "idiom.json"
    p.write_text(json.dumps(DEFAULT_ITEMS, ensure_ascii=False), encoding="utf-8")
    return p


def make_game(path, **kwargs) -> IdiomChainGame:
    kwargs.setdefault("rng", FixedRng())
    return IdiomChainGame(path, **kwargs)


def test_compact_records_with_has_example(tmp_path):
    p = tmp_path / "chain.json"
    p.write_text(
        json.dumps(
            [
                {"word": "一心一意", "pinyin": "yī xīn yī yì", "explanation": "解释。", "has_example": True},
                {"word": "意气风发", "pinyin": "yì qì fēng fā", "explanation": "解释。", "has_example": False},
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    g = make_game(p)
    assert g.entries["一心一意"].has_example is True
    assert g.entries["意气风发"].has_example is False


def test_bundled_chain_dictionary_is_self_contained():
    from app.config import Settings

    path = Settings().idiom_chain_path_abs
    assert path.is_file()
    game = IdiomChainGame(path)
    assert len(game.entries) > 30000
    res = game.play("cyjl", session_id="bundled")
    assert res.active and res.ai_idiom


def test_normalize_syllable_tone_and_umlaut():
    assert normalize_syllable("yī") == normalize_syllable("yì") == "yi"
    assert normalize_syllable("lǜ") == "lv"
    assert normalize_syllable("lù") == "lu"
    assert normalize_syllable("lǜ") != normalize_syllable("lù")
    assert normalize_syllable("nǚ") == "nv"


def test_start_and_restart_and_session_isolation(small_dict):
    game = make_game(small_dict)
    res = game.play("cyjl")
    assert res.event == "start"
    assert res.active is True
    assert res.ai_idiom == "一心一意"
    assert res.expected_char == "意"
    assert res.expected_pinyin == "yì"
    assert "gg" in res.message

    # 同一 session 再次 cyjl 视为重开；其他 session 不受影响
    res2 = game.play("cyjl", session_id="s1")
    assert res2.active is True
    assert res2.event in ("start", "restart")
    other = game.play("gg", session_id="other")
    assert other.event == "idle" and other.active is False
    assert game.is_active("s1") is True


def test_user_wrong_cases_keep_game_active(small_dict):
    game = make_game(small_dict)
    game.play("cyjl")

    not_idiom = game.play("这不是成语")
    assert not_idiom.event == "user_wrong"
    assert not_idiom.error_code == "not_idiom"
    assert not_idiom.active is True

    # 意气风发 首字「意」(yi) 与 一心一意 末字「意」同字 → 合法，AI 会接 发扬光大（首字 发 fa）
    step = game.play("意气风发")
    assert step.event == "ai_move" and step.active is True
    assert step.ai_idiom == "发扬光大"

    # 现在上一手 AI 是 发扬光大（末字 大 da），输入 心口不一（首字 心 xin）→ 接不上
    wrong_link = game.play("心口不一")
    assert wrong_link.event == "user_wrong"
    assert wrong_link.error_code == "wrong_link"
    assert wrong_link.active is True
    assert "发扬光大" in wrong_link.message

    # 重复本局已用过的 一心一意（首字 一 yi，尾音也不一样）→ 优先提示重复
    repeated = game.play("一心一意")
    assert repeated.error_code == "repeated"
    assert repeated.active is True

    # 带标点与空白也能识别成语
    clean_step = game.play("  “大公无私”。 ")
    assert clean_step.event == "ai_move"
    assert clean_step.round == 2


def test_homophone_different_char_accepted(tmp_path):
    # 首字 麻(ma2) 与 上一成语末字 马(ma3) 不同字、拼音字母相同（声调不限）→ 可接
    items = [
        _item("青梅竹马", "qīng méi zhú mǎ"),
        _item("麻雀虽小", "má què suī xiǎo"),
        _item("小题大做", "xiǎo tí dà zuò"),
    ]
    p = tmp_path / "idiom.json"
    p.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    game = make_game(p)
    start = game.play("cyjl")
    assert start.ai_idiom == "青梅竹马"
    res = game.play("麻雀虽小")
    assert res.event == "ai_move"
    assert res.round == 1


def test_umlaut_not_confused_with_plain_u(tmp_path):
    items = [
        _item("绿肥红瘦", "lǜ féi hóng shòu"),
        _item("路不拾遗", "lù bù shí yí"),  # 首字拼音 lu ≠ lv，不能接
    ]
    p = tmp_path / "idiom.json"
    p.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    game = make_game(p)
    game.play("cyjl")
    res = game.play("路不拾遗")
    assert res.event == "user_wrong"
    assert res.error_code == "wrong_link"


def test_ai_give_up_when_no_next_word(tmp_path):
    items = [
        _item("水到渠成", "shuǐ dào qú chéng"),
        _item("成千上万", "chéng qiān shàng wàn"),  # 万 wan 后面没有任何词条
    ]
    p = tmp_path / "idiom.json"
    p.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    game = make_game(p)
    game.play("cyjl")
    res = game.play("成千上万")
    assert res.event == "ai_give_up"
    assert res.active is False
    assert "认输" in res.message and "游戏结束" in res.message


def test_gg_immediately_gives_4_for_opener(small_dict):
    game = make_game(small_dict)
    start = game.play("cyjl")  # 一心一意，末字 意（yi）
    res = game.play("gg")
    assert res.event == "gg"
    assert res.active is False
    assert res.last_ai_idiom == start.ai_idiom == "一心一意"
    assert len(res.suggestions) == 4
    for w in res.suggestions:
        e = game.entries[w]
        assert e.first_char == "意" or e.first_syl == "yi"
        assert w != "一心一意"  # 不推荐自己接自己
        assert w in res.message


def test_gg_after_rounds_uses_last_ai_idiom_not_user_last(small_dict):
    game = make_game(small_dict)
    game.play("cyjl")  # AI: 一心一意
    step = game.play("意气风发")  # 用户接 意气风发 → AI 接 发扬光大
    assert step.event == "ai_move" and step.ai_idiom == "发扬光大"

    res = game.play("GG")  # 大小写不敏感
    assert res.event == "gg" and res.active is False
    assert res.last_ai_idiom == "发扬光大"
    for w in res.suggestions:
        assert game.entries[w].first_char == "大" or game.entries[w].first_syl == "da"

    # 结束后再发普通文本或 gg 不会继续对局
    idle = game.play("一心一意")
    assert idle.event == "idle" and idle.active is False


def test_session_ttl_expires(small_dict):
    game = make_game(small_dict, session_ttl=0.05)
    game.play("cyjl")
    assert game.is_active() is True
    time.sleep(0.08)
    assert game.is_active() is False


# ---------------- FastAPI 集成测试 ----------------


class CountingPipeline:
    def __init__(self, settings):
        self.settings = settings
        self.calls: list[str] = []

    def rewrite(self, text: str):
        from app.schemas import RewriteResponse

        self.calls.append(text)
        return RewriteResponse(
            input=text,
            normalized_query="认真",
            rewritten="他做事一丝不苟。",
            idiom="一丝不苟",
            used_idiom=True,
        )

    def health(self):
        return {"status": "ok"}

    def close(self):
        pass


@pytest.fixture
def game_client(small_dict):
    from app.config import Settings

    settings = Settings(
        siliconflow_api_key="k",
        idiom_data_path=small_dict,
        log_level="WARNING",
    )
    holder: dict[str, CountingPipeline] = {}

    def factory(s):
        p = CountingPipeline(s)
        holder["pipeline"] = p
        return p

    app = create_app(
        settings=settings,
        pipeline_factory=factory,
        game_factory=lambda s: IdiomChainGame(small_dict, rng=FixedRng()),
    )
    with TestClient(app) as client:
        yield client, holder


def test_rewrite_routes_cyjl_chain_and_gg_then_recovers(game_client):
    client, holder = game_client
    r1 = client.post("/rewrite", json={"text": "cyjl"}).json()
    assert r1["mode"] == "game" and r1["game_event"] == "start"
    assert r1["game_active"] is True and r1["idiom"] == "一心一意"
    assert holder["pipeline"].calls == []

    # 接不上的词返回纠错提示，且仍处于游戏中，不会误触发改写
    bad = client.post("/rewrite", json={"text": "心口不一"}).json()
    assert bad["mode"] == "game" and bad["game_event"] == "user_wrong"
    assert bad["game_active"] is True
    assert holder["pipeline"].calls == []

    # 正确接龙 → AI 继续
    ok = client.post("/rewrite", json={"text": "意气风发"}).json()
    assert ok["game_event"] == "ai_move" and ok["game_active"] is True
    assert ok["idiom"] == "发扬光大"

    # gg 结束并给出 4 个提示
    gg = client.post("/rewrite", json={"text": "gg"}).json()
    assert gg["game_event"] == "gg" and gg["game_active"] is False
    assert gg["suggestions"] and len(gg["suggestions"]) == 4

    # 游戏结束后恢复普通改写
    normal = client.post("/rewrite", json={"text": "他做事特别认真"}).json()
    assert normal["mode"] == "rewrite"
    assert holder["pipeline"].calls == ["他做事特别认真"]


def test_game_works_even_when_pipeline_unavailable(small_dict):
    from app.config import Settings
    from app.pipeline import PipelineNotReady

    settings = Settings(siliconflow_api_key="k", idiom_data_path=small_dict, log_level="WARNING")
    app = create_app(
        settings=settings,
        pipeline_factory=lambda s: (_ for _ in ()).throw(PipelineNotReady("未建索引")),
        game_factory=lambda s: IdiomChainGame(small_dict, rng=FixedRng()),
    )
    with TestClient(app) as client:
        r = client.post("/rewrite", json={"text": "cyjl"})
        assert r.status_code == 200 and r.json()["game_active"] is True
        g = client.post("/game", json={"text": "gg"})
        assert g.status_code == 200 and g.json()["event"] == "gg"
        assert len(g.json()["suggestions"]) == 4
        # 非游戏文本仍提示服务未就绪
        normal = client.post("/rewrite", json={"text": "认真做事"})
        assert normal.status_code == 503


def test_game_endpoint_isolates_sessions(game_client):
    client, _ = game_client
    a = client.post("/game", json={"text": "cyjl", "session_id": "A"}).json()
    assert a["active"] is True
    b = client.post("/game", json={"text": "gg", "session_id": "B"}).json()
    assert b["event"] == "idle"
    a2 = client.post("/game", json={"text": "gg", "session_id": "A"}).json()
    assert a2["event"] == "gg" and a2["active"] is False
