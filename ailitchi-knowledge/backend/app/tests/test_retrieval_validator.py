"""
模块名称：Retrieval DefensiveValidator 测试模块

职责：验证 OGX Candidate 在进入 API Response 前必须通过 attributes、数据库状态和当前 ACL 二次校验。
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field

import pytest

from app.modules.ogx_adapter.types import RetrievalContent, RetrievalSearchResult
from app.modules.permission.service import AuthorizedScope
from app.modules.retrieval.validator import DefensiveValidator


@dataclass
class FakeKnowledgeRepository:
    retrievable_pairs: set[tuple[uuid.UUID, uuid.UUID]] = field(default_factory=set)
    error: Exception | None = None
    calls: list[dict[str, object]] = field(default_factory=list)

    async def list_retrievable_document_version_pairs(
        self,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        document_version_pairs: set[tuple[uuid.UUID, uuid.UUID]],
    ) -> set[tuple[uuid.UUID, uuid.UUID]]:
        self.calls.append(
            {
                "tenant_id": tenant_id,
                "knowledge_base_id": knowledge_base_id,
                "document_version_pairs": set(document_version_pairs),
            }
        )
        if self.error is not None:
            raise self.error
        return set(document_version_pairs) & set(self.retrievable_pairs)


@dataclass
class FakePermissionService:
    authorized_document_ids: set[uuid.UUID] = field(default_factory=set)
    error: Exception | None = None
    calls: list[dict[str, object]] = field(default_factory=list)

    async def filter_authorized_retrieval_document_ids(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        document_ids: set[uuid.UUID],
    ) -> set[uuid.UUID]:
        self.calls.append(
            {
                "tenant_id": tenant_id,
                "current_user_id": current_user_id,
                "knowledge_base_id": knowledge_base_id,
                "document_ids": set(document_ids),
            }
        )
        if self.error is not None:
            raise self.error
        return set(document_ids) & set(self.authorized_document_ids)


def make_scope(
    *,
    tenant_id: uuid.UUID,
    knowledge_base_id: uuid.UUID,
    all_documents: bool = False,
    document_ids: set[uuid.UUID] | None = None,
) -> AuthorizedScope:
    return AuthorizedScope(
        tenant_id=tenant_id,
        knowledge_base_id=knowledge_base_id,
        action="retrieve",
        all_documents=all_documents,
        document_ids=frozenset(document_ids or set()),
    )


def make_result(
    *,
    tenant_id: uuid.UUID,
    knowledge_base_id: uuid.UUID,
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    file_id: str = "file-1",
    text: str = "authorized content",
    attributes_override: dict[str, object] | None = None,
) -> RetrievalSearchResult:
    attributes: dict[str, object] = {
        "ailitchi_tenant_id": str(tenant_id),
        "ailitchi_kb_id": str(knowledge_base_id),
        "ailitchi_document_id": str(document_id),
        "ailitchi_version_id": str(version_id),
    }
    if attributes_override:
        attributes.update(attributes_override)
    return RetrievalSearchResult(
        file_id=file_id,
        filename=f"{file_id}.txt",
        score=0.8,
        attributes=attributes,
        content=(RetrievalContent(type="text", text=text),),
    )


def validate(
    *,
    repository: FakeKnowledgeRepository,
    permission_service: FakePermissionService,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    knowledge_base_id: uuid.UUID,
    scope: AuthorizedScope,
    candidates: list[RetrievalSearchResult],
) -> list[RetrievalSearchResult]:
    return asyncio.run(
        DefensiveValidator(
            knowledge_repository=repository,
            permission_service=permission_service,
        ).filter_authorized_results(
            tenant_id=tenant_id,
            current_user_id=user_id,
            knowledge_base_id=knowledge_base_id,
            scope=scope,
            candidates=candidates,
        )
    )


def test_valid_authorized_candidate_is_kept() -> None:
    tenant_id = uuid.uuid4()
    user_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    document_id = uuid.uuid4()
    version_id = uuid.uuid4()
    candidate = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=document_id,
        version_id=version_id,
    )
    repository = FakeKnowledgeRepository(retrievable_pairs={(document_id, version_id)})
    permission_service = FakePermissionService(authorized_document_ids={document_id})

    results = validate(
        repository=repository,
        permission_service=permission_service,
        tenant_id=tenant_id,
        user_id=user_id,
        knowledge_base_id=kb_id,
        scope=make_scope(
            tenant_id=tenant_id,
            knowledge_base_id=kb_id,
            document_ids={document_id},
        ),
        candidates=[candidate],
    )

    assert results == [candidate]
    assert repository.calls[0]["document_version_pairs"] == {(document_id, version_id)}
    assert permission_service.calls[0]["document_ids"] == {document_id}


@pytest.mark.parametrize(
    "missing_key",
    [
        "ailitchi_tenant_id",
        "ailitchi_kb_id",
        "ailitchi_document_id",
        "ailitchi_version_id",
    ],
)
def test_missing_required_attribute_is_dropped(missing_key: str) -> None:
    tenant_id = uuid.uuid4()
    user_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    document_id = uuid.uuid4()
    version_id = uuid.uuid4()
    candidate = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=document_id,
        version_id=version_id,
    )
    candidate.attributes.pop(missing_key)
    repository = FakeKnowledgeRepository(retrievable_pairs={(document_id, version_id)})
    permission_service = FakePermissionService(authorized_document_ids={document_id})

    results = validate(
        repository=repository,
        permission_service=permission_service,
        tenant_id=tenant_id,
        user_id=user_id,
        knowledge_base_id=kb_id,
        scope=make_scope(
            tenant_id=tenant_id,
            knowledge_base_id=kb_id,
            document_ids={document_id},
        ),
        candidates=[candidate],
    )

    assert results == []
    assert repository.calls == []
    assert permission_service.calls == []


def test_invalid_uuid_attribute_is_dropped() -> None:
    tenant_id = uuid.uuid4()
    user_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    document_id = uuid.uuid4()
    version_id = uuid.uuid4()
    candidate = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=document_id,
        version_id=version_id,
        attributes_override={"ailitchi_document_id": "not-a-uuid"},
    )
    repository = FakeKnowledgeRepository()
    permission_service = FakePermissionService()

    results = validate(
        repository=repository,
        permission_service=permission_service,
        tenant_id=tenant_id,
        user_id=user_id,
        knowledge_base_id=kb_id,
        scope=make_scope(
            tenant_id=tenant_id,
            knowledge_base_id=kb_id,
            all_documents=True,
        ),
        candidates=[candidate],
    )

    assert results == []
    assert repository.calls == []


def test_wrong_tenant_candidate_is_dropped() -> None:
    tenant_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    document_id = uuid.uuid4()
    version_id = uuid.uuid4()
    candidate = make_result(
        tenant_id=uuid.uuid4(),
        knowledge_base_id=kb_id,
        document_id=document_id,
        version_id=version_id,
    )
    repository = FakeKnowledgeRepository()
    permission_service = FakePermissionService()

    results = validate(
        repository=repository,
        permission_service=permission_service,
        tenant_id=tenant_id,
        user_id=uuid.uuid4(),
        knowledge_base_id=kb_id,
        scope=make_scope(
            tenant_id=tenant_id,
            knowledge_base_id=kb_id,
            all_documents=True,
        ),
        candidates=[candidate],
    )

    assert results == []
    assert repository.calls == []


def test_wrong_knowledge_base_candidate_is_dropped() -> None:
    tenant_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    document_id = uuid.uuid4()
    version_id = uuid.uuid4()
    candidate = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=uuid.uuid4(),
        document_id=document_id,
        version_id=version_id,
    )
    repository = FakeKnowledgeRepository()
    permission_service = FakePermissionService()

    results = validate(
        repository=repository,
        permission_service=permission_service,
        tenant_id=tenant_id,
        user_id=uuid.uuid4(),
        knowledge_base_id=kb_id,
        scope=make_scope(
            tenant_id=tenant_id,
            knowledge_base_id=kb_id,
            all_documents=True,
        ),
        candidates=[candidate],
    )

    assert results == []
    assert repository.calls == []


def test_candidate_outside_initial_document_scope_is_dropped_before_db() -> None:
    tenant_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    allowed_document_id = uuid.uuid4()
    unauthorized_document_id = uuid.uuid4()
    version_id = uuid.uuid4()
    candidate = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=unauthorized_document_id,
        version_id=version_id,
    )
    repository = FakeKnowledgeRepository(
        retrievable_pairs={(unauthorized_document_id, version_id)}
    )
    permission_service = FakePermissionService(
        authorized_document_ids={unauthorized_document_id}
    )

    results = validate(
        repository=repository,
        permission_service=permission_service,
        tenant_id=tenant_id,
        user_id=uuid.uuid4(),
        knowledge_base_id=kb_id,
        scope=make_scope(
            tenant_id=tenant_id,
            knowledge_base_id=kb_id,
            document_ids={allowed_document_id},
        ),
        candidates=[candidate],
    )

    assert results == []
    assert repository.calls == []


def test_non_retrievable_document_version_pair_is_dropped() -> None:
    tenant_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    document_id = uuid.uuid4()
    version_id = uuid.uuid4()
    candidate = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=document_id,
        version_id=version_id,
    )
    repository = FakeKnowledgeRepository(retrievable_pairs=set())
    permission_service = FakePermissionService(authorized_document_ids={document_id})

    results = validate(
        repository=repository,
        permission_service=permission_service,
        tenant_id=tenant_id,
        user_id=uuid.uuid4(),
        knowledge_base_id=kb_id,
        scope=make_scope(
            tenant_id=tenant_id,
            knowledge_base_id=kb_id,
            document_ids={document_id},
        ),
        candidates=[candidate],
    )

    assert results == []
    assert len(repository.calls) == 1
    assert permission_service.calls == []


def test_revoked_acl_is_dropped_by_second_permission_check() -> None:
    tenant_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    document_id = uuid.uuid4()
    version_id = uuid.uuid4()
    candidate = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=document_id,
        version_id=version_id,
    )
    repository = FakeKnowledgeRepository(retrievable_pairs={(document_id, version_id)})
    permission_service = FakePermissionService(authorized_document_ids=set())

    results = validate(
        repository=repository,
        permission_service=permission_service,
        tenant_id=tenant_id,
        user_id=uuid.uuid4(),
        knowledge_base_id=kb_id,
        scope=make_scope(
            tenant_id=tenant_id,
            knowledge_base_id=kb_id,
            document_ids={document_id},
        ),
        candidates=[candidate],
    )

    assert results == []
    assert permission_service.calls[0]["document_ids"] == {document_id}


def test_all_documents_scope_still_requires_current_acl_recheck() -> None:
    tenant_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    document_id = uuid.uuid4()
    version_id = uuid.uuid4()
    candidate = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=document_id,
        version_id=version_id,
    )
    repository = FakeKnowledgeRepository(retrievable_pairs={(document_id, version_id)})
    permission_service = FakePermissionService(authorized_document_ids=set())

    results = validate(
        repository=repository,
        permission_service=permission_service,
        tenant_id=tenant_id,
        user_id=uuid.uuid4(),
        knowledge_base_id=kb_id,
        scope=make_scope(
            tenant_id=tenant_id,
            knowledge_base_id=kb_id,
            all_documents=True,
        ),
        candidates=[candidate],
    )

    assert results == []


def test_database_validation_error_propagates_and_does_not_return_candidate() -> None:
    tenant_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    document_id = uuid.uuid4()
    version_id = uuid.uuid4()
    candidate = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=document_id,
        version_id=version_id,
    )
    repository = FakeKnowledgeRepository(error=RuntimeError("database unavailable"))
    permission_service = FakePermissionService(authorized_document_ids={document_id})

    with pytest.raises(RuntimeError, match="database unavailable"):
        validate(
            repository=repository,
            permission_service=permission_service,
            tenant_id=tenant_id,
            user_id=uuid.uuid4(),
            knowledge_base_id=kb_id,
            scope=make_scope(
                tenant_id=tenant_id,
                knowledge_base_id=kb_id,
                document_ids={document_id},
            ),
            candidates=[candidate],
        )


def test_permission_recheck_error_propagates_and_does_not_return_candidate() -> None:
    tenant_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    document_id = uuid.uuid4()
    version_id = uuid.uuid4()
    candidate = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=document_id,
        version_id=version_id,
    )
    repository = FakeKnowledgeRepository(retrievable_pairs={(document_id, version_id)})
    permission_service = FakePermissionService(error=RuntimeError("permission database unavailable"))

    with pytest.raises(RuntimeError, match="permission database unavailable"):
        validate(
            repository=repository,
            permission_service=permission_service,
            tenant_id=tenant_id,
            user_id=uuid.uuid4(),
            knowledge_base_id=kb_id,
            scope=make_scope(
                tenant_id=tenant_id,
                knowledge_base_id=kb_id,
                document_ids={document_id},
            ),
            candidates=[candidate],
        )
