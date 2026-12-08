from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from app.modules.knowledge.models import KnowledgeBase
from app.modules.knowledge.router import persist_knowledge_write
from app.modules.knowledge.service import KnowledgeService
from app.modules.permission.service import KNOWLEDGE_BASE_RETRIEVE_PERMISSION_CODE


class FakeTransaction:
    def __init__(self) -> None:
        self.pending_knowledge_bases: dict[uuid.UUID, KnowledgeBase] = {}
        self.committed_knowledge_bases: dict[uuid.UUID, KnowledgeBase] = {}
        self.pending_grants: list[Any] = []
        self.committed_grants: list[Any] = []
        self.commit_calls = 0
        self.rollback_calls = 0


class FakeKnowledgeRepository:
    def __init__(self, transaction: FakeTransaction) -> None:
        self.transaction = transaction

    async def create_knowledge_base(self, **kwargs: Any) -> KnowledgeBase:
        knowledge_base = KnowledgeBase(**kwargs)
        knowledge_base.id = uuid.uuid4()
        self.transaction.pending_knowledge_bases[knowledge_base.id] = knowledge_base
        return knowledge_base

    async def refresh_for_response(self, resource: object) -> None:
        return None

    async def commit(self) -> None:
        self.transaction.commit_calls += 1
        self.transaction.committed_knowledge_bases.update(self.transaction.pending_knowledge_bases)
        self.transaction.committed_grants.extend(self.transaction.pending_grants)
        self.transaction.pending_knowledge_bases.clear()
        self.transaction.pending_grants.clear()

    async def rollback(self) -> None:
        self.transaction.rollback_calls += 1
        self.transaction.pending_knowledge_bases.clear()
        self.transaction.pending_grants.clear()


class FakePermissionRepository:
    def __init__(self, transaction: FakeTransaction, *, fail_owner_grant: bool = False) -> None:
        self.transaction = transaction
        self.fail_owner_grant = fail_owner_grant
        self.permission = SimpleNamespace(id=uuid.uuid4(), code=KNOWLEDGE_BASE_RETRIEVE_PERMISSION_CODE)

    async def get_permission_by_code(self, code: str) -> Any:
        if code == KNOWLEDGE_BASE_RETRIEVE_PERMISSION_CODE:
            return self.permission
        return None

    async def get_resource_acl_grant(self, **kwargs: Any) -> Any | None:
        for grant in [*self.transaction.committed_grants, *self.transaction.pending_grants]:
            if (
                grant.tenant_id == kwargs["tenant_id"]
                and grant.permission_id == kwargs["permission_id"]
                and grant.principal_type == kwargs["principal_type"]
                and grant.resource_type == kwargs["resource_type"]
                and grant.knowledge_base_id == kwargs["knowledge_base_id"]
                and grant.document_id == kwargs["document_id"]
                and grant.user_id == kwargs.get("user_id")
                and grant.role_id == kwargs.get("role_id")
                and grant.department_id == kwargs.get("department_id")
            ):
                return grant
        return None

    async def create_resource_acl_grant(self, **kwargs: Any) -> Any:
        if self.fail_owner_grant:
            raise RuntimeError("owner grant write failed")
        grant = SimpleNamespace(id=uuid.uuid4(), **kwargs)
        self.transaction.pending_grants.append(grant)
        return grant

    async def set_resource_acl_grant_enabled(self, grant: Any, enabled: bool) -> Any:
        grant.enabled = enabled
        return grant


class FakePermissionService:
    def __init__(self, repository: FakePermissionRepository) -> None:
        self.repository = repository
        self.calls: list[tuple[uuid.UUID, uuid.UUID, str]] = []

    async def user_has_permission(self, tenant_id: uuid.UUID, user_id: uuid.UUID, code: str) -> bool:
        self.calls.append((tenant_id, user_id, code))
        return True


def build_service(*, fail_owner_grant: bool = False) -> tuple[KnowledgeService, FakeTransaction]:
    transaction = FakeTransaction()
    permission_repository = FakePermissionRepository(
        transaction,
        fail_owner_grant=fail_owner_grant,
    )
    service = KnowledgeService(
        FakeKnowledgeRepository(transaction),
        permission_service=FakePermissionService(permission_repository),
    )
    return service, transaction


def test_create_knowledge_base_atomically_commits_owner_retrieve_grant() -> None:
    tenant_id = uuid.uuid4()
    owner_id = uuid.uuid4()
    service, transaction = build_service()

    async def run_create() -> KnowledgeBase:
        return await persist_knowledge_write(
            service.create_knowledge_base(
                tenant_id=tenant_id,
                current_user_id=owner_id,
                name="Engineering KB",
            ),
            service,
            lambda knowledge_base: knowledge_base,
        )

    knowledge_base = asyncio.run(run_create())

    assert knowledge_base.id in transaction.committed_knowledge_bases
    assert transaction.commit_calls == 1
    assert transaction.rollback_calls == 0
    assert transaction.pending_knowledge_bases == {}
    assert transaction.pending_grants == []

    assert len(transaction.committed_grants) == 1
    grant = transaction.committed_grants[0]
    assert grant.tenant_id == tenant_id
    assert grant.principal_type == "USER"
    assert grant.user_id == owner_id
    assert grant.role_id is None
    assert grant.department_id is None
    assert grant.resource_type == "knowledge_base"
    assert grant.knowledge_base_id == knowledge_base.id
    assert grant.document_id is None
    assert grant.permission_id is not None
    assert grant.enabled is True


def test_owner_grant_failure_rolls_back_pending_knowledge_base() -> None:
    tenant_id = uuid.uuid4()
    owner_id = uuid.uuid4()
    service, transaction = build_service(fail_owner_grant=True)

    async def run_create() -> KnowledgeBase:
        return await persist_knowledge_write(
            service.create_knowledge_base(
                tenant_id=tenant_id,
                current_user_id=owner_id,
                name="Atomic KB",
            ),
            service,
            lambda knowledge_base: knowledge_base,
        )

    with pytest.raises(RuntimeError, match="owner grant write failed"):
        asyncio.run(run_create())

    assert transaction.commit_calls == 0
    assert transaction.rollback_calls == 1
    assert transaction.pending_knowledge_bases == {}
    assert transaction.pending_grants == []
    assert transaction.committed_knowledge_bases == {}
    assert transaction.committed_grants == []
