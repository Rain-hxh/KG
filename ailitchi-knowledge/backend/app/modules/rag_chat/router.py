"""
模块名称：RAG Chat REST API 路由模块

职责：将 RAG Chat Service 暴露为 FastAPI HTTP API。

主要能力：
- 提供 POST /api/v1/chat/completions。
- 在 stream=true 时返回 text/event-stream。
- 复用现有 Bearer JWT 当前用户依赖。
- 复用现有 RetrievalService 依赖实例化方式。
- 将 OGX Adapter 异常在 HTTP 边界做最小状态码映射。

依赖：FastAPI、CurrentUser、RetrievalService、OGXInferenceAdapter、RAGChatService。

不负责内容：
- 不实现前端、聊天记录数据库、query rewrite、reranker 或 citation validator。
- 不直接调用 RetrievalService、ContextBuilder、PromptBuilder 或 Ollama。
- 不重新实现 ACL、PermissionService、AuthorizedScope、OGX pre-filter 或 DB defensive validation。
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Annotated
from urllib.error import URLError

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse

from app.core.config import settings
from app.modules.knowledge.router import CurrentUser, get_current_user
from app.modules.ogx_adapter.exceptions import OGXRequestError, OGXUnavailableError
from app.modules.ogx_adapter.inference_adapter import OGXInferenceAdapter
from app.modules.rag_chat.schemas import ChatCompletionsRequest, ChatCompletionsResponse
from app.modules.rag_chat.service import RAGChatResult, RAGChatService, RAGChatStreamEvent
from app.modules.retrieval.router import get_retrieval_service
from app.modules.retrieval.service import KnowledgeBaseNotSearchableError, RetrievalService


router = APIRouter(prefix="/api/v1/chat", tags=["rag-chat"])


async def get_inference_adapter() -> OGXInferenceAdapter:
    """构造 OGXInferenceAdapter 依赖。

    OGX model id、base_url、api_key 和 timeout 均来自项目 Settings/OGXClient 体系。
    """

    return OGXInferenceAdapter()


async def get_rag_chat_service(
    retrieval_service: Annotated[RetrievalService, Depends(get_retrieval_service)],
    inference_adapter: Annotated[OGXInferenceAdapter, Depends(get_inference_adapter)],
) -> RAGChatService:
    """构造 RAGChatService 依赖。"""

    return RAGChatService(
        retrieval_service=retrieval_service,
        inference_adapter=inference_adapter,
    )


@router.post("/completions", response_model=ChatCompletionsResponse)
async def chat_completions(
    payload: ChatCompletionsRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[RAGChatService, Depends(get_rag_chat_service)],
) -> ChatCompletionsResponse | StreamingResponse:
    """执行 RAG Chat Completions API。

    payload 只提供 knowledge_base_id 和 messages；tenant_id/current_user_id 只来自
    Bearer JWT 当前用户上下文。stream=false 保持原有状态流转；stream=true 返回
    meta -> sources -> delta -> done SSE 事件。本层不提供裸 LLM fallback。
    """

    if payload.stream:
        # request_id 是 Ailitchi 对外暴露的本次 SSE 请求 ID，来源为服务端生成 UUID。
        request_id = str(uuid.uuid4())
        return StreamingResponse(
            _stream_chat_events(
                service=service,
                current_user=current_user,
                payload=payload,
                request_id=request_id,
            ),
            media_type="text/event-stream",
        )

    try:
        result = await service.answer(
            tenant_id=current_user.tenant_id,
            current_user_id=current_user.id,
            knowledge_base_id=payload.knowledge_base_id,
            document_ids=payload.document_ids,
            question=payload.question,
            history=payload.history,
            top_k=settings.rag_top_k,
            thinking=payload.thinking,
        )
    except OGXUnavailableError as exc:
        if _is_timeout_error(exc):
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="OGX inference timed out",
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="OGX inference unavailable",
        ) from exc
    except OGXRequestError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="OGX inference failed",
        ) from exc
    except ValueError as exc:
        if isinstance(exc, KnowledgeBaseNotSearchableError):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Knowledge base is not searchable yet",
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Resource not found",
        ) from exc

    return _to_response(result)


async def _stream_chat_events(
    *,
    service: RAGChatService,
    current_user: CurrentUser,
    payload: ChatCompletionsRequest,
    request_id: str,
) -> AsyncIterator[str]:
    """将 RAGChatService streaming 领域事件编码为 SSE 文本。

    状态流转由 Service 保证；Router 仅做 HTTP/SSE 协议编码，不修改 ACL 或 Retrieval 参数。
    """

    async for event in service.stream_answer(
        tenant_id=current_user.tenant_id,
        current_user_id=current_user.id,
        knowledge_base_id=payload.knowledge_base_id,
        document_ids=payload.document_ids,
        question=payload.question,
        history=payload.history,
        top_k=settings.rag_top_k,
        request_id=request_id,
        thinking=payload.thinking,
    ):
        yield _format_sse_event(event)


def _format_sse_event(event: RAGChatStreamEvent) -> str:
    """将单个领域事件格式化为 Server-Sent Events 数据块。"""

    # ensure_ascii=False 保留中文 no_context 文案；浏览器按 text/event-stream UTF-8 读取。
    data = json.dumps(event.data, ensure_ascii=False)
    return f"event: {event.event}\ndata: {data}\n\n"


def _to_response(result: RAGChatResult) -> ChatCompletionsResponse:
    """将 RAGChatService 领域结果转换为 HTTP response schema。"""

    return ChatCompletionsResponse(
        answer=result.answer,
        citations=[
            {
                "id": citation.id,
                "document_id": citation.document_id,
                "version_id": citation.version_id,
                "document_name": citation.document_name,
                "page_number": citation.page_number,
                "excerpt": citation.excerpt,
            }
            for citation in result.citations
        ],
        finish_reason=result.finish_reason,
    )


def _is_timeout_error(exc: OGXUnavailableError) -> bool:
    """识别现有 OGXUnavailableError cause chain 中的 timeout 语义。"""

    return any(_is_timeout_like(cause) for cause in _iter_exception_chain(exc))


def _iter_exception_chain(exc: BaseException):
    """遍历异常 cause chain，并展开 URLError.reason。

    OGXClient 使用 ``raise OGXUnavailableError(...) from exc`` 保留真实底层异常；
    urllib 传输失败时可能将 TimeoutError 包装在 URLError.reason 中。
    """

    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        if isinstance(current, URLError) and isinstance(current.reason, BaseException):
            reason = current.reason
            if id(reason) not in seen:
                yield reason
        current = current.__cause__


def _is_timeout_like(exc: BaseException) -> bool:
    """判断异常对象本身是否是标准库 timeout 类型。"""

    return isinstance(exc, TimeoutError)
