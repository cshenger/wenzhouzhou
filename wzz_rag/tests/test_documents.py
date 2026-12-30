from __future__ import annotations

import json

import pytest

from app.documents import (
    build_document,
    clip_text,
    is_variant_explanation,
    load_index_records,
)

PROJECT_ROOT = __import__("pathlib").Path(__file__).resolve().parent.parent
REAL_IDIOM_PATH = PROJECT_ROOT.parent / "chinese-xinhua" / "data" / "idiom.json"


def _write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture
def sample_files(tmp_path):
    idioms = [
        {
            "word": "一丝不苟",
            "pinyin": "yī sī bù gǒu",
            "explanation": "形容做事十分认真、细致。",
            "derivation": "出自《儒林外史》。",
            "example": "他做事一丝不苟。",
        },
        {"word": "", "explanation": "缺词"},
        {"word": "无释义", "explanation": ""},
        {"word": "一丝不苟", "explanation": "重复条目"},
    ]
    words = [
        {"word": "斟", "pinyin": "zhēn", "explanation": "  斟酌。\n\n 考虑是否合适。 ", "more": "x" * 500},
        {"word": "酌", "pinyin": "zhuó", "explanation": "考虑。"},
    ]
    idiom_path = _write_json(tmp_path / "idiom.json", idioms)
    word_path = _write_json(tmp_path / "word.json", words)
    return idiom_path, word_path


def test_build_document_only_word_and_explanation():
    """embedding 文本只保留 word：explanation，出处/例句不进向量。"""
    assert build_document("一丝不苟", "形容认真。") == "一丝不苟：形容认真。"


def test_load_cleans_placeholder_and_fills_tilde_in_metadata(tmp_path):
    """原始数据里出处/例句常用「无」占位，例句里的 ～ 是成语占位符：metadata 里清洗，document 不含它们。"""
    idioms = [
        {
            "word": "厚颜无耻",
            "pinyin": "hòu yán wú chǐ",
            "explanation": "指人脸皮厚，不知羞耻。",
            "derivation": "无",
            "example": "吾人殊服其～。",
        },
        {
            "word": "事在必行",
            "pinyin": "shì zài bì xíng",
            "explanation": "事情非做不可。",
            "derivation": "无",
            "example": "无",
        },
    ]
    path = _write_json(tmp_path / "idiom.json", idioms)
    records, _ = load_index_records(path)
    by_word = {r.word: r for r in records}

    rec = by_word["厚颜无耻"]
    assert rec.document == "厚颜无耻：指人脸皮厚，不知羞耻。"
    assert rec.derivation == ""
    assert rec.example == "吾人殊服其厚颜无耻。"
    assert rec.metadata()["example"] == "吾人殊服其厚颜无耻。"

    rec2 = by_word["事在必行"]
    assert rec2.document == "事在必行：事情非做不可。"
    assert rec2.derivation == "" and rec2.example == ""


def test_is_variant_explanation():
    assert is_variant_explanation("看到从来没有看到过的。形容事物十分稀罕。同见所未见”。")
    assert is_variant_explanation("指人一到无路可走的时候，思想迟钝，办法也就不多了。同人穷智短”。")
    assert is_variant_explanation("齐同济”。遭遇逆境，命运不好。亦作时运不济”。")
    assert is_variant_explanation("犹心旷神怡。心境开阔，精神愉快。")
    assert is_variant_explanation("犹言心境愉悦，飘飘欲仙。")
    assert not is_variant_explanation("指自己做了坏事，自己受到损害或惩罚。")
    assert not is_variant_explanation("犹豫迟疑，拿不定主意。")
    assert not is_variant_explanation("")


def test_clip_text_collapses_whitespace_and_clips():
    assert clip_text(" a \n\n b ", 10) == "a b"
    assert clip_text("abcdefghij", 5) == "abcde"
    assert len(clip_text("长" * 500, 160)) == 160


def test_load_idioms_only_and_filter(sample_files):
    idiom_path, word_path = sample_files
    records, stats = load_index_records(idiom_path, word_path, include_words=False)
    assert len(records) == 1
    assert stats.idiom_total == 4
    assert stats.skipped_empty == 2
    assert stats.skipped_duplicate == 1
    assert stats.included_idioms == 1
    assert stats.included_words == 0

    rec = records[0]
    assert rec.id == "idiom_一丝不苟"
    assert rec.source == "idiom"
    assert rec.document == "一丝不苟：形容做事十分认真、细致。"
    meta = rec.metadata()
    assert meta["word"] == "一丝不苟"
    assert meta["source"] == "idiom"
    # 出处/例句仍保留在 metadata 里，供选词 prompt 展示
    assert meta["derivation"] == "出自《儒林外史》。"
    assert meta["example"] == "他做事一丝不苟。"
    assert all(isinstance(v, str) for v in meta.values())


def test_load_with_words_truncates_long_explanation(sample_files):
    idiom_path, word_path = sample_files
    records, stats = load_index_records(idiom_path, word_path, include_words=True)
    assert len(records) == 3
    assert stats.included_idioms == 1 and stats.included_words == 2
    word_rec = next(r for r in records if r.word == "斟")
    assert word_rec.id == "word_斟"
    assert word_rec.source == "word"
    assert len(word_rec.explanation) <= 160
    assert "\n" not in word_rec.document


def test_limit_applies_before_words(sample_files):
    idiom_path, word_path = sample_files
    records, _ = load_index_records(idiom_path, word_path, include_words=True, limit=1)
    assert [r.id for r in records] == ["idiom_一丝不苟"]


def test_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_index_records(tmp_path / "nope.json")


@pytest.mark.skipif(not REAL_IDIOM_PATH.is_file(), reason="真实 idiom.json 不在预期位置")
def test_real_idiom_data_field_mapping():
    records, stats = load_index_records(REAL_IDIOM_PATH, limit=20)
    assert len(records) == 20
    assert stats.idiom_total > 30000
    first = records[0]
    assert first.word and first.explanation
    assert first.document.startswith(f"{first.word}：")
    assert len(first.document) <= 480
