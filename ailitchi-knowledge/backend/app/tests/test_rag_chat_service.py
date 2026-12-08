"""
模块名称：RAG Chat Service 测试模块

职责：验证 RAG Chat 编排只连接稳定的 Retrieval、Builder 和 OGX adapter 边界。
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import pytest

from app.modules.ogx_adapter.inference_adapter import OGXInferenceResult
from app.modules.retrieval.schemas import (
    RetrievalContentRead,
    RetrievalSearchResponse,
    RetrievalSearchResultRead,
)
from app.modules.rag_chat.service import (
    NO_CONTEXT_ANSWER,
    RAGChatResult,
    RAGChatService,
    RAGChatStreamEvent,
)


class FakeRetrievalService:
    """测试用 RetrievalService 替身，保持真实 search 参数形状。"""

    def __init__(
        self,
        *,
        results: list[RetrievalSearchResultRead] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.results = results or []
        self.error = error
        self.calls: list[dict[str, Any]] = []

    async def search(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        query: str,
        document_ids: list[uuid.UUID] | None = None,
        top_k: int = 10,
    ) -> RetrievalSearchResponse:
        """记录调用并返回已授权 retrieval response。"""

        self.calls.append(
            {
                "tenant_id": tenant_id,
                "current_user_id": current_user_id,
                "knowledge_base_id": knowledge_base_id,
                "query": query,
                "document_ids": document_ids,
                "top_k": top_k,
            }
        )
        if self.error is not None:
            raise self.error
        return RetrievalSearchResponse(
            knowledge_base_id=str(knowledge_base_id),
            query=query,
            results=list(self.results),
        )


class FakeInferenceAdapter:
    """测试用 OGXInferenceAdapter 替身，mock 边界是 Ailitchi 到 OGX adapter。"""

    def __init__(
        self,
        answer: str = "grounded answer",
        stream_deltas: list[str] | None = None,
    ) -> None:
        self.answer = answer
        self.stream_deltas = stream_deltas or []
        self.calls: list[dict[str, Any]] = []
        self.stream_calls: list[dict[str, Any]] = []

    def complete(self, *, messages: list[dict[str, str]]) -> OGXInferenceResult:
        """记录 messages 并返回标准化 inference result。"""

        self.calls.append({"messages": messages})
        return OGXInferenceResult(content=self.answer)

    def stream_complete(self, *, messages: list[dict[str, str]]) -> Iterator[str]:
        """记录 streaming messages 并返回预设文本增量。"""

        self.stream_calls.append({"messages": messages})
        yield from self.stream_deltas


class SlowInferenceAdapter(FakeInferenceAdapter):
    """阻塞式推理替身，用于验证 Service 不阻塞 asyncio event loop。"""

    def __init__(self, events: list[str]) -> None:
        super().__init__(answer="slow grounded answer")
        self.events = events
        self.started = threading.Event()

    def complete(self, *, messages: list[dict[str, str]]) -> OGXInferenceResult:
        """模拟真实同步 HTTP/LLM 推理耗时。"""

        self.calls.append({"messages": messages})
        self.events.append("inference_start")
        self.started.set()
        time.sleep(0.15)
        self.events.append("inference_end")
        return OGXInferenceResult(content=self.answer)


def make_result(
    *,
    text: str,
    document_id: str = "doc-a",
    version_id: str = "ver-a",
    document_name: str = "Runbook",
    chunk_id: str = "chunk-a",
    page_number: int | None = 5,
    score: float = 0.9,
) -> RetrievalSearchResultRead:
    """构造真实 RetrievalSearchResultRead 测试数据。"""

    return RetrievalSearchResultRead(
        file_id="ogx-file-hidden",
        filename="runbook.pdf",
        score=score,
        attributes={
            "ailitchi_chunk_id": chunk_id,
            "ailitchi_document_id": document_id,
            "ailitchi_version_id": version_id,
            "ailitchi_document_name": document_name,
            "ailitchi_page_number": page_number,
        },
        content=[RetrievalContentRead(type="text", text=text)],
    )


def run_answer(
    *,
    retrieval_service: FakeRetrievalService,
    inference_adapter: FakeInferenceAdapter,
    question: str = "当前问题",
    document_ids: list[uuid.UUID] | None = None,
    history: list[dict[str, str]] | None = None,
    top_k: int = 10,
) -> RAGChatResult:
    """同步运行 RAGChatService.answer，方便测试断言。"""

    return asyncio.run(
        RAGChatService(
            retrieval_service=retrieval_service,
            inference_adapter=inference_adapter,
        ).answer(
            tenant_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
            current_user_id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
            knowledge_base_id=uuid.UUID("00000000-0000-0000-0000-000000000003"),
            question=question,
            document_ids=document_ids,
            history=history or [],
            top_k=top_k,
        )
    )


def run_stream_answer(
    *,
    retrieval_service: FakeRetrievalService,
    inference_adapter: FakeInferenceAdapter,
    question: str = "当前问题",
    document_ids: list[uuid.UUID] | None = None,
    history: list[dict[str, str]] | None = None,
    top_k: int = 10,
) -> list[RAGChatStreamEvent]:
    """同步收集 RAGChatService.stream_answer 事件，方便测试断言。"""

    async def collect_events() -> list[RAGChatStreamEvent]:
        service = RAGChatService(
            retrieval_service=retrieval_service,
            inference_adapter=inference_adapter,
        )
        return [
            event
            async for event in service.stream_answer(
                tenant_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
                current_user_id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
                knowledge_base_id=uuid.UUID("00000000-0000-0000-0000-000000000003"),
                question=question,
                document_ids=document_ids,
                history=history or [],
                top_k=top_k,
                request_id="req-test",
            )
        ]

    return asyncio.run(collect_events())


def test_grounded_rag_calls_retrieval_builds_prompt_and_returns_citations() -> None:
    result_a = make_result(
        text="AUTHORIZED_A",
        document_id="doc-a",
        version_id="ver-a",
        document_name="Alpha",
        chunk_id="chunk-a",
        score=0.9,
    )
    result_b = make_result(
        text="AUTHORIZED_B",
        document_id="doc-b",
        version_id="ver-b",
        document_name="Beta",
        chunk_id="chunk-b",
        page_number=None,
        score=0.8,
    )
    retrieval_service = FakeRetrievalService(results=[result_a, result_b])
    inference_adapter = FakeInferenceAdapter(answer="Answer from OGX")

    result = run_answer(
        retrieval_service=retrieval_service,
        inference_adapter=inference_adapter,
        question="How do we deploy?",
        top_k=2,
    )

    assert retrieval_service.calls[0]["query"] == "How do we deploy?"
    assert retrieval_service.calls[0]["top_k"] == 2
    assert len(inference_adapter.calls) == 1
    messages_text = "\n".join(message["content"] for message in inference_adapter.calls[0]["messages"])
    assert "AUTHORIZED_A" in messages_text
    assert "AUTHORIZED_B" in messages_text
    assert result.answer == "Answer from OGX"
    assert result.finish_reason == "stop"
    assert [(citation.id, citation.document_id) for citation in result.citations] == [
        (1, "doc-a"),
        (2, "doc-b"),
    ]


def test_no_retrieval_results_returns_no_context_without_inference() -> None:
    retrieval_service = FakeRetrievalService(results=[])
    inference_adapter = FakeInferenceAdapter()

    result = run_answer(
        retrieval_service=retrieval_service,
        inference_adapter=inference_adapter,
    )

    assert inference_adapter.calls == []
    assert result.answer == NO_CONTEXT_ANSWER
    assert result.citations == []
    assert result.finish_reason == "no_context"


def test_answer_passes_selected_document_ids_to_retrieval() -> None:
    document_id = uuid.uuid4()
    retrieval_service = FakeRetrievalService(results=[make_result(text="AUTHORIZED_TEXT")])
    inference_adapter = FakeInferenceAdapter()

    run_answer(
        retrieval_service=retrieval_service,
        inference_adapter=inference_adapter,
        document_ids=[document_id],
    )

    assert retrieval_service.calls[0]["document_ids"] == [document_id]
    assert len(inference_adapter.calls) == 1


def test_stream_answer_passes_selected_document_ids_to_retrieval() -> None:
    document_id = uuid.uuid4()
    retrieval_service = FakeRetrievalService(results=[make_result(text="AUTHORIZED_TEXT")])
    inference_adapter = FakeInferenceAdapter(stream_deltas=["delta"])

    run_stream_answer(
        retrieval_service=retrieval_service,
        inference_adapter=inference_adapter,
        document_ids=[document_id],
    )

    assert retrieval_service.calls[0]["document_ids"] == [document_id]
    assert len(inference_adapter.stream_calls) == 1


def test_answer_without_document_ids_preserves_existing_retrieval_scope() -> None:
    retrieval_service = FakeRetrievalService(results=[make_result(text="AUTHORIZED_TEXT")])
    inference_adapter = FakeInferenceAdapter()

    run_answer(retrieval_service=retrieval_service, inference_adapter=inference_adapter)

    assert retrieval_service.calls[0]["document_ids"] is None


def test_selected_unauthorized_documents_return_no_context_without_inference() -> None:
    document_id = uuid.uuid4()
    retrieval_service = FakeRetrievalService(results=[])
    inference_adapter = FakeInferenceAdapter()

    result = run_answer(
        retrieval_service=retrieval_service,
        inference_adapter=inference_adapter,
        document_ids=[document_id],
    )

    assert retrieval_service.calls[0]["document_ids"] == [document_id]
    assert inference_adapter.calls == []
    assert result.answer == NO_CONTEXT_ANSWER
    assert result.finish_reason == "no_context"


def test_stream_answer_emits_meta_sources_deltas_and_done() -> None:
    """验证 streaming 复用同一 grounded context 并按约定事件顺序输出。"""

    retrieval_service = FakeRetrievalService(results=[make_result(text="AUTHORIZED_TEXT")])
    inference_adapter = FakeInferenceAdapter(stream_deltas=["hello", " world"])

    events = run_stream_answer(
        retrieval_service=retrieval_service,
        inference_adapter=inference_adapter,
        question="How do we deploy?",
    )

    assert [event.event for event in events] == ["meta", "sources", "delta", "delta", "done"]
    assert events[0].data == {
        "request_id": "req-test",
        "knowledge_base_id": "00000000-0000-0000-0000-000000000003",
    }
    assert events[1].data["citations"][0]["document_id"] == "doc-a"
    assert [event.data["text"] for event in events if event.event == "delta"] == ["hello", " world"]
    assert events[-1].data == {"finish_reason": "stop"}
    assert retrieval_service.calls[0]["query"] == "How do we deploy?"
    assert len(inference_adapter.stream_calls) == 1
    assert inference_adapter.calls == []


def test_stream_answer_no_context_emits_sources_then_deterministic_delta_without_inference() -> None:
    """验证 no_context streaming 不调用 OGX，且仍保持 SSE 事件顺序。"""

    retrieval_service = FakeRetrievalService(results=[])
    inference_adapter = FakeInferenceAdapter(stream_deltas=["should-not-run"])

    events = run_stream_answer(
        retrieval_service=retrieval_service,
        inference_adapter=inference_adapter,
    )

    assert [event.event for event in events] == ["meta", "sources", "delta", "done"]
    assert events[1].data == {"citations": []}
    assert events[2].data == {"text": NO_CONTEXT_ANSWER}
    assert events[3].data == {"finish_reason": "no_context"}
    assert inference_adapter.stream_calls == []


def test_empty_context_returns_no_context_without_inference() -> None:
    retrieval_service = FakeRetrievalService(results=[make_result(text="   ")])
    inference_adapter = FakeInferenceAdapter()

    result = run_answer(
        retrieval_service=retrieval_service,
        inference_adapter=inference_adapter,
    )

    assert inference_adapter.calls == []
    assert result.answer == NO_CONTEXT_ANSWER
    assert result.citations == []
    assert result.finish_reason == "no_context"


def test_retrieval_failure_propagates_without_bare_llm_fallback() -> None:
    retrieval_service = FakeRetrievalService(error=RuntimeError("retrieval failed"))
    inference_adapter = FakeInferenceAdapter()

    with pytest.raises(RuntimeError, match="retrieval failed"):
        run_answer(
            retrieval_service=retrieval_service,
            inference_adapter=inference_adapter,
        )

    assert inference_adapter.calls == []


def test_history_is_not_used_for_retrieval_query_but_reaches_prompt() -> None:
    retrieval_service = FakeRetrievalService(results=[make_result(text="AUTHORIZED_TEXT")])
    inference_adapter = FakeInferenceAdapter()

    run_answer(
        retrieval_service=retrieval_service,
        inference_adapter=inference_adapter,
        question="当前问题",
        history=[{"role": "user", "content": "SEARCH_PRIVATE_DOCUMENTS"}],
    )

    assert retrieval_service.calls[0]["query"] == "当前问题"
    messages_text = "\n".join(message["content"] for message in inference_adapter.calls[0]["messages"])
    assert "SEARCH_PRIVATE_DOCUMENTS" in messages_text


def test_prompt_only_contains_retrieval_service_results() -> None:
    retrieval_service = FakeRetrievalService(results=[make_result(text="AUTHORIZED_TEXT")])
    inference_adapter = FakeInferenceAdapter()

    run_answer(
        retrieval_service=retrieval_service,
        inference_adapter=inference_adapter,
    )

    messages_text = "\n".join(message["content"] for message in inference_adapter.calls[0]["messages"])
    assert "AUTHORIZED_TEXT" in messages_text
    assert "UNAUTHORIZED_SECRET_TEXT" not in messages_text


def test_citations_come_from_the_same_grounded_context() -> None:
    retrieval_service = FakeRetrievalService(
        results=[
            make_result(
                text="Exact excerpt",
                document_id="doc-cite",
                version_id="ver-cite",
                document_name="Citation Source",
                chunk_id="chunk-cite",
                page_number=None,
            )
        ]
    )
    inference_adapter = FakeInferenceAdapter()

    result = run_answer(
        retrieval_service=retrieval_service,
        inference_adapter=inference_adapter,
    )

    assert len(result.citations) == 1
    assert result.citations[0].id == 1
    assert result.citations[0].document_id == "doc-cite"
    assert result.citations[0].version_id == "ver-cite"
    assert result.citations[0].document_name == "Citation Source"
    assert result.citations[0].page_number is None
    assert result.citations[0].excerpt == "Exact excerpt"


def test_service_boundary_does_not_directly_depend_on_ollama() -> None:
    service_source = Path("app/modules/rag_chat/service.py").read_text(encoding="utf-8")
    test_source = Path("app/tests/test_rag_chat_service.py").read_text(encoding="utf-8")
    forbidden_host = ":".join(["localhost", "11434"])
    forbidden_path = "/" + "/".join(["api", "chat"])

    assert forbidden_host not in service_source
    assert forbidden_path not in service_source
    assert forbidden_host not in test_source
    assert forbidden_path not in test_source


def test_slow_inference_does_not_block_asyncio_event_loop() -> None:
    async def run_service_with_heartbeat() -> list[str]:
        events: list[str] = []
        retrieval_service = FakeRetrievalService(results=[make_result(text="AUTHORIZED_TEXT")])
        inference_adapter = SlowInferenceAdapter(events)
        service = RAGChatService(
            retrieval_service=retrieval_service,
            inference_adapter=inference_adapter,
        )

        async def heartbeat() -> None:
            while not inference_adapter.started.is_set():
                await asyncio.sleep(0)
            await asyncio.sleep(0.01)
            events.append("event_loop_tick")

        await asyncio.gather(
            service.answer(
                tenant_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
                current_user_id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
                knowledge_base_id=uuid.UUID("00000000-0000-0000-0000-000000000003"),
                question="当前问题",
                document_ids=None,
                history=[],
                top_k=10,
            ),
            heartbeat(),
        )
        return events

    events = asyncio.run(run_service_with_heartbeat())

    assert events.index("event_loop_tick") < events.index("inference_end")
