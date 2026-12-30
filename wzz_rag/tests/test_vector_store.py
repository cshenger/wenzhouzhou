from __future__ import annotations

import pytest

pytest.importorskip("chromadb")

from app.vector_store import VectorStore, VectorStoreError  # noqa: E402


@pytest.fixture
def store(tmp_path):
    return VectorStore(persist_dir=tmp_path / "chroma_db", collection_name="test_idioms")


def _seed(store: VectorStore) -> None:
    store.upsert(
        ids=["idiom_一丝不苟", "idiom_画蛇添足", "idiom_半途而废"],
        documents=["一丝不苟：形容认真。", "画蛇添足：比喻多此一举。", "半途而废：比喻中途停止。"],
        embeddings=[
            [1.0, 0.0, 0.0, 0.0],
            [0.0, 1.0, 0.0, 0.0],
            [0.7, 0.7, 0.0, 0.0],
        ],
        metadatas=[
            {"word": "一丝不苟", "source": "idiom", "pinyin": "yī sī bù gǒu"},
            {"word": "画蛇添足", "source": "idiom", "pinyin": "huà shé tiān zú"},
            {"word": "半途而废", "source": "idiom", "pinyin": "bàn tú ér fèi"},
        ],
    )


def test_upsert_count_and_query(store):
    _seed(store)
    assert store.count() == 3

    items = store.query([1.0, 0.0, 0.0, 0.0], n_results=2)
    assert len(items) == 2
    assert items[0].id == "idiom_一丝不苟"
    assert items[0].score == pytest.approx(1.0, abs=1e-4)
    assert items[0].metadata["word"] == "一丝不苟"
    assert items[0].document.startswith("一丝不苟：")
    assert items[1].id == "idiom_半途而废"
    assert items[0].score > items[1].score

    # score = 1 - distance
    for item in items:
        assert item.score == pytest.approx(1.0 - item.distance, abs=1e-9)


def test_query_with_where_filter(store):
    _seed(store)
    items = store.query([1.0, 0.0, 0.0, 0.0], n_results=5, where={"source": "word"})
    assert items == []


def test_query_empty_store_returns_empty(tmp_path):
    store = VectorStore(persist_dir=tmp_path / "empty", collection_name="empty_test")
    assert store.count() == 0
    assert store.query([1.0, 0.0], n_results=5) == []


def test_reset_clears_collection(store):
    _seed(store)
    assert store.count() == 3
    store.reset()
    assert store.count() == 0


def test_upsert_validation(store):
    with pytest.raises(VectorStoreError):
        store.upsert(ids=["a"], documents=["d"], embeddings=[], metadatas=[{}])


def test_persistence_across_instances(tmp_path):
    persist_dir = tmp_path / "persist"
    first = VectorStore(persist_dir=persist_dir, collection_name="persist_test")
    first.upsert(
        ids=["idiom_一丝不苟"],
        documents=["一丝不苟：形容认真。"],
        embeddings=[[1.0, 0.0]],
        metadatas=[{"word": "一丝不苟", "source": "idiom"}],
    )
    second = VectorStore(persist_dir=persist_dir, collection_name="persist_test")
    assert second.count() == 1
    items = second.query([1.0, 0.0], n_results=1)
    assert items[0].metadata["word"] == "一丝不苟"


def test_existing_ids(store):
    _seed(store)
    assert store.existing_ids() == {"idiom_一丝不苟", "idiom_画蛇添足", "idiom_半途而废"}
    store.reset()
    assert store.existing_ids() == set()


def test_delete_subset(store):
    _seed(store)
    assert store.delete(["idiom_画蛇添足", "idiom_不存在的词"]) == 2
    assert store.count() == 2
    assert store.existing_ids() == {"idiom_一丝不苟", "idiom_半途而废"}
    assert store.delete([]) == 0
