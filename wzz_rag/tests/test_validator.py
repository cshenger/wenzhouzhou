from __future__ import annotations

import json

import pytest

from app.validator import (
    LLMJSONError,
    WordSetError,
    WordValidator,
    is_none_idiom,
    parse_llm_json,
    parse_pick,
    validate_fallback_output,
    validate_idiom_rewrite,
    validate_rank_output,
)


# ---------------------------------------------------------------- parse_llm_json
def test_parse_plain_json():
    assert parse_llm_json('{"idiom":"一丝不苟","rewritten":"x","reason":"y"}')["idiom"] == "一丝不苟"


def test_parse_fenced_json():
    raw = '好的，结果如下：\n```json\n{"idiom":"NONE","rewritten":"这个西瓜硕大无比。","reason":"无合适候选"}\n```\n希望有帮助'
    data = parse_llm_json(raw)
    assert data["idiom"] == "NONE"


def test_parse_json_embedded_in_text():
    raw = '输出：{"idiom":"画蛇添足","rewritten":"多此一举，犹如画蛇添足。","reason":"贴合"} 以上。'
    data = parse_llm_json(raw)
    assert data["rewritten"] == "多此一举，犹如画蛇添足。"


def test_parse_json_with_braces_in_strings():
    raw = '{"idiom":"NONE","rewritten":"他说{你好}，然后走了。","reason":"含花括号"}'
    data = parse_llm_json(raw)
    assert data["rewritten"] == "他说{你好}，然后走了。"


def test_parse_skips_broken_object_and_finds_valid_one():
    raw = '{这不是JSON} 然后 {"idiom":"NONE","rewritten":"好的。","reason":"ok"}'
    data = parse_llm_json(raw)
    assert data["rewritten"] == "好的。"


@pytest.mark.parametrize("raw", ["", "   ", "完全不是 JSON", "```json\n{broken\n```", "[1,2,3]"])
def test_parse_invalid_raises(raw):
    with pytest.raises(LLMJSONError):
        parse_llm_json(raw)


# ---------------------------------------------------------------- WordValidator
def test_validator_from_file(tmp_path):
    path = tmp_path / "word_set.json"
    path.write_text(
        json.dumps({"idioms": ["一丝不苟", "画蛇添足"], "words": ["斟酌"]}, ensure_ascii=False),
        encoding="utf-8",
    )
    v = WordValidator.from_file(path)
    assert v.size == 3
    assert v.is_valid("一丝不苟")
    assert v.is_valid("斟酌")
    assert not v.is_valid("不存在的成语")


def test_validator_accepts_plain_list(tmp_path):
    path = tmp_path / "word_set.json"
    path.write_text(json.dumps(["一丝不苟"], ensure_ascii=False), encoding="utf-8")
    v = WordValidator.from_file(path)
    assert v.idioms == {"一丝不苟"}


def test_validator_missing_file(tmp_path):
    with pytest.raises(WordSetError, match="不存在"):
        WordValidator.from_file(tmp_path / "missing.json")


def test_validator_empty_file(tmp_path):
    path = tmp_path / "word_set.json"
    path.write_text(json.dumps({"idioms": [], "words": []}), encoding="utf-8")
    with pytest.raises(WordSetError, match="为空"):
        WordValidator.from_file(path)


# ---------------------------------------------------------------- 校验逻辑
@pytest.fixture
def validator():
    return WordValidator(idioms={"一丝不苟", "画蛇添足"}, words={"斟酌"})


def test_validate_success_with_idiom(validator):
    outcome = validate_rank_output(
        {"idiom": "一丝不苟", "rewritten": "他做事一丝不苟。", "reason": "贴合"},
        validator,
        candidates=["一丝不苟", "画蛇添足"],
    )
    assert outcome.ok and outcome.used_idiom and outcome.idiom == "一丝不苟"


def test_validate_none_idiom(validator):
    outcome = validate_rank_output(
        {"idiom": "NONE", "rewritten": "这个西瓜硕大无比。", "reason": "都不合适"},
        validator,
    )
    assert outcome.ok and not outcome.used_idiom and outcome.idiom is None


@pytest.mark.parametrize("token", ["none", "None", "NONE", "无", "", None, "「NONE」"])
def test_none_tokens(validator, token):
    assert is_none_idiom(token)
    data = {"idiom": token, "rewritten": "文雅改写。", "reason": ""}
    outcome = validate_rank_output(data, validator)
    assert outcome.ok and not outcome.used_idiom


def test_validate_rejects_idiom_not_in_word_set(validator):
    outcome = validate_rank_output(
        {"idiom": "莫须有", "rewritten": "某事。", "reason": ""},
        validator,
        candidates=["一丝不苟"],
    )
    assert not outcome.ok
    assert any("idiom_not_in_word_set" in e for e in outcome.errors)


def test_validate_rejects_empty_rewritten(validator):
    outcome = validate_rank_output({"idiom": "NONE", "rewritten": "  ", "reason": ""}, validator)
    assert not outcome.ok
    assert "rewritten_empty" in outcome.errors


def test_validate_warns_when_idiom_not_in_candidates(validator):
    outcome = validate_rank_output(
        {"idiom": "画蛇添足", "rewritten": "此举犹如画蛇添足，多此一举。", "reason": ""},
        validator,
        candidates=["一丝不苟"],
    )
    assert outcome.ok
    assert any("idiom_not_in_candidates" in w for w in outcome.warnings)


def test_validate_words_are_accepted(validator):
    outcome = validate_rank_output(
        {"idiom": "斟酌", "rewritten": "此事还需斟酌。", "reason": ""}, validator
    )
    assert outcome.ok and outcome.idiom == "斟酌"


def test_validate_non_dict():
    outcome = validate_rank_output(None, WordValidator())
    assert not outcome.ok


def test_validate_fallback_output():
    ok = validate_fallback_output({"rewritten": "这个西瓜硕大无比。", "reason": "ok"})
    assert ok.ok and ok.rewritten == "这个西瓜硕大无比。"
    bad = validate_fallback_output({"rewritten": ""})
    assert not bad.ok and "rewritten_empty" in bad.errors


def test_validate_rejects_idiom_not_used_in_rewritten(validator):
    """复现用户 badcase：idiom 合法，但改写句里只是近义白话、没用到成语本身。"""
    outcome = validate_rank_output(
        {"idiom": "不屑一顾", "rewritten": "我根本看不上你。", "reason": "表达轻视"},
        WordValidator(idioms={"不屑一顾"}, words=set()),
        candidates=["不屑一顾"],
    )
    assert not outcome.ok
    assert any(e.startswith("idiom_not_in_rewritten") for e in outcome.errors)
    # 纠正后通过
    ok = validate_rank_output(
        {"idiom": "不屑一顾", "rewritten": "对你这种言论，我不屑一顾。", "reason": "表达轻视"},
        WordValidator(idioms={"不屑一顾"}, words=set()),
    )
    assert ok.ok and ok.used_idiom and ok.idiom == "不屑一顾"


def test_validate_reason_incomplete_only_warns(validator):
    outcome = validate_rank_output(
        {"idiom": "一丝不苟", "rewritten": "他做事一丝不苟。", "reason": "原句强调认真，与"},
        validator,
    )
    assert outcome.ok
    assert "reason_incomplete" in outcome.warnings


def test_describe_errors_question():
    from app.validator import describe_errors

    text = describe_errors(["question_form_lost"])
    assert "疑问" in text and "问号" in text


def test_is_question_like():
    from app.validator import is_question_like

    assert is_question_like("这个快递什么时候能到啊？")
    assert is_question_like("你中午想吃什么？")
    assert is_question_like("能不能麻烦你把这份文件打印一下？")
    assert is_question_like("他昨天没来上课，你知道他现在怎么样了吗？")
    assert not is_question_like("他做事一丝不苟。")
    assert not is_question_like("我从未见过如此厚颜无耻之人。")
    # 陈述句里含「什么/如何/不怎么/哪里」不算疑问句
    assert not is_question_like("他最近运气不太好，做什么都不顺。")
    assert not is_question_like("这件事我会尽力而为，但结果如何不敢保证。")
    assert not is_question_like("我今天不怎么舒服。")
    assert not is_question_like("这哪里说得过去，真是违背了承诺！")
    assert not is_question_like("")


def test_has_question_form_strict():
    from app.validator import has_question_form

    assert has_question_form("这个快递什么时候能到啊？")
    assert has_question_form("你中午想吃什么？")
    assert has_question_form("他病了吗")
    assert has_question_form("此事果真如此么。")
    # 陈述句里含「怎么/哪里」等词但没有疑问形式，不算疑问句
    assert not has_question_form("你怎么总答非所问，还不快走人。")
    assert not has_question_form("这哪里说得过去，真是违背了承诺！")
    assert not has_question_form("商场里的东西真是目不暇接，根本不知道选什么。")
    assert not has_question_form("他做事一丝不苟。")
    assert not has_question_form("")
    # 校验口径：陈述原句 + 含「怎么」的陈述改写，不应误判成 question_form_added
    ok = validate_fallback_output(
        {"rewritten": "你怎么总答非所问，还不快走人。"},
        "这事我也不太清楚，你还是问问别人吧。",
    )
    assert ok.ok


def test_is_request_like():
    from app.validator import is_request_like

    assert is_request_like("帮我把窗户关一下，谢谢。")
    assert is_request_like("能不能麻烦你把这份文件帮我打印一下？")
    assert is_request_like("麻烦你借我支笔")
    assert not is_request_like("他做事一丝不苟。")
    assert not is_request_like("我从来没见过像你这么弱智的")


def test_is_reported_narrative():
    from app.validator import is_reported_narrative

    # 复现 badcase：某人说某产品虚假宣传，然后被警方跨省逮捕 —— 转述事实的叙事句
    assert is_reported_narrative(
        "这个人说鸿茅药酒虚假宣传而且可能致病，然后就被内蒙古警方请去跨省逮捕了"
    )
    assert is_reported_narrative("他举报公司偷税漏税，后来被当地警方带走了。")
    assert is_reported_narrative("她说这家店缺斤少两，结果被店主赶了出来。")
    # 只有言说动词、没有结果/被动标记：不算叙事句
    assert not is_reported_narrative("他说话不算数，答应的事转头就忘。")
    assert not is_reported_narrative("他说话不算数。")
    # 有结果标记但没有言说动词：是评价句，仍走正常选词
    assert not is_reported_narrative("他做了不少坏事，最后终于尝到了苦头。")
    assert not is_reported_narrative("他做事特别认真，一点都不马虎。")
    assert not is_reported_narrative("他答应别人的事，从来都一定办到。")
    # 「说明」「名称」里的「说/称」不算言说动词
    assert not is_reported_narrative("这件事说明他做事不认真，结果被批评了。")
    assert not is_reported_narrative("这个名称太生僻，结果大家都记不住。")
    assert not is_reported_narrative("")


def test_has_chinese_and_refusal():
    from app.validator import has_chinese, looks_like_refusal

    assert has_chinese("这个人说鸿茅药酒虚假宣传")
    assert not has_chinese("cls")
    assert not has_chinese("Hello, world!")
    assert not has_chinese("12345")
    assert not has_chinese("😀😀")
    assert not has_chinese("")
    # 归一化拒答话术（复现 badcase：cls → 「抱歉，我无法确定您提到的"cls"具体指什么…」）
    assert looks_like_refusal('抱歉，我无法确定您提到的"cls"具体指什么。这个词可能不是完整或清晰的句子')
    assert looks_like_refusal("对不起，我无法理解这句话的意思")
    assert looks_like_refusal("无法理解该输入")
    assert looks_like_refusal("这句话可能不是完整的句子")
    # 正常归一化结果不应误判
    assert not looks_like_refusal("陈述自己不清楚并建议对方另问他人")
    assert not looks_like_refusal("表达抱歉之意")
    assert not looks_like_refusal("称赞做事认真细致")
    assert not looks_like_refusal("")


def test_question_form_lost_validation():
    bad = validate_idiom_rewrite(
        {"rewritten": "指日可待了。", "reason": "x"},
        "指日可待",
        "这个快递什么时候能到啊？",
    )
    assert not bad.ok and "question_form_lost" in bad.errors

    good = validate_idiom_rewrite(
        {"rewritten": "此件快递指日可待，敢问具体何时送达？", "reason": "x"},
        "指日可待",
        "这个快递什么时候能到啊？",
    )
    assert good.ok

    # 原句不是疑问句时不限制
    ok2 = validate_idiom_rewrite(
        {"rewritten": "他做事一丝不苟。"}, "一丝不苟", "他做事特别认真。"
    )
    assert ok2.ok

    fb_bad = validate_fallback_output(
        {"rewritten": "指日可待了。"}, "这个快递什么时候能到啊？"
    )
    assert not fb_bad.ok and "question_form_lost" in fb_bad.errors
    fb_ok = validate_fallback_output(
        {"rewritten": "敢问此件快递预计何时送达？"}, "这个快递什么时候能到啊？"
    )
    assert fb_ok.ok

    # 陈述句被改成疑问句也要拦下
    added = validate_fallback_output(
        {"rewritten": "他最近运气如何？"}, "他最近运气不太好，做什么都不顺。"
    )
    assert not added.ok and "question_form_added" in added.errors
    added2 = validate_idiom_rewrite(
        {"rewritten": "他真是无可救药吗？"}, "无可救药", "他真是无可救药。"
    )
    assert not added2.ok and "question_form_added" in added2.errors


def test_rewritten_length_and_markdown_validation():
    from app.validator import describe_errors

    # Markdown 加粗星号直接清洗，不触发重试
    ok = validate_idiom_rewrite(
        {"rewritten": "君其从容以行之，**事缓则圆**。"}, "事缓则圆", "你别着急，慢慢来。"
    )
    assert ok.ok and "*" not in ok.rewritten

    # 短句被扩写成一大段古文 → rewritten_too_long
    long_text = "人生如梦，浮生若梦。光阴似箭，岁月如流。斯时斯地，良辰美景，奈何匆匆。" * 2
    bad = validate_fallback_output(
        {"rewritten": long_text}, "时间过得真快，一转眼就毕业了。"
    )
    assert not bad.ok and any(e.startswith("rewritten_too_long") for e in bad.errors)
    assert "精炼" in describe_errors(bad.errors)

    # 正常长度不误伤
    good = validate_fallback_output(
        {"rewritten": "流光易逝，转瞬之间已卒业矣。"}, "时间过得真快，一转眼就毕业了。"
    )
    assert good.ok

    # 2B 中英混杂乱码 → latin_noise；原句本身带英文时不误伤
    noise = validate_fallback_output(
        {"rewritten": "予今朝晨起甚迟，竟 nearly 误了课程耳。"}, "我今天早上起晚了，差点迟到。"
    )
    assert not noise.ok and "latin_noise" in noise.errors
    assert "英文" in describe_errors(noise.errors)
    keep = validate_fallback_output(
        {"rewritten": "iPhone之价甚昂，吾不忍购。"}, "iPhone 太贵了，我舍不得买。"
    )
    assert keep.ok


def test_person_and_rhetorical_question_validation():
    from app.validator import describe_errors

    # 第三人称叙述被改成第一人称「吾」→ person_mismatch
    bad = validate_idiom_rewrite(
        {"rewritten": "吾行事一丝不苟，毫不懈怠。"}, "一丝不苟", "他做事特别认真。"
    )
    assert not bad.ok and "person_mismatch" in bad.errors
    assert "人称" in describe_errors(bad.errors)

    # 保持第三人称「其/彼」则通过
    ok = validate_idiom_rewrite(
        {"rewritten": "彼行事一丝不苟，毫不懈怠。"}, "一丝不苟", "他做事特别认真。"
    )
    assert ok.ok

    # 句中虽有「其/他」字（其寝其寐/无他念）但开头主语是「吾」→ 仍判人称错
    bad2 = validate_idiom_rewrite(
        {"rewritten": "吾发愤忘食者，其寝其寐，无他念耳。"},
        "发愤忘食",
        "他学习特别刻苦，连吃饭睡觉都顾不上。",
    )
    assert not bad2.ok and "person_mismatch" in bad2.errors

    # 陈述句改写成文言反问修辞（何不/何愁），不触发 question_form_added
    ok2 = validate_fallback_output(
        {"rewritten": "风和日丽，何不携手同游？"}, "今天天气真不错，咱们出去走走吧。"
    )
    assert ok2.ok

    # 请求句改写成文言祈使句（无问号），不触发 question_form_lost
    ok3 = validate_fallback_output(
        {"rewritten": "烦请借君充电器一用。"}, "我手机没电了，能借你的充电器用一下吗？"
    )
    assert ok3.ok


def test_describe_errors_chinese():
    from app.validator import describe_errors

    text = describe_errors([
        "idiom_not_in_word_set: 莫须有",
        "idiom_not_in_rewritten: 不屑一顾",
        "rewritten_empty",
        "json_parse_error: xxx",
    ])
    assert "不在允许的词表" in text
    assert "没有原样出现" in text
    assert "不屑一顾" in text
    assert "rewritten 为空" in text and "JSON" in text


def test_describe_errors_pick():
    from app.validator import describe_errors

    text = describe_errors(["pick_out_of_range: 9", "pick_invalid: 'x'"])
    assert "超出候选范围" in text
    assert "pick 必须是整数编号" in text


@pytest.mark.parametrize(
    "raw,max_pick,expected_pick",
    [
        ('{"pick": 1}', 3, 1),
        ('{"pick": 0}', 3, 0),
        ('{"index": 2}', 3, 2),
        ('{"choice": "3"}', 3, 3),
        ('```json\n{"pick": 2}\n```', 3, 2),
        ("2", 3, 2),
        (" 0 ", 3, 0),
    ],
)
def test_parse_pick_accepts_variants(raw, max_pick, expected_pick):
    pick, error = parse_pick(raw, max_pick)
    assert pick == expected_pick
    assert error == ""


@pytest.mark.parametrize(
    "raw,max_pick,error_prefix",
    [
        ('{"pick": 9}', 3, "pick_out_of_range"),
        ('{"pick": -1}', 3, "pick_out_of_range"),
        ('{"pick": "无"}', 3, "pick_invalid"),
        ('{"pick": true}', 3, "pick_invalid"),
        ("我不知道", 3, "json_parse_error"),
        ("", 3, "json_parse_error"),
        ("4", 3, "pick_out_of_range"),
    ],
)
def test_parse_pick_rejects_invalid(raw, max_pick, error_prefix):
    pick, error = parse_pick(raw, max_pick)
    assert pick is None
    assert error.startswith(error_prefix)


def test_validate_idiom_rewrite():
    bad = validate_idiom_rewrite({"rewritten": "我根本看不上你。", "reason": "轻视"}, "不屑一顾")
    assert not bad.ok
    assert any(e.startswith("idiom_not_in_rewritten") for e in bad.errors)

    empty = validate_idiom_rewrite({"rewritten": "  "}, "不屑一顾")
    assert not empty.ok and "rewritten_empty" in empty.errors

    ok = validate_idiom_rewrite(
        {"rewritten": "对你这种言论，我不屑一顾。", "reason": "轻视"}, "不屑一顾"
    )
    assert ok.ok and ok.used_idiom and ok.idiom == "不屑一顾"
    assert not validate_idiom_rewrite(None, "不屑一顾").ok
