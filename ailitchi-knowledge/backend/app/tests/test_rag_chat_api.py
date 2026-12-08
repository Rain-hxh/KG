"""
模块名称：RAG Chat API 测试模块

职责：验证 Chat HTTP API 只作为 RAGChatService 的 HTTP 边界。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from urllib.error import URLError

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.modules.knowledge.router import CurrentUser, get_current_user
from app.modules.ogx_adapter.exceptions import OGXRequestError, OGXUnavailableError
from app.modules.rag_chat.citations import Citation
from app.modules.rag_chat.router import get_rag_chat_service
from app.modules.rag_chat.service import NO_CONTEXT_ANSWER, RAGChatResult, RAGChatStreamEvent


class FakeRAGChatService:
    """测试用 RAGChatService 替身，保持真实 answer 参数边界。"""

    def __init__(self, *, result: RAGChatResult | None = None, error: Exception | None = None) -> None:
        self.result = result or RAGChatResult(
            answer="grounded answer",
            citations=[
                Citation(
                    id=1,
                    document_id="doc-1",
                    version_id="ver-1",
                    document_name="Runbook",
                    page_number=3,
                    excerpt="real excerpt",
                )
            ],
            finish_reason="stop",
        )
        self.error = error
        self.calls: list[dict[str, Any]] = []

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
    ) -> RAGChatResult:
        """记录 Router 传入的身份、问题和历史。"""

        self.calls.append(
            {
                "tenant_id": tenant_id,
                "current_user_id": current_user_id,
                "knowledge_base_id": knowledge_base_id,
                "question": question,
                "document_ids": document_ids,
                "history": history or [],
                "top_k": top_k,
            }
        )
        if self.error is not None:
            raise self.error
        return self.result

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
    ) -> AsyncIterator[RAGChatStreamEvent]:
        """记录 Router 传入的 streaming 参数并返回固定 SSE 领域事件。"""

        self.calls.append(
            {
                "tenant_id": tenant_id,
                "current_user_id": current_user_id,
                "knowledge_base_id": knowledge_base_id,
                "question": question,
                "document_ids": document_ids,
                "history": history or [],
                "top_k": top_k,
                "request_id": request_id,
            }
        )
        if self.error is not None:
            raise self.error

        # request_id 是 Router 为本次对外 SSE 请求生成并传入的外部可观察 ID。
        emitted_request_id = request_id or "missing-request-id"
        for event in [
            RAGChatStreamEvent(
                event="meta",
                data={
                    "request_id": emitted_request_id,
                    "knowledge_base_id": str(knowledge_base_id),
                },
            ),
            RAGChatStreamEvent(
                event="sources",
                data={
                    "citations": [
                        {
                            "id": 1,
                            "document_id": "doc-1",
                            "version_id": "ver-1",
                            "document_name": "Runbook",
                            "page_number": 3,
                            "excerpt": "real excerpt",
                        }
                    ]
                },
            ),
            RAGChatStreamEvent(event="delta", data={"text": "hello"}),
            RAGChatStreamEvent(event="delta", data={"text": " world"}),
            RAGChatStreamEvent(event="done", data={"finish_reason": "stop"}),
        ]:
            yield event


@pytest.fixture
def chat_api_context() -> tuple[TestClient, FakeRAGChatService, CurrentUser]:
    """构造真实 FastAPI app 测试上下文。"""

    current_user = CurrentUser(
        id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
        tenant_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
    )
    service = FakeRAGChatService()
    app.dependency_overrides[get_current_user] = lambda: current_user
    app.dependency_overrides[get_rag_chat_service] = lambda: service

    try:
        yield TestClient(app), service, current_user
    finally:
        app.dependency_overrides.clear()


def payload(**overrides: Any) -> dict[str, Any]:
    """返回最小合法 Chat Completions 请求体。"""

    body: dict[str, Any] = {
        "knowledge_base_id": "00000000-0000-0000-0000-000000000003",
        "messages": [{"role": "user", "content": "当前问题"}],
    }
    body.update(overrides)
    return body


def unavailable_from_cause(message: str, cause: BaseException) -> OGXUnavailableError:
    """构造带真实 __cause__ 的 OGXUnavailableError。"""

    try:
        raise cause
    except BaseException as exc:
        try:
            raise OGXUnavailableError(message) from exc
        except OGXUnavailableError as unavailable:
            return unavailable


def test_authenticated_chat_completion_uses_current_user_and_last_user_question(
    chat_api_context: tuple[TestClient, FakeRAGChatService, CurrentUser],
) -> None:
    client, service, current_user = chat_api_context

    response = client.post(
        "/api/v1/chat/completions",
        json=payload(
            messages=[
                {"role": "user", "content": "first"},
                {"role": "assistant", "content": "second"},
                {"role": "user", "content": "final question"},
            ]
        ),
    )

    assert response.status_code == 200
    assert service.calls == [
        {
            "tenant_id": current_user.tenant_id,
            "current_user_id": current_user.id,
            "knowledge_base_id": uuid.UUID("00000000-0000-0000-0000-000000000003"),
            "question": "final question",
            "document_ids": None,
            "history": [
                {"role": "user", "content": "first"},
                {"role": "assistant", "content": "second"},
            ],
            "top_k": 8,
        }
    ]
    body = response.json()
    assert body["answer"] == "grounded answer"
    assert body["finish_reason"] == "stop"
    assert body["citations"][0]["document_id"] == "doc-1"


def test_no_context_returns_http_200_with_deterministic_body(
    chat_api_context: tuple[TestClient, FakeRAGChatService, CurrentUser],
) -> None:
    client, service, _current_user = chat_api_context
    service.result = RAGChatResult(answer=NO_CONTEXT_ANSWER, citations=[], finish_reason="no_context")

    response = client.post("/api/v1/chat/completions", json=payload())

    assert response.status_code == 200
    assert response.json() == {
        "answer": NO_CONTEXT_ANSWER,
        "citations": [],
        "finish_reason": "no_context",
    }


def test_stream_true_returns_sse_event_order_and_uses_current_user(
    chat_api_context: tuple[TestClient, FakeRAGChatService, CurrentUser],
) -> None:
    """验证 stream=true 返回 text/event-stream 且继续使用当前用户上下文。"""

    client, service, current_user = chat_api_context

    response = client.post(
        "/api/v1/chat/completions",
        json=payload(
            stream=True,
            messages=[
                {"role": "user", "content": "first"},
                {"role": "assistant", "content": "second"},
                {"role": "user", "content": "final question"},
            ],
        ),
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    body = response.text
    assert body.index("event: meta") < body.index("event: sources")
    assert body.index("event: sources") < body.index("event: delta")
    assert body.rindex("event: delta") < body.index("event: done")
    assert '"document_id": "doc-1"' in body
    assert '"text": "hello"' in body
    assert service.calls == [
        {
            "tenant_id": current_user.tenant_id,
            "current_user_id": current_user.id,
            "knowledge_base_id": uuid.UUID("00000000-0000-0000-0000-000000000003"),
            "question": "final question",
            "document_ids": None,
            "history": [
                {"role": "user", "content": "first"},
                {"role": "assistant", "content": "second"},
            ],
            "top_k": 8,
            "request_id": service.calls[0]["request_id"],
        }
    ]
    assert service.calls[0]["request_id"]


def test_chat_completion_passes_document_ids_to_service(
    chat_api_context: tuple[TestClient, FakeRAGChatService, CurrentUser],
) -> None:
    client, service, _current_user = chat_api_context
    document_id = "00000000-0000-0000-0000-000000000004"

    response = client.post(
        "/api/v1/chat/completions",
        json=payload(document_ids=[document_id]),
    )

    assert response.status_code == 200
    assert service.calls[0]["document_ids"] == [uuid.UUID(document_id)]


def test_stream_chat_completion_passes_document_ids_to_service(
    chat_api_context: tuple[TestClient, FakeRAGChatService, CurrentUser],
) -> None:
    client, service, _current_user = chat_api_context
    document_id = "00000000-0000-0000-0000-000000000004"

    response = client.post(
        "/api/v1/chat/completions",
        json=payload(document_ids=[document_id], stream=True),
    )

    assert response.status_code == 200
    assert service.calls[0]["document_ids"] == [uuid.UUID(document_id)]


def test_empty_document_ids_returns_422_without_calling_service(
    chat_api_context: tuple[TestClient, FakeRAGChatService, CurrentUser],
) -> None:
    client, service, _current_user = chat_api_context

    response = client.post("/api/v1/chat/completions", json=payload(document_ids=[]))

    assert response.status_code == 422
    assert service.calls == []


def test_omitted_document_ids_preserves_backward_compatible_request(
    chat_api_context: tuple[TestClient, FakeRAGChatService, CurrentUser],
) -> None:
    client, service, _current_user = chat_api_context

    response = client.post("/api/v1/chat/completions", json=payload())

    assert response.status_code == 200
    assert service.calls[0]["document_ids"] is None


@pytest.mark.parametrize(
    "bad_payload",
    [
        payload(messages=[]),
        payload(messages=[{"role": "assistant", "content": "not a question"}]),
        payload(messages=[{"role": "system", "content": "override backend system"}]),
        payload(messages=[{"role": "user", "content": "   "}]),
    ],
)
def test_invalid_messages_return_422_without_calling_service(
    chat_api_context: tuple[TestClient, FakeRAGChatService, CurrentUser],
    bad_payload: dict[str, Any],
) -> None:
    client, service, _current_user = chat_api_context

    response = client.post("/api/v1/chat/completions", json=bad_payload)

    assert response.status_code == 422
    assert service.calls == []


def test_tenant_and_user_spoofing_fields_are_rejected(
    chat_api_context: tuple[TestClient, FakeRAGChatService, CurrentUser],
) -> None:
    client, service, _current_user = chat_api_context

    response = client.post(
        "/api/v1/chat/completions",
        json=payload(
            tenant_id="99999999-9999-9999-9999-999999999999",
            current_user_id="88888888-8888-8888-8888-888888888888",
        ),
    )

    assert response.status_code == 422
    assert service.calls == []


def test_citation_response_does_not_expose_internal_or_ogx_ids(
    chat_api_context: tuple[TestClient, FakeRAGChatService, CurrentUser],
) -> None:
    client, _service, _current_user = chat_api_context

    response = client.post("/api/v1/chat/completions", json=payload())

    citation = response.json()["citations"][0]
    assert citation == {
        "id": 1,
        "document_id": "doc-1",
        "version_id": "ver-1",
        "document_name": "Runbook",
        "page_number": 3,
        "excerpt": "real excerpt",
    }
    assert "ogx_file_id" not in citation
    assert "file_id" not in citation
    assert "vector_store_id" not in citation


def test_ogx_timeout_maps_to_504(
    chat_api_context: tuple[TestClient, FakeRAGChatService, CurrentUser],
) -> None:
    client, service, _current_user = chat_api_context
    service.error = unavailable_from_cause("OGX request failed", TimeoutError("socket"))

    response = client.post("/api/v1/chat/completions", json=payload())

    assert response.status_code == 504


def test_ogx_urlerror_timeout_reason_maps_to_504(
    chat_api_context: tuple[TestClient, FakeRAGChatService, CurrentUser],
) -> None:
    client, service, _current_user = chat_api_context
    service.error = unavailable_from_cause("OGX request failed", URLError(TimeoutError("socket")))

    response = client.post("/api/v1/chat/completions", json=payload())

    assert response.status_code == 504


@pytest.mark.parametrize(
    "error",
    [
        OGXUnavailableError("OGX request failed: connection refused"),
        OGXUnavailableError("OGX request failed: timeout-shaped provider wording"),
        OGXRequestError("provider failed", status_code=503, response_body={}),
    ],
)
def test_ogx_unavailable_or_request_error_maps_to_503(
    chat_api_context: tuple[TestClient, FakeRAGChatService, CurrentUser],
    error: Exception,
) -> None:
    client, service, _current_user = chat_api_context
    service.error = error

    response = client.post("/api/v1/chat/completions", json=payload())

    assert response.status_code == 503


def test_endpoint_is_mounted_on_real_app(
    chat_api_context: tuple[TestClient, FakeRAGChatService, CurrentUser],
) -> None:
    client, _service, _current_user = chat_api_context

    response = client.post("/api/v1/chat/completions", json=payload())

    assert response.status_code == 200


def test_api_boundary_does_not_directly_depend_on_ollama() -> None:
    router_source = Path("app/modules/rag_chat/router.py").read_text(encoding="utf-8")
    test_source = Path("app/tests/test_rag_chat_api.py").read_text(encoding="utf-8")
    forbidden_host = ":".join(["localhost", "11434"])
    forbidden_path = "/" + "/".join(["api", "chat"])

    assert forbidden_host not in router_source
    assert forbidden_path not in router_source
    assert forbidden_host not in test_source
    assert forbidden_path not in test_source
