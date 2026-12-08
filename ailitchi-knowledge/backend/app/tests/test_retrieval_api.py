"""
模块名称：Retrieval API 测试模块

职责：验证 Retrieval HTTP API 将请求边界参数传给 RetrievalService。
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.modules.knowledge.router import CurrentUser, get_current_user
from app.modules.retrieval.router import get_retrieval_service
from app.modules.retrieval.schemas import RetrievalSearchResponse


class FakeRetrievalService:
    """测试用 RetrievalService 替身，保持真实 search 参数形状。"""

    def __init__(self) -> None:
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
        return RetrievalSearchResponse(
            knowledge_base_id=str(knowledge_base_id),
            query=query,
            results=[],
        )


@pytest.fixture
def retrieval_api_context() -> tuple[TestClient, FakeRetrievalService, CurrentUser]:
    current_user = CurrentUser(
        id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
        tenant_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
    )
    service = FakeRetrievalService()
    app.dependency_overrides[get_current_user] = lambda: current_user
    app.dependency_overrides[get_retrieval_service] = lambda: service

    try:
        yield TestClient(app), service, current_user
    finally:
        app.dependency_overrides.clear()


def retrieval_payload(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "knowledge_base_id": "00000000-0000-0000-0000-000000000003",
        "query": "当前问题",
    }
    body.update(overrides)
    return body


def test_retrieval_search_passes_document_ids_to_service(
    retrieval_api_context: tuple[TestClient, FakeRetrievalService, CurrentUser],
) -> None:
    client, service, current_user = retrieval_api_context
    document_id = "00000000-0000-0000-0000-000000000004"

    response = client.post(
        "/api/v1/retrieval/search",
        json=retrieval_payload(document_ids=[document_id], top_k=5),
    )

    assert response.status_code == 200
    assert service.calls == [
        {
            "tenant_id": current_user.tenant_id,
            "current_user_id": current_user.id,
            "knowledge_base_id": uuid.UUID("00000000-0000-0000-0000-000000000003"),
            "query": "当前问题",
            "document_ids": [uuid.UUID(document_id)],
            "top_k": 5,
        }
    ]


def test_retrieval_search_empty_document_ids_returns_422_without_service_call(
    retrieval_api_context: tuple[TestClient, FakeRetrievalService, CurrentUser],
) -> None:
    client, service, _current_user = retrieval_api_context

    response = client.post(
        "/api/v1/retrieval/search",
        json=retrieval_payload(document_ids=[]),
    )

    assert response.status_code == 422
    assert service.calls == []
