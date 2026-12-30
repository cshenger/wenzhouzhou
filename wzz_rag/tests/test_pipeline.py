from __future__ import annotations

import pytest

from app.embedding import EmbeddingError
from app.llm import LLMError
from app.pipeline import RewritePipeline, clean_normalized_output
from app.validator import WordValidator
from app.vector_store import RetrievedItem


class FakeEmbedding:
    def __init__(self, fail: bool = False):
        self.fail = fail
        self.calls: list[str] = []
        self.batch_calls = 0

    def embed_one(self, text: str) -> list[float]:
        return self.embed_batch([text])[0]

    def embed_batch(self, texts) -> list[list[float]]:
        self.batch_calls += 1
        self.calls.extend(texts)
        if self.fail:
            raise EmbeddingError("SiliconFlow 不可用")
        return [[0.1, 0.2, 0.3] for _ in texts]

    def close(self) -> None:
        pass


class FakeStore:
    def __init__(self, results_per_query, count: int = 10):
        self.results_per_query = list(results_per_query)
        self._count = count
        self.calls = 0

    def query(self, query_embedding, n_results=10, where=None):
        idx = min(self.calls, len(self.results_per_query) - 1)
        self.calls += 1
        return self.results_per_query[idx]

    def count(self) -> int:
        return self._count


class FakeLLM:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def chat(self, messages, **kwargs):
        self.calls.append({"messages": list(messages), **kwargs})
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def is_available(self) -> bool:
        return True

    def close(self) -> None:
        pass


def item(word: str, score: float, explanation: str = "", example: str = "") -> RetrievedItem:
    return RetrievedItem(
        id=f"idiom_{word}",
        document=f"{word}：{explanation}",
        metadata={
            "word": word,
            "pinyin": "p",
            "explanation": explanation,
            "derivation": "",
            "example": example,
            "source": "idiom",
        },
        distance=1.0 - score,
        score=score,
    )


VALIDATOR = WordValidator(idioms={"一丝不苟", "画蛇添足", "马马虎虎", "不屑一顾"}, words=set())

PICK_1 = '{"pick": 1}'
PICK_NONE = '{"pick": 0}'
REWRITE_OK = '{"rewritten":"他做事一丝不苟，从不敷衍了事。","reason":"语义贴合"}'
FALLBACK_OK = '{"rewritten":"这个西瓜硕大无比，令人惊叹。","reason":"直接文雅改写"}'
NORMALIZED = "做事认真细致"


def make_pipeline(settings, llm_responses, store_results, embedding_fail=False):
    embedding = FakeEmbedding(fail=embedding_fail)
    store = FakeStore(store_results)
    llm = FakeLLM(llm_responses)
    pipeline = RewritePipeline(settings, embedding, store, llm, VALIDATOR)
    return pipeline, embedding, store, llm


def test_success_dual_recall_merges_and_dedupes(make_settings):
    settings = make_settings()
    pipeline, embedding, store, llm = make_pipeline(
        settings,
        [NORMALIZED, PICK_1, REWRITE_OK],
        [
            [item("一丝不苟", 0.70, "形容认真。", "他做事一丝不苟。"), item("马马虎虎", 0.66, "形容草率。")],
            [item("一丝不苟", 0.68, "形容认真。"), item("画蛇添足", 0.67, "比喻多此一举。")],
        ],
    )
    resp = pipeline.rewrite("他做事特别认真，一点都不马虎。")

    assert resp.used_idiom is True
    assert resp.idiom == "一丝不苟"
    assert resp.rewritten == "他做事一丝不苟，从不敷衍了事。"
    assert resp.fallback is False
    assert resp.embedding_fallback is False
    assert resp.normalized_query == NORMALIZED
    # 双路召回 + 按 word 去重保留最高分 + 降序
    assert [c.word for c in resp.candidates] == ["一丝不苟", "画蛇添足", "马马虎虎"]
    assert resp.candidates[0].score == pytest.approx(0.70)
    assert embedding.calls == ["他做事特别认真，一点都不马虎。", NORMALIZED]
    # 原句与归一化句合并成一次批量 embedding 请求
    assert embedding.batch_calls == 1
    assert store.calls == 2
    # normalize + select + rewrite 三次 LLM 调用
    assert len(llm.calls) == 3
    assert llm.calls[0]["think"] is False and llm.calls[0]["format_json"] is False
    assert llm.calls[1]["think"] is False and llm.calls[1]["format_json"] is True
    assert llm.calls[2]["think"] is False and llm.calls[2]["format_json"] is True
    assert llm.calls[1]["max_tokens"] == settings.ollama_max_tokens_select
    assert llm.calls[2]["max_tokens"] == settings.ollama_max_tokens_rewrite
    # 选词 prompt 包含候选列表与编号说明
    select_msgs = llm.calls[1]["messages"]
    assert "一丝不苟" in select_msgs[1]["content"]
    assert "画蛇添足" in select_msgs[1]["content"]
    assert "pick" in select_msgs[0]["content"]
    # 改写 prompt 指定了成语
    rewrite_msgs = llm.calls[2]["messages"]
    assert "成语：一丝不苟" in rewrite_msgs[1]["content"]


def test_select_bad_json_retried_then_success(make_settings):
    settings = make_settings()
    pipeline, _, _, llm = make_pipeline(
        settings,
        [NORMALIZED, "抱歉，我无法确定。", PICK_1, REWRITE_OK],
        [[item("一丝不苟", 0.9, "形容认真。")]],
    )
    resp = pipeline.rewrite("他做事特别认真。")
    assert resp.used_idiom is True and resp.fallback is False
    assert len(llm.calls) == 4
    retry_msgs = llm.calls[2]["messages"]
    assert retry_msgs[-2]["role"] == "assistant"
    assert retry_msgs[-1]["role"] == "user" and "不合格" in retry_msgs[-1]["content"]
    assert "pick" in retry_msgs[-1]["content"]


def test_select_out_of_range_retried_with_chinese_hint(make_settings):
    settings = make_settings()
    pipeline, _, _, llm = make_pipeline(
        settings,
        [NORMALIZED, '{"pick": 9}', PICK_1, REWRITE_OK],
        [[item("一丝不苟", 0.9, "形容认真。")]],
    )
    resp = pipeline.rewrite("他做事特别认真。")
    assert resp.used_idiom is True
    corrective = llm.calls[2]["messages"][-1]["content"]
    assert "超出候选范围" in corrective


def test_select_failure_twice_triggers_fallback(make_settings):
    settings = make_settings()
    pipeline, _, _, llm = make_pipeline(
        settings,
        [NORMALIZED, "我不知道", "我还是不知道", FALLBACK_OK],
        [[item("一丝不苟", 0.9, "形容认真。")]],
    )
    resp = pipeline.rewrite("这个西瓜真大啊！")
    assert resp.fallback is True
    assert resp.used_idiom is False
    assert resp.idiom is None
    assert resp.rewritten == "这个西瓜硕大无比，令人惊叹。"
    assert resp.reason == "直接文雅改写"
    assert len(llm.calls) == 4  # normalize + 2 次 select + 1 次 fallback


def test_pick_none_uses_fallback_without_fallback_flag(make_settings):
    """模型主动选 0（候选都不合适）：直接文雅改写，不是异常回退。"""
    settings = make_settings()
    pipeline, _, _, llm = make_pipeline(
        settings,
        [NORMALIZED, PICK_NONE, FALLBACK_OK],
        [[item("一丝不苟", 0.9, "形容认真。")]],
    )
    resp = pipeline.rewrite("今天天气不错。")
    assert resp.fallback is False
    assert resp.used_idiom is False
    assert resp.idiom is None
    assert resp.rewritten == "这个西瓜硕大无比，令人惊叹。"
    assert len(llm.calls) == 3  # normalize + select + fallback，没有成语改写调用


def test_empty_candidates_go_straight_to_fallback(make_settings):
    settings = make_settings()
    pipeline, _, store, llm = make_pipeline(
        settings,
        [NORMALIZED, FALLBACK_OK],
        [[]],
    )
    resp = pipeline.rewrite("今天天气不错。")
    assert resp.fallback is True and resp.used_idiom is False
    assert resp.candidates == []
    assert len(llm.calls) == 2  # normalize + fallback，没有选词调用
    assert llm.calls[1]["format_json"] is True
    assert llm.calls[1]["messages"][1]["content"].find("今天天气不错") >= 0


def test_normalize_failure_degrades_to_original_query(make_settings):
    settings = make_settings()
    pipeline, embedding, store, llm = make_pipeline(
        settings,
        [LLMError("归一化超时"), PICK_1, REWRITE_OK],
        [[item("一丝不苟", 0.9, "形容认真。")]],
    )
    resp = pipeline.rewrite("他做事特别认真。")
    assert resp.normalized_query == "他做事特别认真。"
    assert embedding.calls == ["他做事特别认真。"]  # 只做单路召回
    assert store.calls == 1
    assert resp.used_idiom is True


def test_embedding_failure_is_not_silently_degraded(make_settings):
    settings = make_settings()
    pipeline, _, _, llm = make_pipeline(
        settings,
        [NORMALIZED],
        [[item("一丝不苟", 0.9, "形容认真。")]],
        embedding_fail=True,
    )
    with pytest.raises(EmbeddingError):
        pipeline.rewrite("他做事特别认真。")
    assert len(llm.calls) == 1  # 仅归一化调用


def test_fallback_unparseable_twice_keeps_original(make_settings):
    settings = make_settings()
    pipeline, _, _, _ = make_pipeline(
        settings,
        [NORMALIZED, "x", "x", "{broken", "{broken"],
        [[item("一丝不苟", 0.9, "形容认真。")]],
    )
    resp = pipeline.rewrite("这个西瓜真大啊！")
    assert resp.fallback is True
    assert resp.rewritten == "这个西瓜真大啊！"
    assert "保留原句" in resp.reason


def test_fallback_plain_text_is_used_when_json_fails(make_settings):
    settings = make_settings()
    pipeline, _, _, _ = make_pipeline(
        settings,
        [NORMALIZED, "x", "x", "这个西瓜硕大无比。", "这个西瓜硕大无比。"],
        [[item("一丝不苟", 0.9, "形容认真。")]],
    )
    resp = pipeline.rewrite("这个西瓜真大啊！")
    assert resp.fallback is True
    assert resp.rewritten == "这个西瓜硕大无比。"


def test_fallback_llm_error_propagates(make_settings):
    settings = make_settings()
    pipeline, _, _, _ = make_pipeline(
        settings,
        [NORMALIZED, "x", "x", LLMError("Ollama 挂了")],
        [[item("一丝不苟", 0.9, "形容认真。")]],
    )
    with pytest.raises(LLMError):
        pipeline.rewrite("这个西瓜真大啊！")


def test_select_llm_error_goes_to_fallback(make_settings):
    settings = make_settings()
    pipeline, _, _, llm = make_pipeline(
        settings,
        [NORMALIZED, LLMError("select 超时"), FALLBACK_OK],
        [[item("一丝不苟", 0.9, "形容认真。")]],
    )
    resp = pipeline.rewrite("他做事特别认真。")
    assert resp.fallback is True
    assert resp.rewritten == "这个西瓜硕大无比，令人惊叹。"
    assert len(llm.calls) == 3


def test_rewrite_llm_error_goes_to_fallback(make_settings):
    settings = make_settings()
    pipeline, _, _, llm = make_pipeline(
        settings,
        [NORMALIZED, PICK_1, LLMError("rewrite 超时"), FALLBACK_OK],
        [[item("一丝不苟", 0.9, "形容认真。")]],
    )
    resp = pipeline.rewrite("他做事特别认真。")
    assert resp.fallback is True
    assert resp.rewritten == "这个西瓜硕大无比，令人惊叹。"
    assert len(llm.calls) == 4


def test_candidates_truncated_to_max_candidates(make_settings):
    settings = make_settings(max_candidates=2)
    items = [item("一丝不苟", 0.70, "a"), item("画蛇添足", 0.68, "b"), item("马马虎虎", 0.67, "c")]
    pipeline, _, _, llm = make_pipeline(settings, [NORMALIZED, PICK_1, REWRITE_OK], [items])
    resp = pipeline.rewrite("他做事特别认真。")
    assert len(resp.candidates) == 2
    # 选词 prompt 里也只有 2 条候选
    user_msg = llm.calls[1]["messages"][1]["content"]
    assert "马马虎虎" not in user_msg


def test_low_score_tail_candidates_are_dropped(make_settings):
    """复现 badcase：归一化候选 0.63+，原句尾部噪声 0.44（如 傻头傻脑）不应送入选词。"""
    settings = make_settings()
    items = [
        item("愚昧无知", 0.675, "形容又愚笨又没有知识。"),
        item("愚不可及", 0.662, "愚蠢得别人比不上。形容极其愚笨。"),
        item("傻头傻脑", 0.438, "形容思想糊涂，愚笨痴呆。"),
    ]
    rewrite_ok = '{"rewritten":"从未见过如此愚昧无知之人。","reason":"贬低愚昧"}'
    pipeline, _, _, llm = make_pipeline(settings, [NORMALIZED, PICK_1, rewrite_ok], [items])
    resp = pipeline.rewrite("我从来没见过像你这么弱智的")
    assert [c.word for c in resp.candidates] == ["愚昧无知", "愚不可及"]
    assert resp.idiom == "愚昧无知"
    select_msg = llm.calls[1]["messages"][1]["content"]
    assert "傻头傻脑" not in select_msg


def test_variant_candidates_are_downranked(make_settings):
    """释义以「同XXX”。」结尾的异形词/生僻变体排序降权，原始 score 如实返回。"""
    settings = make_settings()
    variant = item("见所不见", 0.46, "看到从来没有看到过的。形容事物十分稀罕。同见所未见”。")
    canonical = item("一丝不苟", 0.45, "形容做事认真细致。")
    pipeline, _, _, _ = make_pipeline(
        settings, [NORMALIZED, PICK_1, REWRITE_OK], [[variant, canonical]]
    )
    resp = pipeline.rewrite("他做事特别认真。")
    assert [c.word for c in resp.candidates] == ["一丝不苟", "见所不见"]
    assert resp.candidates[0].score == pytest.approx(0.45)
    assert resp.candidates[1].score == pytest.approx(0.46)
    assert resp.idiom == "一丝不苟"


def test_near_variant_candidates_are_deduped(make_settings):
    """近形异体词只保留一条：言而无信(带例句) 优先于 言而不信。"""
    settings = make_settings()
    items = [
        item("言而无信", 0.693, "说话不算数，没有信用。", example="老孙若不与你，恐人说我～。"),
        item("言而不信", 0.642, "说话不讲信用。"),
        item("轻诺寡信", 0.629, "轻易答应人家要求的，一定很少守信用。"),
    ]
    rewrite_ok = '{"rewritten":"他言而无信，答应的事转头就忘。","reason":"批评不守信用"}'
    pipeline, _, _, llm = make_pipeline(
        settings, [NORMALIZED, PICK_1, rewrite_ok], [items]
    )
    resp = pipeline.rewrite("他说话不算数，答应的事转头就忘。")
    assert [c.word for c in resp.candidates] == ["言而无信", "轻诺寡信"]
    assert resp.idiom == "言而无信"
    select_msg = llm.calls[1]["messages"][1]["content"]
    assert "言而不信" not in select_msg


def test_near_variant_keeps_candidate_with_example(make_settings):
    """心旷神飞（无例句的异形变体）与 心旷神怡 同时出现时，保留带例句的常用词条。"""
    settings = make_settings()
    items = [
        item("心旷神飞", 0.70, "犹言心境愉悦，飘飘欲仙。"),
        item("心旷神怡", 0.64, "心境开阔，精神愉快。", example="见万顷银涛，～。"),
    ]
    rewrite_ok = '{"rewritten":"此处风景令人心旷神怡。","reason":"保留称赞语气"}'
    pipeline, _, _, _ = make_pipeline(settings, [NORMALIZED, PICK_1, rewrite_ok], [items])
    resp = pipeline.rewrite("这里的风景特别好，让人心情特别舒畅。")
    assert [c.word for c in resp.candidates] == ["心旷神怡"]
    assert resp.idiom == "心旷神怡"


def test_candidate_without_word_metadata_falls_back_to_document(make_settings):
    settings = make_settings()
    weird = RetrievedItem(
        id="idiom_x",
        document="一丝不苟：形容认真。",
        metadata={},
        distance=0.2,
        score=0.8,
    )
    pipeline, _, _, _ = make_pipeline(settings, [NORMALIZED, PICK_1, REWRITE_OK], [[weird]])
    resp = pipeline.rewrite("他做事特别认真。")
    assert resp.candidates[0].word == "一丝不苟"


def test_health_ok_and_degraded(make_settings):
    settings = make_settings()
    pipeline, _, store, _ = make_pipeline(settings, [], [[]])
    info = pipeline.health()
    assert info["status"] == "ok"
    assert info["indexed_count"] == 10
    assert info["ollama_available"] is True

    store._count = 0
    info = pipeline.health()
    assert info["status"] == "degraded"
    assert "build_index" in info["detail"]


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("做事认真细致", "做事认真细致"),
        ("“做事认真细致”。", "做事认真细致"),
        ("归一化：做事认真细致", "做事认真细致"),
        ("交际意图：做事认真细致。", "做事认真细致"),
        ("输出：做事认真细致", "做事认真细致"),
        ("第一行\n第二行", "第一行"),
        ("```\n做事认真细致\n```", "做事认真细致"),
        ("", "回退文本"),
        ("   \n  ", "回退文本"),
    ],
)
def test_clean_normalized_output(raw, expected):
    assert clean_normalized_output(raw, fallback="回退文本") == expected


def test_clean_normalized_output_caps_length():
    out = clean_normalized_output("长" * 100, fallback="x")
    assert len(out) == 40


def test_question_with_low_confidence_skips_select(make_settings):
    """复现 badcase：快递问句召回 top1 只有 0.505，不交给 2B 选词（会选寻消问息/指日可待）。"""
    settings = make_settings()
    fb = '{"rewritten":"敢问此件快递预计何时送达？","reason":"保留询问语气"}'
    pipeline, _, _, llm = make_pipeline(
        settings,
        [NORMALIZED, fb],
        [
            [
                item("欲速不达", 0.505, "想求快速，反而不能达到目的。"),
                item("寻消问息", 0.488, "打听消息。"),
            ]
        ],
    )
    resp = pipeline.rewrite("这个快递什么时候能到啊？")
    assert resp.used_idiom is False and resp.idiom is None
    assert resp.fallback is False
    assert resp.rewritten == "敢问此件快递预计何时送达？"
    assert len(llm.calls) == 2  # normalize + fallback，没有选词调用
    assert resp.candidates


def test_question_between_055_and_065_skips_select(make_settings):
    """普通询问句 top1 在 0.55~0.65 之间（如 0.576 的 询根问底）也属于字面噪声，直接跳过选词。"""
    settings = make_settings()
    fb = '{"rewritten":"他昨日未到校，闻说抱恙，不知如今安否？","reason":"保留询问语气"}'
    pipeline, _, _, llm = make_pipeline(
        settings,
        [NORMALIZED, fb],
        [[item("询根问底", 0.576, "指询问事情的详细原委，问个水落石出。")]],
    )
    resp = pipeline.rewrite("他昨天没来上课，听说是生病了，你知道他现在怎么样了吗？")
    assert resp.used_idiom is False and resp.idiom is None
    assert resp.fallback is False
    assert len(llm.calls) == 2  # normalize + fallback，没有选词调用


def test_question_with_high_confidence_still_uses_idiom(make_settings):
    """反问/质问句如果有高置信度候选（如 厚颜无耻 0.70），仍走选词 + 成语改写。"""
    settings = make_settings()
    rw = '{"rewritten":"你怎会如此厚颜无耻？","reason":"保留质问语气"}'
    pipeline, _, _, llm = make_pipeline(
        settings,
        [NORMALIZED, PICK_1, rw],
        [[item("厚颜无耻", 0.70, "形容人脸皮厚，不知羞耻。")]],
    )
    resp = pipeline.rewrite("你怎么这么不要脸？")
    assert resp.used_idiom is True and resp.idiom == "厚颜无耻"
    assert resp.rewritten == "你怎会如此厚颜无耻？"
    assert len(llm.calls) == 3


def test_request_with_low_confidence_skips_select(make_settings):
    settings = make_settings()
    fb = '{"rewritten":"烦请将窗户关一下，多谢。","reason":"保留请求语气"}'
    pipeline, _, _, llm = make_pipeline(
        settings,
        [NORMALIZED, fb],
        [[item("闭门塞户", 0.52, "关上门户。")]],
    )
    resp = pipeline.rewrite("帮我把窗户关一下，谢谢。")
    assert resp.used_idiom is False and len(llm.calls) == 2
    assert resp.rewritten == "烦请将窗户关一下，多谢。"


def test_non_chinese_input_returns_original_without_calls(make_settings):
    """复现 badcase：输入 cls（纯英文）被当成句子改写并选了「含糊不明」，应原文直接返回。"""
    settings = make_settings()
    pipeline, embedding, store, llm = make_pipeline(settings, [], [])
    for text in ("cls", "Hello, world!", "12345", "😀"):
        resp = pipeline.rewrite(text)
        assert resp.rewritten == text
        assert resp.normalized_query == text
        assert resp.used_idiom is False and resp.idiom is None
        assert resp.candidates == []
        assert resp.fallback is False
    # 不调用任何模型与向量检索
    assert llm.calls == []
    assert embedding.calls == []
    assert store.calls == 0


def test_refusal_normalization_returns_original(make_settings):
    """归一化模型判定看不懂（拒答话术）时，不再继续选词，原文返回。"""
    settings = make_settings()
    refusal = '抱歉，我无法确定您提到的"cls"具体指什么。这个词可能不是完整或清晰的句子'
    pipeline, embedding, store, llm = make_pipeline(settings, [refusal], [])
    text = "阿巴阿巴阿巴"
    resp = pipeline.rewrite(text)
    assert resp.rewritten == text
    assert resp.used_idiom is False and resp.idiom is None
    assert resp.candidates == []
    assert resp.fallback is False
    # 只调用了一次归一化，没有选词/改写，也没有走向量检索
    assert len(llm.calls) == 1
    assert embedding.calls == []
    assert store.calls == 0


def test_reported_narrative_skips_normalize_and_select(make_settings):
    """复现 badcase：某人说鸿茅药酒虚假宣传然后被警方逮捕。

    转述事实的叙事句不能交给 2B 归一化（会篡改成「散布虚假信息」并丢掉品牌名），
    召回置信度低时也不选词，直接用「忠实转述」prompt 改写。
    """
    settings = make_settings()
    fb = (
        '{"rewritten":"此人称鸿茅药酒虚假宣传且可能致病，'
        '其后被内蒙古警方跨省逮捕。","reason":"如实转述"}'
    )
    pipeline, _, _, llm = make_pipeline(
        settings,
        [fb],
        [
            [
                item("江湖骗子", 0.538, "指四处行骗的人。"),
                item("流言惑众", 0.510, "指制造谣言以迷惑群众。"),
            ]
        ],
    )
    text = "这个人说鸿茅药酒虚假宣传而且可能致病，然后就被内蒙古警方请去跨省逮捕了"
    resp = pipeline.rewrite(text)
    assert resp.used_idiom is False and resp.idiom is None
    assert resp.fallback is False
    # 归一化被跳过，normalized_query 原样返回原句
    assert resp.normalized_query == text
    assert resp.rewritten == "此人称鸿茅药酒虚假宣传且可能致病，其后被内蒙古警方跨省逮捕。"
    assert "鸿茅药酒" in resp.rewritten
    # 只调用一次 LLM：既没有归一化，也没有选词，直接走事实转述改写
    assert len(llm.calls) == 1
    assert "只换说法，不改事实" in llm.calls[0]["messages"][0]["content"]
    assert resp.candidates


def test_reported_narrative_high_confidence_still_uses_idiom(make_settings):
    """转述叙事句如果召回置信度足够高（>=0.65），仍交给选词 + 成语改写。"""
    settings = make_settings()
    rw = '{"rewritten":"彼举报公司偷税漏税，一丝不苟，其后被当地警方拘去。","reason":"如实转述"}'
    pipeline, _, _, llm = make_pipeline(
        settings,
        [PICK_1, rw],
        [[item("一丝不苟", 0.70, "形容做事十分认真、细致。")]],
    )
    resp = pipeline.rewrite("他举报公司偷税漏税，后来被当地警方带走了。")
    assert resp.used_idiom is True and resp.idiom == "一丝不苟"
    # 跳过归一化后：选词 + 改写两次调用
    assert len(llm.calls) == 2


def test_statement_turned_question_retries_in_fallback(make_settings):
    """陈述句被改写成疑问句（如「他最近运气如何？」）要被 question_form_added 拦下重试。"""
    settings = make_settings()
    bad = '{"rewritten":"他近来运气如何？","reason":"x"}'
    good = '{"rewritten":"他近来时运不济，诸事皆不顺遂。","reason":"保留陈述语气"}'
    pipeline, _, _, llm = make_pipeline(
        settings,
        [NORMALIZED, PICK_NONE, bad, good],
        [[item("怨天尤人", 0.70, "抱怨上天，责怪别人。")]],
    )
    resp = pipeline.rewrite("他最近运气不太好，做什么都不顺。")
    assert resp.used_idiom is False and resp.fallback is False
    assert resp.rewritten == "他近来时运不济，诸事皆不顺遂。"
    corrective = llm.calls[-1]["messages"][-1]["content"]
    assert "疑问句" in corrective


def test_question_form_lost_retries_then_succeeds(make_settings):
    """复现 badcase：疑问句被改写成陈述句「指日可待了。」必须被拦下重试。"""
    settings = make_settings()
    bad = '{"rewritten":"指日可待了。","reason":"期待"}'
    good = '{"rewritten":"此件快递指日可待，敢问具体何时送达？","reason":"保留询问语气"}'
    pipeline, _, _, llm = make_pipeline(
        settings,
        [NORMALIZED, PICK_1, bad, good],
        [[item("指日可待", 0.70, "为期不远，不久就可以实现。")]],
    )
    resp = pipeline.rewrite("这个快递什么时候能到啊？")
    assert resp.used_idiom is True and resp.idiom == "指日可待"
    assert resp.rewritten.endswith("？")
    corrective = llm.calls[3]["messages"][-1]["content"]
    assert "疑问" in corrective


def test_question_fallback_keeps_question_form(make_settings):
    settings = make_settings()
    bad = '{"rewritten":"指日可待了。","reason":"x"}'
    good = '{"rewritten":"敢问此件快递预计何时送达？","reason":"保留询问语气"}'
    pipeline, _, _, llm = make_pipeline(
        settings,
        [NORMALIZED, PICK_NONE, bad, good],
        [[item("指日可待", 0.70, "为期不远，不久就可以实现。")]],
    )
    resp = pipeline.rewrite("这个快递什么时候能到啊？")
    assert resp.fallback is False and resp.used_idiom is False
    assert resp.rewritten == "敢问此件快递预计何时送达？"
    assert len(llm.calls) == 4


def test_idiom_not_in_rewritten_retries_then_succeeds(make_settings):
    settings = make_settings()
    bad = '{"rewritten":"我根本看不上你。","reason":"轻视"}'
    good = '{"rewritten":"对你这种言论，我不屑一顾。","reason":"轻视"}'
    pipeline, _, _, llm = make_pipeline(
        settings,
        [NORMALIZED, PICK_1, bad, good],
        [[item("不屑一顾", 0.65, "认为不值得一看")]],
    )

    resp = pipeline.rewrite("我从来没见过像你这么弱智的")
    assert resp.used_idiom is True and resp.idiom == "不屑一顾"
    assert "不屑一顾" in resp.rewritten
    assert len(llm.calls) == 4  # normalize + select + 2 次改写
    corrective = llm.calls[3]["messages"][-1]["content"]
    assert "没有原样出现" in corrective and "不屑一顾" in corrective


def test_idiom_not_in_rewritten_twice_falls_back(make_settings):
    settings = make_settings()
    bad = '{"rewritten":"我根本看不上你。","reason":"轻视"}'
    fb = '{"rewritten":"对你的言行，我实在难以苟同。","reason":"直接改写"}'
    pipeline, _, _, llm = make_pipeline(
        settings,
        [NORMALIZED, PICK_1, bad, bad, fb],
        [[item("不屑一顾", 0.65, "认为不值得一看")]],
    )

    resp = pipeline.rewrite("我从来没见过像你这么弱智的")
    assert resp.fallback is True and resp.used_idiom is False and resp.idiom is None
    assert resp.rewritten == "对你的言行，我实在难以苟同。"
    assert len(llm.calls) == 5
