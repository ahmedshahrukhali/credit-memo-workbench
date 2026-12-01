"""Retrieval-augmented financial metric and covenant clause extractor."""

from __future__ import annotations

from .llm_client import CANONICAL_METRIC_NAMES, ExtractionBundle, LLMClient
from .models import DocumentChunk, ExtractedMetric, IngestedDocument
from .retriever import HybridRetriever
from .telemetry import traced_stage

_EXTRACTION_QUERIES: tuple[str, ...] = (
    "consolidated statements of income revenues operating income adjusted EBITDA interest expense",
    "consolidated balance sheet total debt cash and cash equivalents short-term borrowings",
    "statements of cash flows capital expenditures cash taxes scheduled principal repayment",
    "syndicated revolving credit facility undrawn revolving credit availability liquidity",
    "maintenance financial covenants total leverage ratio interest coverage DSCR minimum liquidity",
)


def retrieve_relevant_chunks(
    doc: IngestedDocument,
    retriever: HybridRetriever,
    top_k_per_query: int = 2,
    max_total_chunks: int = 8,
) -> list[DocumentChunk]:
    """Run targeted hybrid queries, keep top RRF chunks (filtering distractors), and sort by page."""
    with traced_stage("retrieve", {"doc_id": doc.doc_id, "total_pages": len(doc.pages)}) as span:
        best_by_id: dict[str, tuple[DocumentChunk, float]] = {}
        for query in _EXTRACTION_QUERIES:
            for scored in retriever.retrieve(doc.doc_id, query, top_k=top_k_per_query):
                existing = best_by_id.get(scored.chunk.chunk_id)
                if existing is None or scored.score > existing[1]:
                    best_by_id[scored.chunk.chunk_id] = (scored.chunk, scored.score)

        top_chunks = [
            chunk
            for chunk, _ in sorted(best_by_id.values(), key=lambda item: item[1], reverse=True)[
                :max_total_chunks
            ]
        ]
        ordered = sorted(top_chunks, key=lambda c: (c.page_num, c.chunk_id))
        span.set_attribute("retrieved_chunks", len(ordered))
        span.set_attribute("retrieved_pages", ",".join(str(c.page_num) for c in ordered))
        return ordered


def extract_structured_package(
    doc: IngestedDocument,
    retriever: HybridRetriever,
    llm_client: LLMClient,
) -> ExtractionBundle:
    """Retrieve relevant filing chunks and extract structured metrics & covenant rules."""
    chunks = retrieve_relevant_chunks(doc, retriever)
    with traced_stage(
        "extract",
        {"doc_id": doc.doc_id, "model_id": llm_client.model_id, "chunk_count": len(chunks)},
    ):
        bundle = llm_client.extract_financials(doc, chunks)

    # Ensure all canonical metrics are represented cleanly (abstaining as NOT_FOUND if omitted)
    by_name = {metric.name: metric for metric in bundle.metrics}
    normalized_metrics: list[ExtractedMetric] = []
    for canonical in CANONICAL_METRIC_NAMES:
        if canonical in by_name:
            normalized_metrics.append(by_name[canonical])
        else:
            normalized_metrics.append(
                ExtractedMetric(
                    name=canonical,
                    value=None,
                    currency=doc.currency,
                    unit_scale="MILLIONS",
                    fiscal_period=doc.fiscal_period,
                    status="NOT_FOUND",
                    citation=None,
                )
            )
    for extra in bundle.metrics:
        if extra.name not in CANONICAL_METRIC_NAMES:
            normalized_metrics.append(extra)

    bundle.metrics = normalized_metrics
    return bundle
