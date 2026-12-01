"""Hybrid retriever combining BM25 lexical scoring and dense vector similarity via RRF."""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass

from .models import DocumentChunk

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_VECTOR_DIM = 256


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def _hash_embedding(text: str, dim: int = _VECTOR_DIM) -> list[float]:
    """Deterministic lightweight hashed token + character-trigram embedding vector."""
    vec = [0.0] * dim
    tokens = _tokenize(text)
    if not tokens:
        return vec

    features: list[str] = list(tokens)
    for tok in tokens:
        if len(tok) >= 4:
            for i in range(len(tok) - 2):
                features.append(tok[i : i + 3])

    for feat in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        bucket = int.from_bytes(digest[:4], "little") % dim
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[bucket] += sign

    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [v / norm for v in vec]
    return vec


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


@dataclass
class ScoredChunk:
    """Retrieved document chunk with fused RRF relevance score."""

    chunk: DocumentChunk
    score: float


class _DocIndex:
    """Per-document BM25 + vector store (optionally backed by Qdrant when installed)."""

    def __init__(self, chunks: list[DocumentChunk], qdrant_url: str | None = None) -> None:
        self.chunks = chunks
        self.doc_tokens = [_tokenize(f"{c.section} {c.text}") for c in chunks]
        self.doc_freqs: Counter[str] = Counter()
        for toks in self.doc_tokens:
            for unique_tok in set(toks):
                self.doc_freqs[unique_tok] += 1
        self.avgdl = (
            sum(len(t) for t in self.doc_tokens) / len(self.doc_tokens)
            if self.doc_tokens
            else 1.0
        )
        self.embeddings = [_hash_embedding(f"{c.section}\n{c.text}") for c in chunks]
        self._qdrant_client = None
        self._collection_name: str | None = None
        if qdrant_url:
            self._try_init_qdrant(qdrant_url)

    def _try_init_qdrant(self, qdrant_url: str) -> None:
        try:
            from qdrant_client import QdrantClient
            from qdrant_client.models import Distance, PointStruct, VectorParams

            client = QdrantClient(url=qdrant_url, timeout=2.0)
            doc_id = self.chunks[0].doc_id if self.chunks else "default"
            collection = f"cmw_{re.sub(r'[^a-zA-Z0-9_]', '_', doc_id)}"
            if client.collection_exists(collection):
                client.delete_collection(collection)
            client.create_collection(
                collection_name=collection,
                vectors_config=VectorParams(size=_VECTOR_DIM, distance=Distance.COSINE),
            )
            points = [
                PointStruct(
                    id=idx,
                    vector=self.embeddings[idx],
                    payload={"chunk_id": chunk.chunk_id},
                )
                for idx, chunk in enumerate(self.chunks)
            ]
            if points:
                client.upsert(collection_name=collection, points=points)
            self._qdrant_client = client
            self._collection_name = collection
        except Exception:
            self._qdrant_client = None
            self._collection_name = None

    def _bm25_scores(self, query: str, k1: float = 1.5, b: float = 0.75) -> list[float]:
        query_tokens = _tokenize(query)
        n_docs = len(self.chunks)
        if n_docs == 0 or not query_tokens:
            return [0.0] * n_docs

        scores = [0.0] * n_docs
        for idx, toks in enumerate(self.doc_tokens):
            if not toks:
                continue
            tf_map = Counter(toks)
            dl = len(toks)
            score = 0.0
            for q in query_tokens:
                df = self.doc_freqs.get(q, 0)
                if df == 0:
                    continue
                idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
                tf = tf_map.get(q, 0)
                if tf > 0:
                    denom = tf + k1 * (1.0 - b + b * (dl / self.avgdl))
                    score += idf * ((tf * (k1 + 1.0)) / denom)
            scores[idx] = score
        return scores

    def _vector_ranking(self, query: str, limit: int) -> list[int]:
        q_vec = _hash_embedding(query)
        if self._qdrant_client and self._collection_name:
            try:
                hits = self._qdrant_client.search(
                    collection_name=self._collection_name,
                    query_vector=q_vec,
                    limit=limit,
                )
                return [int(hit.id) for hit in hits]
            except Exception:
                pass

        sims = [
            (idx, _cosine_similarity(q_vec, emb))
            for idx, emb in enumerate(self.embeddings)
        ]
        sims.sort(key=lambda item: item[1], reverse=True)
        return [idx for idx, _ in sims[:limit]]

    def search(self, query: str, top_k: int = 5) -> list[ScoredChunk]:
        if not self.chunks:
            return []

        bm25 = self._bm25_scores(query)
        bm25_ranked = sorted(range(len(self.chunks)), key=lambda i: bm25[i], reverse=True)
        vec_ranked = self._vector_ranking(query, limit=len(self.chunks))

        rrf_scores: dict[int, float] = {i: 0.0 for i in range(len(self.chunks))}
        for rank, idx in enumerate(bm25_ranked, start=1):
            if bm25[idx] > 0:
                rrf_scores[idx] += 1.0 / (60 + rank)
        for rank, idx in enumerate(vec_ranked, start=1):
            rrf_scores[idx] += 1.0 / (60 + rank)

        ordered = sorted(rrf_scores.items(), key=lambda item: item[1], reverse=True)[:top_k]
        return [ScoredChunk(chunk=self.chunks[idx], score=score) for idx, score in ordered]


class HybridRetriever:
    """In-memory hybrid BM25 + dense vector retriever indexed by doc_id."""

    def __init__(self, qdrant_url: str | None = None) -> None:
        self._qdrant_url = qdrant_url
        self._indices: dict[str, _DocIndex] = {}

    @property
    def mode(self) -> str:
        return f"qdrant({self._qdrant_url})+bm25" if self._qdrant_url else "in-memory-vector+bm25"

    def index_chunks(self, doc_id: str, chunks: list[DocumentChunk]) -> None:
        """Index or replace chunks for a specific document."""
        self._indices[doc_id] = _DocIndex(chunks, qdrant_url=self._qdrant_url)

    def retrieve(self, doc_id: str, query: str, top_k: int = 5) -> list[ScoredChunk]:
        """Retrieve top-k chunks for a document using Reciprocal Rank Fusion."""
        index = self._indices.get(doc_id)
        if index is None:
            return []
        return index.search(query, top_k=top_k)
