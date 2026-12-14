"""Hybrid retrieval store combining Qdrant local dense vectors, SQLite FTS5 BM25, and expert knowledge."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from qdrant_client import QdrantClient
from qdrant_client.models import Distance, FieldCondition, Filter, MatchValue, PointStruct, VectorParams

from app.config import settings
from app.database import get_conn
from retrieval.chunker import ChunkRecord, serialize_image_refs

COLLECTION_NAME = "kb_chunks"
EXPERT_COLLECTION = "kb_expert_knowledge"


class LightweightSubwordEmbedder:
    """Low-RAM (<5MB) 384-dim word+trigram hashing embedder for 512MB free-tier cloud containers."""

    dim = 384

    def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for text in texts:
            vec = [0.0] * self.dim
            words = re.findall(r"[a-z0-9]+", text.lower())
            for w in words:
                idx = int(hashlib.md5(w.encode("utf-8")).hexdigest(), 16) % self.dim
                vec[idx] += 2.0
                if len(w) >= 4:
                    for i in range(len(w) - 2):
                        tri = w[i : i + 3]
                        t_idx = int(hashlib.md5(tri.encode("utf-8")).hexdigest(), 16) % self.dim
                        vec[t_idx] += 0.6
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            out.append([v / norm for v in vec])
        return out


@dataclass
class RetrievedChunk:
    """Ranked search hit returned by the retrieval store."""

    chunk_id: str
    article_id: int
    article_title: str
    url: str
    section_heading: str
    content: str
    image_refs: list[dict]
    score: float
    source_type: str = "article"  # "article" | "expert_knowledge"


class HybridVectorStore:
    """Manages local embeddings, Qdrant vector index, and SQLite FTS5 keyword search."""

    def __init__(self, db_path: Path | None = None, qdrant_path: Path | None = None, embedder: Any = None) -> None:
        self.db_path = db_path or settings.db_path
        self.qdrant_path = qdrant_path or settings.qdrant_path
        self._embedder = embedder
        self._qdrant: QdrantClient | None = None
        self._vector_size: int | None = None

    def _get_embedder(self) -> Any:
        if self._embedder is None:
            if settings.kb_lightweight_embeddings or os.environ.get("RENDER"):
                self._embedder = LightweightSubwordEmbedder()
            else:
                from fastembed import TextEmbedding

                self._embedder = TextEmbedding(model_name=settings.kb_embedding_model, threads=1)
        return self._embedder

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        embedder = self._get_embedder()
        vecs = [list(map(float, v)) for v in embedder.embed(texts)]
        if vecs and self._vector_size is None:
            self._vector_size = len(vecs[0])
        return vecs

    def _get_qdrant(self, vector_size: int | None = None) -> QdrantClient:
        if self._qdrant is None:
            self.qdrant_path.mkdir(parents=True, exist_ok=True)
            self._qdrant = QdrantClient(path=str(self.qdrant_path))
        size = vector_size or self._vector_size or 384
        existing = {c.name for c in self._qdrant.get_collections().collections}
        for name in (COLLECTION_NAME, EXPERT_COLLECTION):
            if name not in existing:
                self._qdrant.create_collection(
                    collection_name=name,
                    vectors_config=VectorParams(size=size, distance=Distance.COSINE),
                )
        return self._qdrant

    def close(self) -> None:
        """Close the local Qdrant client cleanly to release file locks."""
        if self._qdrant is not None:
            try:
                self._qdrant.close()
            except Exception:
                pass
            self._qdrant = None

    def delete_article_chunks(self, article_id: int) -> None:
        """Remove all chunks, FTS rows, and Qdrant vectors belonging to an article."""
        with get_conn(self.db_path) as conn:
            chunk_ids = [r["id"] for r in conn.execute("SELECT id FROM chunks WHERE article_id = ?", (article_id,)).fetchall()]
            for cid in chunk_ids:
                conn.execute("DELETE FROM chunks_fts WHERE chunk_id = ?", (cid,))
            conn.execute("DELETE FROM chunks WHERE article_id = ?", (article_id,))

        if self.qdrant_path.exists() or self._qdrant is not None:
            client = self._get_qdrant()
            client.delete(
                collection_name=COLLECTION_NAME,
                points_selector=Filter(must=[FieldCondition(key="article_id", match=MatchValue(value=article_id))]),
            )

    def index_article_chunks(self, article_id: int, chunks: list[ChunkRecord]) -> int:
        """Replace existing vectors for article_id and index new chunks in SQLite + Qdrant."""
        self.delete_article_chunks(article_id)
        if not chunks:
            return 0

        texts = [c.to_embedding_text() for c in chunks]
        vectors = self.embed_texts(texts)
        client = self._get_qdrant(vector_size=len(vectors[0]))

        points: list[PointStruct] = []
        with get_conn(self.db_path) as conn:
            for chunk, vec in zip(chunks, vectors):
                refs_json = serialize_image_refs(chunk.image_refs)
                conn.execute(
                    """
                    INSERT INTO chunks (id, article_id, section_heading, chunk_index, content, image_refs_json, token_count, is_active)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 1)
                    """,
                    (chunk.id, article_id, chunk.section_heading, chunk.chunk_index, chunk.content, refs_json, chunk.token_count),
                )
                # Index both chunk text and screenshot descriptions into FTS5
                fts_body = chunk.to_embedding_text()
                conn.execute(
                    "INSERT INTO chunks_fts (chunk_id, article_title, section_heading, content) VALUES (?, ?, ?, ?)",
                    (chunk.id, chunk.article_title, chunk.section_heading, fts_body),
                )
                point_uuid = str(uuid.uuid5(uuid.NAMESPACE_DNS, chunk.id))
                points.append(
                    PointStruct(
                        id=point_uuid,
                        vector=vec,
                        payload={
                            "chunk_id": chunk.id,
                            "article_id": article_id,
                            "article_title": chunk.article_title,
                            "url": chunk.url,
                            "section_heading": chunk.section_heading,
                            "content": chunk.content,
                            "image_refs": chunk.image_refs,
                        },
                    )
                )

        client.upsert(collection_name=COLLECTION_NAME, points=points)
        return len(chunks)

    def index_expert_knowledge(self, record_id: int, question: str, answer: str, supporting_urls: list[str]) -> None:
        """Index an approved human expert answer into the dedicated Qdrant expert collection."""
        vec = self.embed_texts([f"Question: {question}\nApproved Answer: {answer}"])[0]
        client = self._get_qdrant(vector_size=len(vec))
        point_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"expert-{record_id}"))
        client.upsert(
            collection_name=EXPERT_COLLECTION,
            points=[
                PointStruct(
                    id=point_id,
                    vector=vec,
                    payload={
                        "record_id": record_id,
                        "question": question,
                        "answer": answer,
                        "supporting_urls": supporting_urls,
                    },
                )
            ],
        )

    def _fts_search(self, query: str, limit: int) -> list[RetrievedChunk]:
        tokens = re.findall(r"[A-Za-z0-9_]+", query)
        if not tokens:
            return []
        fts_query = " OR ".join(f'"{t}"' for t in tokens[:12])
        with get_conn(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT c.id AS chunk_id, c.article_id, a.title AS article_title, a.url,
                       c.section_heading, c.content, c.image_refs_json, bm25(chunks_fts) AS rank_score
                FROM chunks_fts
                JOIN chunks c ON c.id = chunks_fts.chunk_id
                JOIN articles a ON a.id = c.article_id
                WHERE chunks_fts MATCH ? AND a.is_active = 1 AND c.is_active = 1
                ORDER BY rank_score ASC
                LIMIT ?
                """,
                (fts_query, limit),
            ).fetchall()

        results: list[RetrievedChunk] = []
        for idx, r in enumerate(rows):
            # Convert negative BM25 score to bounded 0..1 relevance signal
            score = round(1.0 / (1.0 + idx * 0.25), 4)
            results.append(
                RetrievedChunk(
                    chunk_id=r["chunk_id"],
                    article_id=r["article_id"],
                    article_title=r["article_title"],
                    url=r["url"],
                    section_heading=r["section_heading"],
                    content=r["content"],
                    image_refs=json.loads(r["image_refs_json"] or "[]"),
                    score=score,
                )
            )
        return results

    def _vector_search(self, query: str, limit: int) -> list[RetrievedChunk]:
        if not self.qdrant_path.exists() and self._qdrant is None:
            return []
        qvec = self.embed_texts([query])[0]
        client = self._get_qdrant(vector_size=len(qvec))
        hits = client.query_points(collection_name=COLLECTION_NAME, query=qvec, limit=limit).points
        results: list[RetrievedChunk] = []
        for hit in hits:
            p = hit.payload or {}
            results.append(
                RetrievedChunk(
                    chunk_id=p.get("chunk_id", ""),
                    article_id=int(p.get("article_id", 0)),
                    article_title=p.get("article_title", ""),
                    url=p.get("url", ""),
                    section_heading=p.get("section_heading", ""),
                    content=p.get("content", ""),
                    image_refs=p.get("image_refs", []),
                    score=round(float(hit.score), 4),
                )
            )
        return results

    def _search_expert_knowledge(self, query: str, limit: int = 2) -> list[RetrievedChunk]:
        if not self.qdrant_path.exists() and self._qdrant is None:
            return []
        qvec = self.embed_texts([query])[0]
        client = self._get_qdrant(vector_size=len(qvec))
        hits = client.query_points(collection_name=EXPERT_COLLECTION, query=qvec, limit=limit).points
        now_iso = datetime.now(timezone.utc).isoformat()
        results: list[RetrievedChunk] = []

        with get_conn(self.db_path) as conn:
            for hit in hits:
                if float(hit.score) < 0.55:
                    continue
                p = hit.payload or {}
                rec_id = int(p.get("record_id", 0))
                row = conn.execute(
                    "SELECT * FROM expert_knowledge WHERE id = ? AND is_active = 1",
                    (rec_id,),
                ).fetchone()
                if not row:
                    continue
                if row["expires_at"] and row["expires_at"] < now_iso:
                    continue
                urls = json.loads(row["supporting_urls_json"] or "[]")
                results.append(
                    RetrievedChunk(
                        chunk_id=f"expert-{rec_id}",
                        article_id=0,
                        article_title=f"Expert Knowledge #{rec_id} (v{row['version']})",
                        url=urls[0] if urls else "internal://expert-knowledge",
                        section_heading="Human Expert Verified Answer",
                        content=f"Q: {row['question']}\nApproved Answer: {row['approved_answer']}",
                        image_refs=[],
                        score=round(float(hit.score), 4),
                        source_type="expert_knowledge",
                    )
                )
        return results

    def search(self, query: str, top_k: int = 6, mode: str = "hybrid") -> list[RetrievedChunk]:
        """Search active chunks using semantic, keyword, or Reciprocal Rank Fusion hybrid mode."""
        expert_hits = self._search_expert_knowledge(query, limit=2)

        if mode == "keyword":
            article_hits = self._fts_search(query, limit=top_k)
        elif mode == "semantic":
            article_hits = self._vector_search(query, limit=top_k)
        else:
            vec_hits = self._vector_search(query, limit=top_k * 2)
            fts_hits = self._fts_search(query, limit=top_k * 2)

            rrf_scores: dict[str, float] = {}
            best_obj: dict[str, RetrievedChunk] = {}
            max_sim: dict[str, float] = {}

            for rank, item in enumerate(vec_hits):
                rrf_scores[item.chunk_id] = rrf_scores.get(item.chunk_id, 0.0) + 1.0 / (60 + rank + 1)
                best_obj[item.chunk_id] = item
                max_sim[item.chunk_id] = max(max_sim.get(item.chunk_id, 0.0), item.score)

            for rank, item in enumerate(fts_hits):
                rrf_scores[item.chunk_id] = rrf_scores.get(item.chunk_id, 0.0) + 1.0 / (60 + rank + 1)
                best_obj.setdefault(item.chunk_id, item)
                max_sim[item.chunk_id] = max(max_sim.get(item.chunk_id, 0.0), item.score * 0.85)

            ranked_ids = sorted(rrf_scores.keys(), key=lambda cid: rrf_scores[cid], reverse=True)[:top_k]
            article_hits = []
            for cid in ranked_ids:
                item = best_obj[cid]
                # Blend normalized RRF + raw semantic/bm25 strength for meaningful relevance threshold
                blended = round(min(1.0, max_sim[cid] * 0.75 + rrf_scores[cid] * 12.0), 4)
                item.score = blended
                article_hits.append(item)

        combined = expert_hits + article_hits
        return combined[:top_k]
