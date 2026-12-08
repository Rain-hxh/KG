from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest

from app.modules.knowledge.models import KnowledgeBase
from app.modules.knowledge.service import KnowledgeService
from app.modules.ogx_adapter.exceptions import OGXUnavailableError
from app.modules.ogx_adapter.types import OGXVectorStore


class FakeKnowledgeRepository:
    def __init__(self) -> None:
        self.created_knowledge_bases: list[KnowledgeBase] = []

    async def create_knowledge_base(self, **kwargs: Any) -> KnowledgeBase:
        knowledge_base = KnowledgeBase(**kwargs)
        knowledge_base.id = uuid.uuid4()
        self.created_knowledge_bases.append(knowledge_base)
        return knowledge_base


class AllowAllPermissionService:
    async def user_has_permission(self, tenant_id: uuid.UUID, user_id: uuid.UUID, code: str) -> bool:
        return True


class SuccessfulVectorStoreAdapter:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def create_vector_store(self, *, name: str, metadata: dict[str, Any]) -> OGXVectorStore:
        self.calls.append({"name": name, "metadata": metadata})
        return OGXVectorStore(
            id="vs_123",
            name=name,
            status="ready",
            raw={"id": "vs_123", "name": name, "status": "ready"},
        )


class FailingVectorStoreAdapter:
    def create_vector_store(self, *, name: str, metadata: dict[str, Any]) -> OGXVectorStore:
        raise OGXUnavailableError("OGX unavailable")


def test_create_knowledge_base_syncs_ogx_vector_store_before_local_create() -> None:
    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    repository = FakeKnowledgeRepository()
    vector_store_adapter = SuccessfulVectorStoreAdapter()
    service = KnowledgeService(
        repository,
        permission_service=AllowAllPermissionService(),
        vector_store_adapter=vector_store_adapter,
    )

    knowledge_base = asyncio.run(
        service.create_knowledge_base(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            name="Engineering KB",
            metadata={"department_ids": []},
        )
    )

    assert knowledge_base.ogx_vector_store_id == "vs_123"
    assert len(repository.created_knowledge_bases) == 1
    assert vector_store_adapter.calls == [
        {
            "name": "Engineering KB",
            "metadata": {
                "tenant_id": str(tenant_id),
                "created_by": str(current_user_id),
                "ailitchi_purpose": "knowledge_base",
            },
        }
    ]


def test_create_knowledge_base_does_not_create_local_record_when_ogx_fails() -> None:
    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    repository = FakeKnowledgeRepository()
    service = KnowledgeService(
        repository,
        permission_service=AllowAllPermissionService(),
        vector_store_adapter=FailingVectorStoreAdapter(),
    )

    with pytest.raises(OGXUnavailableError):
        asyncio.run(
            service.create_knowledge_base(
                tenant_id=tenant_id,
                current_user_id=current_user_id,
                name="Engineering KB",
            )
        )

    assert repository.created_knowledge_bases == []
