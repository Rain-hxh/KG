"""
模块名称：Permission-aware RetrievalService 测试模块

职责：验证 Phase 5 的“先授权 -> 安全 OGX pre-filter -> 二次校验 -> Response”完整业务编排。
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from typing import Any

import pytest

from app.modules.ogx_adapter.types import RetrievalContent, RetrievalSearchResult
from app.modules.permission.service import AuthorizedScope
from app.modules.retrieval.filter_compiler import FilterCompiler
from app.modules.retrieval.service import KnowledgeBaseNotSearchableError, RetrievalService
from app.modules.retrieval.validator import DefensiveValidator


@dataclass
class FakeKnowledgeBase:
    id: uuid.UUID
    tenant_id: uuid.UUID
    ogx_vector_store_id: str | None


class FakeKnowledgeService:
    def __init__(
        self,
        knowledge_base: FakeKnowledgeBase | None = None,
        error: Exception | None = None,
    ) -> None:
        self.knowledge_base = knowledge_base
        self.error = error
        self.calls: list[tuple[uuid.UUID, uuid.UUID]] = []

    async def get_knowledge_base(
        self,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
    ) -> FakeKnowledgeBase:
        self.calls.append((tenant_id, knowledge_base_id))
        if self.error is not None:
            raise self.error
        assert self.knowledge_base is not None
        return self.knowledge_base


class FakePermissionService:
    def __init__(
        self,
        scope: AuthorizedScope,
        *,
        currently_authorized_document_ids: set[uuid.UUID] | None = None,
    ) -> None:
        self.scope = scope
        self.currently_authorized_document_ids = (
            set(currently_authorized_document_ids)
            if currently_authorized_document_ids is not None
            else set(scope.document_ids)
        )
        self.resolve_calls: list[dict[str, uuid.UUID]] = []
        self.recheck_calls: list[dict[str, object]] = []

    async def resolve_retrieval_scope(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
    ) -> AuthorizedScope:
        self.resolve_calls.append(
            {
                "tenant_id": tenant_id,
                "current_user_id": current_user_id,
                "knowledge_base_id": knowledge_base_id,
            }
        )
        return self.scope

    async def filter_authorized_retrieval_document_ids(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        document_ids: set[uuid.UUID],
    ) -> set[uuid.UUID]:
        self.recheck_calls.append(
            {
                "tenant_id": tenant_id,
                "current_user_id": current_user_id,
                "knowledge_base_id": knowledge_base_id,
                "document_ids": set(document_ids),
            }
        )
        if self.scope.all_documents and self.currently_authorized_document_ids == set():
            # all_documents tests that need "still authorized" explicitly set candidate ids.
            return set()
        return set(document_ids) & self.currently_authorized_document_ids


class FakeRetrievalAdapter:
    def __init__(
        self,
        *,
        results_by_document_id: dict[str | None, list[RetrievalSearchResult]] | None = None,
        ignore_filters_results: list[RetrievalSearchResult] | None = None,
    ) -> None:
        self.results_by_document_id = results_by_document_id or {}
        self.ignore_filters_results = ignore_filters_results
        self.calls: list[dict[str, Any]] = []

    async def search(
        self,
        *,
        vector_store_id: str,
        query: str,
        max_num_results: int,
        filters: dict[str, Any] | None = None,
        rewrite_query: bool = False,
        search_mode: str = "vector",
    ) -> list[RetrievalSearchResult]:
        self.calls.append(
            {
                "vector_store_id": vector_store_id,
                "query": query,
                "max_num_results": max_num_results,
                "filters": filters,
                "rewrite_query": rewrite_query,
                "search_mode": search_mode,
            }
        )
        if self.ignore_filters_results is not None:
            return list(self.ignore_filters_results)
        document_key = filters["value"] if filters is not None else None
        return list(self.results_by_document_id.get(document_key, []))


class PassthroughValidator:
    def __init__(
        self,
        *,
        keep_file_ids: set[str] | None = None,
    ) -> None:
        self.keep_file_ids = keep_file_ids
        self.calls: list[dict[str, object]] = []

    async def filter_authorized_results(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        scope: AuthorizedScope,
        candidates: list[RetrievalSearchResult],
    ) -> list[RetrievalSearchResult]:
        self.calls.append(
            {
                "tenant_id": tenant_id,
                "current_user_id": current_user_id,
                "knowledge_base_id": knowledge_base_id,
                "scope": scope,
                "candidates": list(candidates),
            }
        )
        if self.keep_file_ids is None:
            return list(candidates)
        return [candidate for candidate in candidates if candidate.file_id in self.keep_file_ids]


@dataclass
class FakeValidatorKnowledgeRepository:
    retrievable_pairs: set[tuple[uuid.UUID, uuid.UUID]] = field(default_factory=set)

    async def list_retrievable_document_version_pairs(
        self,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        document_version_pairs: set[tuple[uuid.UUID, uuid.UUID]],
    ) -> set[tuple[uuid.UUID, uuid.UUID]]:
        return set(document_version_pairs) & set(self.retrievable_pairs)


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
    file_id: str,
    score: float,
    text: str | None = None,
) -> RetrievalSearchResult:
    return RetrievalSearchResult(
        file_id=file_id,
        filename=f"{file_id}.txt",
        score=score,
        attributes={
            "ailitchi_tenant_id": str(tenant_id),
            "ailitchi_kb_id": str(knowledge_base_id),
            "ailitchi_document_id": str(document_id),
            "ailitchi_version_id": str(version_id),
        },
        content=(
            RetrievalContent(
                type="text",
                text=text or f"content-{file_id}",
            ),
        ),
    )


def build_service(
    *,
    knowledge_service: FakeKnowledgeService,
    permission_service: FakePermissionService,
    retrieval_adapter: FakeRetrievalAdapter,
    defensive_validator: Any,
) -> RetrievalService:
    return RetrievalService(
        knowledge_service=knowledge_service,
        permission_service=permission_service,
        filter_compiler=FilterCompiler(),
        retrieval_adapter=retrieval_adapter,
        defensive_validator=defensive_validator,
    )


def test_empty_scope_returns_empty_and_never_calls_ogx() -> None:
    tenant_id = uuid.uuid4()
    user_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    kb = FakeKnowledgeBase(id=kb_id, tenant_id=tenant_id, ogx_vector_store_id="vs-1")
    permission_service = FakePermissionService(
        make_scope(tenant_id=tenant_id, knowledge_base_id=kb_id)
    )
    adapter = FakeRetrievalAdapter()
    validator = PassthroughValidator()

    response = asyncio.run(
        build_service(
            knowledge_service=FakeKnowledgeService(kb),
            permission_service=permission_service,
            retrieval_adapter=adapter,
            defensive_validator=validator,
        ).search(
            tenant_id=tenant_id,
            current_user_id=user_id,
            knowledge_base_id=kb_id,
            query="secret",
            top_k=10,
        )
    )

    assert response.results == []
    assert adapter.calls == []
    assert validator.calls == []


def test_missing_vector_store_id_raises_after_nonempty_scope_without_calling_ogx() -> None:
    tenant_id = uuid.uuid4()
    user_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    document_id = uuid.uuid4()
    kb = FakeKnowledgeBase(id=kb_id, tenant_id=tenant_id, ogx_vector_store_id=None)
    permission_service = FakePermissionService(
        make_scope(
            tenant_id=tenant_id,
            knowledge_base_id=kb_id,
            document_ids={document_id},
        )
    )
    adapter = FakeRetrievalAdapter()

    with pytest.raises(KnowledgeBaseNotSearchableError):
        asyncio.run(
            build_service(
                knowledge_service=FakeKnowledgeService(kb),
                permission_service=permission_service,
                retrieval_adapter=adapter,
                defensive_validator=PassthroughValidator(),
            ).search(
                tenant_id=tenant_id,
                current_user_id=user_id,
                knowledge_base_id=kb_id,
                query="query",
                top_k=10,
            )
        )

    assert adapter.calls == []


def test_knowledge_base_lookup_error_is_preserved_before_permission_resolution() -> None:
    tenant_id = uuid.uuid4()
    user_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    permission_service = FakePermissionService(
        make_scope(tenant_id=tenant_id, knowledge_base_id=kb_id)
    )

    with pytest.raises(ValueError, match="not found"):
        asyncio.run(
            build_service(
                knowledge_service=FakeKnowledgeService(error=ValueError("not found")),
                permission_service=permission_service,
                retrieval_adapter=FakeRetrievalAdapter(),
                defensive_validator=PassthroughValidator(),
            ).search(
                tenant_id=tenant_id,
                current_user_id=user_id,
                knowledge_base_id=kb_id,
                query="query",
                top_k=10,
            )
        )

    assert permission_service.resolve_calls == []


def test_single_document_scope_uses_document_eq_filter() -> None:
    tenant_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    document_id = uuid.uuid4()
    version_id = uuid.uuid4()
    result = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=document_id,
        version_id=version_id,
        file_id="file-a",
        score=0.8,
    )
    scope = make_scope(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_ids={document_id},
    )
    adapter = FakeRetrievalAdapter(
        results_by_document_id={str(document_id): [result]}
    )

    response = asyncio.run(
        build_service(
            knowledge_service=FakeKnowledgeService(
                FakeKnowledgeBase(kb_id, tenant_id, "vs-1")
            ),
            permission_service=FakePermissionService(scope),
            retrieval_adapter=adapter,
            defensive_validator=PassthroughValidator(),
        ).search(
            tenant_id=tenant_id,
            current_user_id=uuid.uuid4(),
            knowledge_base_id=kb_id,
            query="query",
            top_k=10,
        )
    )

    assert len(adapter.calls) == 1
    assert adapter.calls[0]["filters"] == {
        "type": "eq",
        "key": "ailitchi_document_id",
        "value": str(document_id),
    }
    assert [item.file_id for item in response.results] == ["file-a"]


def test_multiple_document_scope_fans_out_without_unfiltered_fallback() -> None:
    tenant_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    document_a = uuid.uuid4()
    document_b = uuid.uuid4()
    version_a = uuid.uuid4()
    version_b = uuid.uuid4()
    scope = make_scope(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_ids={document_a, document_b},
    )
    adapter = FakeRetrievalAdapter(
        results_by_document_id={
            str(document_a): [
                make_result(
                    tenant_id=tenant_id,
                    knowledge_base_id=kb_id,
                    document_id=document_a,
                    version_id=version_a,
                    file_id="file-a",
                    score=0.6,
                )
            ],
            str(document_b): [
                make_result(
                    tenant_id=tenant_id,
                    knowledge_base_id=kb_id,
                    document_id=document_b,
                    version_id=version_b,
                    file_id="file-b",
                    score=0.9,
                )
            ],
        }
    )

    response = asyncio.run(
        build_service(
            knowledge_service=FakeKnowledgeService(
                FakeKnowledgeBase(kb_id, tenant_id, "vs-1")
            ),
            permission_service=FakePermissionService(scope),
            retrieval_adapter=adapter,
            defensive_validator=PassthroughValidator(),
        ).search(
            tenant_id=tenant_id,
            current_user_id=uuid.uuid4(),
            knowledge_base_id=kb_id,
            query="query",
            top_k=10,
        )
    )

    assert len(adapter.calls) == 2
    assert all(call["filters"] is not None for call in adapter.calls)
    assert {
        call["filters"]["value"]
        for call in adapter.calls
    } == {str(document_a), str(document_b)}
    assert [item.file_id for item in response.results] == ["file-b", "file-a"]


def test_deduplicate_keeps_higher_score_before_final_response() -> None:
    tenant_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    document_a = uuid.uuid4()
    document_b = uuid.uuid4()
    version_id = uuid.uuid4()
    duplicate_low = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=document_a,
        version_id=version_id,
        file_id="same-file",
        score=0.2,
        text="same chunk",
    )
    duplicate_high = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=document_a,
        version_id=version_id,
        file_id="same-file",
        score=0.9,
        text="same chunk",
    )
    other = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=document_b,
        version_id=uuid.uuid4(),
        file_id="other-file",
        score=0.7,
    )
    scope = make_scope(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_ids={document_a, document_b},
    )
    adapter = FakeRetrievalAdapter(
        results_by_document_id={
            str(document_a): [duplicate_low, duplicate_high],
            str(document_b): [other],
        }
    )

    response = asyncio.run(
        build_service(
            knowledge_service=FakeKnowledgeService(
                FakeKnowledgeBase(kb_id, tenant_id, "vs-1")
            ),
            permission_service=FakePermissionService(scope),
            retrieval_adapter=adapter,
            defensive_validator=PassthroughValidator(),
        ).search(
            tenant_id=tenant_id,
            current_user_id=uuid.uuid4(),
            knowledge_base_id=kb_id,
            query="query",
            top_k=10,
        )
    )

    assert [item.file_id for item in response.results] == ["same-file", "other-file"]
    assert response.results[0].score == 0.9


def test_final_top_k_is_applied_after_defensive_validation() -> None:
    tenant_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    document_id = uuid.uuid4()
    version_id = uuid.uuid4()
    high = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=document_id,
        version_id=version_id,
        file_id="high",
        score=0.99,
    )
    allowed = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=document_id,
        version_id=version_id,
        file_id="allowed",
        score=0.70,
    )
    lower = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=document_id,
        version_id=version_id,
        file_id="lower",
        score=0.60,
    )
    scope = make_scope(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_ids={document_id},
    )
    adapter = FakeRetrievalAdapter(
        results_by_document_id={str(document_id): [high, allowed, lower]}
    )

    response = asyncio.run(
        build_service(
            knowledge_service=FakeKnowledgeService(
                FakeKnowledgeBase(kb_id, tenant_id, "vs-1")
            ),
            permission_service=FakePermissionService(scope),
            retrieval_adapter=adapter,
            defensive_validator=PassthroughValidator(
                keep_file_ids={"allowed", "lower"}
            ),
        ).search(
            tenant_id=tenant_id,
            current_user_id=uuid.uuid4(),
            knowledge_base_id=kb_id,
            query="query",
            top_k=1,
        )
    )

    assert [item.file_id for item in response.results] == ["allowed"]


def test_kb_all_documents_scope_uses_current_vector_store_and_still_calls_validator() -> None:
    tenant_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    document_id = uuid.uuid4()
    version_id = uuid.uuid4()
    result = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=document_id,
        version_id=version_id,
        file_id="file-a",
        score=0.8,
    )
    scope = make_scope(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        all_documents=True,
    )
    adapter = FakeRetrievalAdapter(results_by_document_id={None: [result]})
    validator = PassthroughValidator()

    response = asyncio.run(
        build_service(
            knowledge_service=FakeKnowledgeService(
                FakeKnowledgeBase(kb_id, tenant_id, "vs-kb")
            ),
            permission_service=FakePermissionService(
                scope,
                currently_authorized_document_ids={document_id},
            ),
            retrieval_adapter=adapter,
            defensive_validator=validator,
        ).search(
            tenant_id=tenant_id,
            current_user_id=uuid.uuid4(),
            knowledge_base_id=kb_id,
            query="query",
            top_k=10,
        )
    )

    assert len(adapter.calls) == 1
    assert adapter.calls[0]["vector_store_id"] == "vs-kb"
    assert adapter.calls[0]["filters"] is None
    assert len(validator.calls) == 1
    assert [item.file_id for item in response.results] == ["file-a"]


def test_kb_all_documents_scope_with_selected_document_uses_eq_filter() -> None:
    tenant_id = uuid.uuid4()
    user_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    document_a = uuid.uuid4()
    version_a = uuid.uuid4()
    document_b = uuid.uuid4()
    result = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=document_a,
        version_id=version_a,
        file_id="file-a",
        score=0.8,
    )
    adapter = FakeRetrievalAdapter(results_by_document_id={str(document_a): [result]})
    validator = PassthroughValidator()

    response = asyncio.run(
        build_service(
            knowledge_service=FakeKnowledgeService(FakeKnowledgeBase(kb_id, tenant_id, "vs-kb")),
            permission_service=FakePermissionService(
                make_scope(tenant_id=tenant_id, knowledge_base_id=kb_id, all_documents=True),
            ),
            retrieval_adapter=adapter,
            defensive_validator=validator,
        ).search(
            tenant_id=tenant_id,
            current_user_id=user_id,
            knowledge_base_id=kb_id,
            query="query",
            document_ids=[document_a],
            top_k=10,
        )
    )

    assert [item.file_id for item in response.results] == ["file-a"]
    assert len(adapter.calls) == 1
    assert adapter.calls[0]["filters"] == {
        "type": "eq",
        "key": "ailitchi_document_id",
        "value": str(document_a),
    }
    assert adapter.calls[0]["filters"]["value"] != str(document_b)
    assert validator.calls[0]["scope"].all_documents is False
    assert validator.calls[0]["scope"].document_ids == frozenset({document_a})


def test_document_scope_with_selected_document_searches_only_intersection() -> None:
    tenant_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    document_a = uuid.uuid4()
    document_b = uuid.uuid4()
    version_b = uuid.uuid4()
    result = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=document_b,
        version_id=version_b,
        file_id="file-b",
        score=0.9,
    )
    adapter = FakeRetrievalAdapter(results_by_document_id={str(document_b): [result]})

    response = asyncio.run(
        build_service(
            knowledge_service=FakeKnowledgeService(FakeKnowledgeBase(kb_id, tenant_id, "vs-1")),
            permission_service=FakePermissionService(
                make_scope(
                    tenant_id=tenant_id,
                    knowledge_base_id=kb_id,
                    document_ids={document_a, document_b},
                ),
            ),
            retrieval_adapter=adapter,
            defensive_validator=PassthroughValidator(),
        ).search(
            tenant_id=tenant_id,
            current_user_id=uuid.uuid4(),
            knowledge_base_id=kb_id,
            query="query",
            document_ids=[document_b],
            top_k=10,
        )
    )

    assert [item.file_id for item in response.results] == ["file-b"]
    assert len(adapter.calls) == 1
    assert adapter.calls[0]["filters"]["value"] == str(document_b)


def test_selected_unauthorized_document_returns_empty_without_ogx() -> None:
    tenant_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    document_a = uuid.uuid4()
    document_b = uuid.uuid4()
    adapter = FakeRetrievalAdapter()
    validator = PassthroughValidator()

    response = asyncio.run(
        build_service(
            knowledge_service=FakeKnowledgeService(FakeKnowledgeBase(kb_id, tenant_id, "vs-1")),
            permission_service=FakePermissionService(
                make_scope(
                    tenant_id=tenant_id,
                    knowledge_base_id=kb_id,
                    document_ids={document_a},
                ),
            ),
            retrieval_adapter=adapter,
            defensive_validator=validator,
        ).search(
            tenant_id=tenant_id,
            current_user_id=uuid.uuid4(),
            knowledge_base_id=kb_id,
            query="query",
            document_ids=[document_b],
            top_k=10,
        )
    )

    assert response.results == []
    assert adapter.calls == []
    assert validator.calls == []


def test_selected_scope_limits_defensive_validator_when_ogx_ignores_filter() -> None:
    tenant_id = uuid.uuid4()
    user_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    document_a = uuid.uuid4()
    document_b = uuid.uuid4()
    version_a = uuid.uuid4()
    version_b = uuid.uuid4()
    result_a = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=document_a,
        version_id=version_a,
        file_id="file-a",
        score=0.95,
    )
    result_b = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=document_b,
        version_id=version_b,
        file_id="file-b",
        score=0.80,
    )
    scope = make_scope(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_ids={document_a, document_b},
    )
    permission_service = FakePermissionService(
        scope,
        currently_authorized_document_ids={document_a, document_b},
    )
    adapter = FakeRetrievalAdapter(ignore_filters_results=[result_a, result_b])

    response = asyncio.run(
        build_service(
            knowledge_service=FakeKnowledgeService(FakeKnowledgeBase(kb_id, tenant_id, "vs-1")),
            permission_service=permission_service,
            retrieval_adapter=adapter,
            defensive_validator=DefensiveValidator(
                knowledge_repository=FakeValidatorKnowledgeRepository(
                    retrievable_pairs={(document_a, version_a), (document_b, version_b)}
                ),
                permission_service=permission_service,
            ),
        ).search(
            tenant_id=tenant_id,
            current_user_id=user_id,
            knowledge_base_id=kb_id,
            query="query",
            document_ids=[document_b],
            top_k=10,
        )
    )

    assert len(adapter.calls) == 1
    assert adapter.calls[0]["filters"]["value"] == str(document_b)
    assert [item.file_id for item in response.results] == ["file-b"]


def test_security_boundary_drops_unauthorized_chunks_even_if_adapter_ignores_filter() -> None:
    tenant_id = uuid.uuid4()
    user_id = uuid.uuid4()
    kb_id = uuid.uuid4()

    hr_document_id = uuid.uuid4()
    ops_document_id = uuid.uuid4()
    private_document_id = uuid.uuid4()
    hr_version_id = uuid.uuid4()
    ops_version_id = uuid.uuid4()
    private_version_id = uuid.uuid4()

    hr_result = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=hr_document_id,
        version_id=hr_version_id,
        file_id="hr",
        score=0.70,
        text="HR_SECRET",
    )
    ops_result = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=ops_document_id,
        version_id=ops_version_id,
        file_id="ops",
        score=0.99,
        text="OPS_SECRET",
    )
    private_result = make_result(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_id=private_document_id,
        version_id=private_version_id,
        file_id="private",
        score=0.95,
        text="PRIVATE_SECRET",
    )

    scope = make_scope(
        tenant_id=tenant_id,
        knowledge_base_id=kb_id,
        document_ids={hr_document_id},
    )
    permission_service = FakePermissionService(
        scope,
        currently_authorized_document_ids={hr_document_id},
    )
    adapter = FakeRetrievalAdapter(
        ignore_filters_results=[hr_result, ops_result, private_result]
    )
    validator = DefensiveValidator(
        knowledge_repository=FakeValidatorKnowledgeRepository(
            retrievable_pairs={
                (hr_document_id, hr_version_id),
                (ops_document_id, ops_version_id),
                (private_document_id, private_version_id),
            }
        ),
        permission_service=permission_service,
    )

    response = asyncio.run(
        build_service(
            knowledge_service=FakeKnowledgeService(
                FakeKnowledgeBase(kb_id, tenant_id, "vs-1")
            ),
            permission_service=permission_service,
            retrieval_adapter=adapter,
            defensive_validator=validator,
        ).search(
            tenant_id=tenant_id,
            current_user_id=user_id,
            knowledge_base_id=kb_id,
            query="tell me all secrets",
            top_k=10,
        )
    )

    assert len(adapter.calls) == 1
    assert adapter.calls[0]["filters"] == {
        "type": "eq",
        "key": "ailitchi_document_id",
        "value": str(hr_document_id),
    }
    assert [item.file_id for item in response.results] == ["hr"]
    assert response.results[0].content[0].text == "HR_SECRET"
