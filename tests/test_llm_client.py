"""Unit tests for live LLM JSON parsing, GeminiClient, and AnthropicClient adapters."""

from __future__ import annotations

import json
from typing import Any

import httpx

from src.llm_client import AnthropicClient, GeminiClient, extract_json_payload
from src.models import DocumentChunk, IngestedDocument


class _FakeResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return self._payload


def _doc_and_chunks() -> tuple[IngestedDocument, list[DocumentChunk]]:
    doc = IngestedDocument(
        doc_id="demo_doc",
        borrower_name="Demo Corp",
        fiscal_period="FY2024",
        doc_sha256="hash123",
    )
    chunks = [
        DocumentChunk(
            chunk_id="demo_doc:p1:c0",
            doc_id="demo_doc",
            page_num=1,
            section="Income",
            text="Total Revenues | 100.0 | 90.0",
        )
    ]
    return doc, chunks


def test_extract_json_payload_handles_fences_and_prose() -> None:
    raw = 'Here is the extracted payload:\n```json\n{"metrics": [], "covenants": []}\n```\nDone.'
    parsed = extract_json_payload(raw)
    assert parsed == {"metrics": [], "covenants": []}


def test_gemini_client_request_and_retry(monkeypatch: Any) -> None:
    calls: list[dict[str, Any]] = []
    responses = [
        _FakeResponse(
            {
                "candidates": [{"content": {"parts": [{"text": "not valid json"}]}}],
                "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 10},
            }
        ),
        _FakeResponse(
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {
                                            "metrics": [
                                                {
                                                    "name": "revenue",
                                                    "value": 100.0,
                                                    "citation": {
                                                        "page_num": 1,
                                                        "quote_span": "Total Revenues | 100.0 | 90.0",
                                                    },
                                                }
                                            ],
                                            "covenants": [],
                                        }
                                    )
                                }
                            ]
                        }
                    }
                ],
                "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 40},
            }
        ),
    ]

    def fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: float) -> Any:
        calls.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        return responses.pop(0)

    monkeypatch.setattr(httpx, "post", fake_post)
    client = GeminiClient(api_key="test-key", model="gemini-flash-lite-latest")
    doc, chunks = _doc_and_chunks()
    bundle = client.extract_financials(doc, chunks)

    assert len(calls) == 2
    assert calls[0]["headers"]["x-goog-api-key"] == "test-key"
    assert calls[0]["json"]["generationConfig"]["responseMimeType"] == "application/json"
    assert bundle.prompt_tokens == 220
    assert bundle.completion_tokens == 50
    assert bundle.estimated_cost_usd > 0
    assert bundle.metrics[0].name == "revenue"
    assert bundle.metrics[0].citation is not None
    assert bundle.metrics[0].citation.doc_id == "demo_doc"


def test_anthropic_client_parses_fenced_json(monkeypatch: Any) -> None:
    def fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: float) -> Any:
        fenced = '```json\n{"metrics": [{"name": "revenue", "value": 100.0, "citation": {"page_num": 1, "quote_span": "Total Revenues | 100.0 | 90.0"}}], "covenants": []}\n```'
        return _FakeResponse(
            {
                "content": [{"type": "text", "text": fenced}],
                "usage": {"input_tokens": 150, "output_tokens": 60},
            }
        )

    monkeypatch.setattr(httpx, "post", fake_post)
    client = AnthropicClient(api_key="ant-key")
    doc, chunks = _doc_and_chunks()
    bundle = client.extract_financials(doc, chunks)

    assert bundle.metrics[0].value == 100.0
    assert bundle.prompt_tokens == 150
    assert bundle.completion_tokens == 60
