"""Chroma 向量存储封装（本地 PersistentClient 持久化）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from loguru import logger

try:  # 允许仅做单测/导入时在未安装 chromadb 的环境下不崩溃
    import chromadb
    from chromadb.config import Settings as ChromaSettings
except Exception:  # pragma: no cover
    chromadb = None  # type: ignore[assignment]
    ChromaSettings = None  # type: ignore[assignment]


class VectorStoreError(RuntimeError):
    """向量库操作失败。"""


@dataclass
class RetrievedItem:
    id: str
    document: str
    metadata: dict[str, Any] = field(default_factory=dict)
    distance: float = 1.0
    score: float = 0.0


class VectorStore:
    """围绕 Chroma collection 的薄封装，全部使用 cosine 距离。"""

    def __init__(
        self,
        persist_dir: str | Path,
        collection_name: str = "idiom_rewrite",
        client: Any | None = None,
    ) -> None:
        if client is None and chromadb is None:
            raise VectorStoreError("未安装 chromadb，请先执行 pip install -r requirements.txt")
        self.persist_dir = Path(persist_dir)
        self.collection_name = collection_name
        if client is not None:
            self._client = client
        else:
            self.persist_dir.mkdir(parents=True, exist_ok=True)
            # anonymized_telemetry=False：纯本地运行，不向外部发送遥测
            self._client = chromadb.PersistentClient(
                path=str(self.persist_dir),
                settings=ChromaSettings(anonymized_telemetry=False),
            )
        self._collection = self._get_or_create()

    def _get_or_create(self) -> Any:
        return self._client.get_or_create_collection(
            name=self.collection_name,
            metadata={"hnsw:space": "cosine"},
        )

    # ------------------------------------------------------------------ 写入/维护
    def reset(self) -> None:
        """删除并重建集合（build_index 全量重建时使用）。"""
        try:
            self._client.delete_collection(self.collection_name)
            logger.info("已删除旧集合 {}", self.collection_name)
        except Exception:
            # 集合不存在时 Chroma 会抛异常，忽略即可
            logger.debug("旧集合 {} 不存在或无需删除", self.collection_name)
        self._collection = self._get_or_create()

    def upsert(
        self,
        ids: Sequence[str],
        documents: Sequence[str],
        embeddings: Sequence[Sequence[float]],
        metadatas: Sequence[dict[str, Any]],
        batch_size: int = 128,
    ) -> int:
        n = len(ids)
        if not (n == len(documents) == len(embeddings) == len(metadatas)):
            raise VectorStoreError("ids/documents/embeddings/metadatas 长度不一致")
        if n == 0:
            return 0
        for start in range(0, n, batch_size):
            end = min(start + batch_size, n)
            self._collection.upsert(
                ids=list(ids[start:end]),
                documents=list(documents[start:end]),
                embeddings=[list(v) for v in embeddings[start:end]],
                metadatas=[dict(m) for m in metadatas[start:end]],
            )
        return n

    def delete(self, ids: Sequence[str], batch_size: int = 128) -> int:
        """按 id 删除条目（收紧词库时无需全量重建索引）。"""
        id_list = [str(x) for x in ids]
        if not id_list:
            return 0
        for start in range(0, len(id_list), batch_size):
            self._collection.delete(ids=id_list[start : start + batch_size])
        return len(id_list)

    def count(self) -> int:
        try:
            return int(self._collection.count())
        except Exception as exc:  # pragma: no cover
            raise VectorStoreError(f"读取集合数量失败：{exc}") from exc

    def existing_ids(self) -> set[str]:
        """返回集合中已存在的全部 id，供 build_index --resume 断点续做。"""
        try:
            raw = self._collection.get(include=[])
        except Exception as exc:  # pragma: no cover
            raise VectorStoreError(f"读取已有 id 失败：{exc}") from exc
        return {str(x) for x in (raw.get("ids") or [])}

    # ------------------------------------------------------------------ 查询
    def query(
        self,
        query_embedding: Sequence[float],
        n_results: int = 10,
        where: dict[str, Any] | None = None,
    ) -> list[RetrievedItem]:
        """向量检索。cosine 空间下 distance 越小越相似，这里换算为 score = 1 - distance。"""
        if n_results <= 0:
            return []
        total = self.count()
        if total == 0:
            return []
        n = min(n_results, total)
        try:
            raw = self._collection.query(
                query_embeddings=[list(query_embedding)],
                n_results=n,
                where=where or None,
                include=["documents", "metadatas", "distances"],
            )
        except Exception as exc:
            raise VectorStoreError(f"Chroma 查询失败：{exc}") from exc

        ids = (raw.get("ids") or [[]])[0] or []
        docs = (raw.get("documents") or [[]])[0] or []
        metas = (raw.get("metadatas") or [[]])[0] or []
        dists = (raw.get("distances") or [[]])[0] or []

        items: list[RetrievedItem] = []
        for i, doc_id in enumerate(ids):
            distance = float(dists[i]) if i < len(dists) and dists[i] is not None else 1.0
            items.append(
                RetrievedItem(
                    id=str(doc_id),
                    document=docs[i] if i < len(docs) and docs[i] is not None else "",
                    metadata=dict(metas[i]) if i < len(metas) and metas[i] else {},
                    distance=distance,
                    score=1.0 - distance,
                )
            )
        return items
