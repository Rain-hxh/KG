"""
模块名称：RAG Chat Service 模块

职责：编排已授权 Retrieval、Grounded Context、Citation、Prompt 和 OGX 推理适配器。

主要能力：
- 使用现有 ACL-aware RetrievalService 获取已授权检索结果。
- 将检索结果交给 ContextBuilder、CitationBuilder、PromptBuilder。
- 通过 OGXInferenceAdapter 执行非流式 grounded 推理。
- 通过 OGXInferenceAdapter 执行流式 grounded 推理并产生领域事件。
- 在无上下文时返回确定性 no_context 结果，不调用推理。

依赖：RetrievalService、ContextBuilder、CitationBuilder、PromptBuilder、OGXInferenceAdapter。

不负责内容：
- 不实现 FastAPI Router、HTTP 错误码映射、SSE 编码、前端或聊天记录数据库。
- 不重新实现 PermissionService、AuthorizedScope、OGX filter 或 DB defensive revalidation。
- 不直接调用 Ollama，不修改 OGX Core、OCR、Embedding、FAISS、Scheme B 或索引流程。
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from time import perf_counter
from typing import Literal

from app.modules.ogx_adapter.inference_adapter import OGXInferenceAdapter
from app.modules.rag_chat.citations import Citation, CitationBuilder
from app.modules.rag_chat.context_builder import ContextBuilder
from app.modules.rag_chat.prompt import PromptBuilder
from app.modules.retrieval.service import RetrievalService


NO_CONTEXT_ANSWER = "当前有权限访问的知识库资料中，没有检索到足以回答该问题的依据。"
RAGChatFinishReason = Literal["stop", "no_context"]
RAGChatStreamEventName = Literal["meta", "sources", "delta", "done"]
_STREAM_DONE = object()


def _trace(request_id: str, message: str) -> None:
    print(f"[RAG TRACE][{request_id}] {message}", flush=True)


@dataclass(frozen=True)
class RAGChatResult:
    """RAG Chat Service 领域结果。

    answer 是最终 assistant answer；citations 来自同一 GroundedContext；
    finish_reason 表示服务状态流转结果。
    """

    answer: str
    citations: list[Citation]
    finish_reason: RAGChatFinishReason


@dataclass(frozen=True)
class PreparedRAGChatRequest:
    """RAG Chat 推理前的共享准备结果。

    citations 与 messages 均来自同一个 GroundedContext；finish_reason 表示是否已在
    准备阶段进入 no_context 终态。
    """

    citations: list[Citation]
    messages: list[dict[str, str]]
    finish_reason: RAGChatFinishReason


@dataclass(frozen=True)
class RAGChatStreamEvent:
    """RAG Chat streaming 领域事件。

    event 是对外 SSE 事件名；data 是已经去除内部对象的 JSON-compatible payload。
    """

    event: RAGChatStreamEventName
    data: dict[str, object]


class RAGChatService:
    """RAG Chat 编排服务。

    输入为已认证上下文和当前问题；输出 RAGChatResult 或 streaming 领域事件。本类只连接稳定组件，
    不复制 ACL 流程，不额外搜索文档，不提供裸 LLM fallback。
    """

    def __init__(
        self,
        *,
        retrieval_service: RetrievalService,
        inference_adapter: OGXInferenceAdapter,
        context_builder: ContextBuilder | None = None,
        citation_builder: CitationBuilder | None = None,
        prompt_builder: PromptBuilder | None = None,
    ) -> None:
        self.retrieval_service = retrieval_service
        self.inference_adapter = inference_adapter
        self.context_builder = context_builder or ContextBuilder()
        self.citation_builder = citation_builder or CitationBuilder()
        self.prompt_builder = prompt_builder or PromptBuilder()

    async def answer(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        question: str,
        document_ids: list[uuid.UUID] | None = None,
        history: list[dict[str, str]] | None = None,
        top_k: int = 10,
        thinking: bool = False,
    ) -> RAGChatResult:
        """执行非流式 grounded RAG Chat。

        tenant_id/current_user_id 来自已认证用户上下文；knowledge_base_id 是当前知识库 ID。
        状态流转：RetrievalService.search -> ContextBuilder -> no_context 或
        CitationBuilder -> PromptBuilder -> OGXInferenceAdapter.complete -> RAGChatResult。
        Retrieval 或 OGX adapter 异常不在本层映射，直接向上层传播。
        """

        request_id = str(uuid.uuid4())
        request_start = perf_counter()
        request_history = history or []
        selected_document_count = len(document_ids) if document_ids is not None else 0
        _trace(
            request_id,
            "request_start "
            f"mode=non_stream top_k={top_k} question_chars={len(question)} "
            f"history_count={len(request_history)} "
            f"selected_document_count={selected_document_count} thinking={thinking}",
        )
        prepared = await self._prepare_grounded_request(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base_id=knowledge_base_id,
            document_ids=document_ids,
            question=question,
            history=request_history,
            top_k=top_k,
            request_id=request_id,
        )
        if prepared.finish_reason == "no_context":
            total_ms = (perf_counter() - request_start) * 1000
            _trace(
                request_id,
                "request_done "
                f"mode=non_stream total_ms={total_ms:.2f} "
                f"answer_chars={len(NO_CONTEXT_ANSWER)} citation_count=0",
            )
            return self._no_context_result()

        # OGXInferenceAdapter uses synchronous HTTP; run it off the event loop thread.
        llm_start = perf_counter()
        inference_result = await asyncio.to_thread(
            self.inference_adapter.complete,
            messages=prepared.messages,
            thinking=thinking,
        )
        llm_elapsed_ms = (perf_counter() - llm_start) * 1000
        _trace(request_id, f"stage=llm_complete elapsed_ms={llm_elapsed_ms:.2f}")
        total_ms = (perf_counter() - request_start) * 1000
        _trace(
            request_id,
            "request_done "
            f"mode=non_stream total_ms={total_ms:.2f} "
            f"answer_chars={len(inference_result.content)} "
            f"citation_count={len(prepared.citations)}",
        )
        return RAGChatResult(
            answer=inference_result.content,
            citations=prepared.citations,
            finish_reason="stop",
        )

    async def stream_answer(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        question: str,
        document_ids: list[uuid.UUID] | None = None,
        history: list[dict[str, str]] | None = None,
        top_k: int = 10,
        request_id: str | None = None,
        thinking: bool = False,
    ) -> AsyncIterator[RAGChatStreamEvent]:
        """执行流式 grounded RAG Chat 并按领域事件顺序产出。

        状态流转固定为 meta -> sources -> delta* -> done。tenant_id/current_user_id
        仍只来自认证上下文；检索继续完全复用 RetrievalService.search。
        """

        # request_id 是本次 Ailitchi HTTP streaming 请求的外部可观察 ID，由 Router 透传或本层生成。
        stream_request_id = request_id or str(uuid.uuid4())
        request_start = perf_counter()
        request_history = history or []
        selected_document_count = len(document_ids) if document_ids is not None else 0
        _trace(
            stream_request_id,
            "request_start "
            f"mode=stream top_k={top_k} question_chars={len(question)} "
            f"history_count={len(request_history)} "
            f"selected_document_count={selected_document_count} thinking={thinking}",
        )
        yield RAGChatStreamEvent(
            event="meta",
            data={
                "request_id": stream_request_id,
                "knowledge_base_id": str(knowledge_base_id),
            },
        )

        prepared = await self._prepare_grounded_request(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base_id=knowledge_base_id,
            document_ids=document_ids,
            question=question,
            history=request_history,
            top_k=top_k,
            request_id=stream_request_id,
        )
        yield RAGChatStreamEvent(
            event="sources",
            data={
                "citations": [self._citation_payload(citation) for citation in prepared.citations],
            },
        )

        if prepared.finish_reason == "no_context":
            yield RAGChatStreamEvent(event="delta", data={"text": NO_CONTEXT_ANSWER})
            total_ms = (perf_counter() - request_start) * 1000
            _trace(
                stream_request_id,
                f"request_done mode=stream total_ms={total_ms:.2f}",
            )
            yield RAGChatStreamEvent(event="done", data={"finish_reason": "no_context"})
            return

        # OGX streaming iterator is synchronous HTTP; pull each next() in a worker thread.
        llm_start = perf_counter()
        first_token_logged = False
        delta_count = 0
        answer_chars = 0
        stream_iterator = self.inference_adapter.stream_complete(
            messages=prepared.messages,
            thinking=thinking,
        )
        while True:
            delta = await asyncio.to_thread(_next_stream_delta, stream_iterator)
            if delta is _STREAM_DONE:
                break
            delta_count += 1
            answer_chars += len(delta)
            if delta and not first_token_logged:
                ttft_ms = (perf_counter() - llm_start) * 1000
                _trace(
                    stream_request_id,
                    f"stage=llm_first_token ttft_ms={ttft_ms:.2f}",
                )
                first_token_logged = True
            yield RAGChatStreamEvent(event="delta", data={"text": delta})

        llm_elapsed_ms = (perf_counter() - llm_start) * 1000
        _trace(
            stream_request_id,
            "stage=llm_stream "
            f"elapsed_ms={llm_elapsed_ms:.2f} delta_count={delta_count} "
            f"answer_chars={answer_chars}",
        )
        total_ms = (perf_counter() - request_start) * 1000
        _trace(stream_request_id, f"request_done mode=stream total_ms={total_ms:.2f}")
        yield RAGChatStreamEvent(event="done", data={"finish_reason": "stop"})

    async def _prepare_grounded_request(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        question: str,
        document_ids: list[uuid.UUID] | None,
        history: list[dict[str, str]],
        top_k: int,
        request_id: str,
    ) -> PreparedRAGChatRequest:
        """复用 Retrieval、Context、Citation 和 Prompt 的准备流程。

        状态流转：RetrievalService.search -> ContextBuilder -> no_context 或
        CitationBuilder -> PromptBuilder。RetrievalService 内部继续负责权限过滤。
        """

        retrieval_start = perf_counter()
        retrieval_response = await self.retrieval_service.search(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base_id=knowledge_base_id,
            document_ids=document_ids,
            query=question,
            top_k=top_k,
            request_id=request_id,
        )
        retrieval_elapsed_ms = (perf_counter() - retrieval_start) * 1000
        _trace(
            request_id,
            "stage=retrieval "
            f"elapsed_ms={retrieval_elapsed_ms:.2f} "
            f"result_count={len(retrieval_response.results)}",
        )
        if not retrieval_response.results:
            return PreparedRAGChatRequest(citations=[], messages=[], finish_reason="no_context")

        context_start = perf_counter()
        context = self.context_builder.build(
            list(retrieval_response.results),
            top_k=top_k,
        )
        context_elapsed_ms = (perf_counter() - context_start) * 1000
        _trace(
            request_id,
            "stage=context_build "
            f"elapsed_ms={context_elapsed_ms:.2f} "
            f"evidence_count={len(context.evidence)} "
            f"estimated_tokens={context.total_estimated_tokens}",
        )
        if not context.evidence:
            return PreparedRAGChatRequest(citations=[], messages=[], finish_reason="no_context")

        citation_start = perf_counter()
        citations = self.citation_builder.build(context)
        citation_elapsed_ms = (perf_counter() - citation_start) * 1000
        _trace(
            request_id,
            "stage=citation_build "
            f"elapsed_ms={citation_elapsed_ms:.2f} citation_count={len(citations)}",
        )
        prompt_start = perf_counter()
        messages = self.prompt_builder.build_messages(
            question=question,
            context=context,
            history=history,
        )
        prompt_elapsed_ms = (perf_counter() - prompt_start) * 1000
        prompt_chars = sum(len(message.get("content", "")) for message in messages)
        _trace(
            request_id,
            "stage=prompt_build "
            f"elapsed_ms={prompt_elapsed_ms:.2f} message_count={len(messages)} "
            f"history_count={len(history)} prompt_chars={prompt_chars}",
        )
        return PreparedRAGChatRequest(
            citations=citations,
            messages=messages,
            finish_reason="stop",
        )

    def _no_context_result(self) -> RAGChatResult:
        """构造无可用证据的确定性结果，且不触发推理状态流转。"""

        return RAGChatResult(
            answer=NO_CONTEXT_ANSWER,
            citations=[],
            finish_reason="no_context",
        )

    def _citation_payload(self, citation: Citation) -> dict[str, object]:
        """将 Citation 转换为 streaming sources 事件可序列化结构。"""

        return {
            "id": citation.id,
            "document_id": citation.document_id,
            "version_id": citation.version_id,
            "document_name": citation.document_name,
            "page_number": citation.page_number,
            "excerpt": citation.excerpt,
        }


def _next_stream_delta(iterator: Iterator[str]) -> object:
    """从同步 OGX streaming iterator 读取一个增量或结束哨兵。"""

    return next(iterator, _STREAM_DONE)
