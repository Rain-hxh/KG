"""
模块名称：Retrieval FilterCompiler 测试模块

职责：验证 AuthorizedScope 到安全 OGX Search Plan 的确定性转换。
"""

from __future__ import annotations

import uuid

from app.modules.permission.service import AuthorizedScope
from app.modules.retrieval.filter_compiler import FilterCompiler


def build_scope(
    *,
    all_documents: bool = False,
    document_ids: set[uuid.UUID] | None = None,
) -> AuthorizedScope:
    return AuthorizedScope(
        tenant_id=uuid.uuid4(),
        knowledge_base_id=uuid.uuid4(),
        action="retrieve",
        all_documents=all_documents,
        document_ids=frozenset(document_ids or set()),
    )


def test_empty_scope_compiles_to_empty_plan() -> None:
    plan = FilterCompiler().compile(build_scope())

    assert plan.kind == "EMPTY"
    assert plan.is_empty is True
    assert plan.searches == ()


def test_all_documents_scope_compiles_to_single_unfiltered_kb_search() -> None:
    plan = FilterCompiler().compile(build_scope(all_documents=True))

    assert plan.kind == "ALL_DOCUMENTS"
    assert plan.is_empty is False
    assert len(plan.searches) == 1
    assert plan.searches[0].filters is None


def test_single_document_scope_compiles_to_verified_eq_filter() -> None:
    document_id = uuid.uuid4()

    plan = FilterCompiler().compile(build_scope(document_ids={document_id}))

    assert plan.kind == "SINGLE"
    assert len(plan.searches) == 1
    assert plan.searches[0].filters == {
        "type": "eq",
        "key": "ailitchi_document_id",
        "value": str(document_id),
    }


def test_multiple_document_scope_compiles_to_fanout_eq_only() -> None:
    document_ids = {uuid.uuid4(), uuid.uuid4(), uuid.uuid4()}

    plan = FilterCompiler().compile(build_scope(document_ids=document_ids))

    assert plan.kind == "FANOUT"
    assert len(plan.searches) == len(document_ids)
    assert all(search.filters is not None for search in plan.searches)

    compiled_document_ids = {
        uuid.UUID(search.filters["value"])
        for search in plan.searches
        if search.filters is not None
    }
    assert compiled_document_ids == document_ids

    for search in plan.searches:
        assert search.filters == {
            "type": "eq",
            "key": "ailitchi_document_id",
            "value": search.filters["value"],
        }


def test_document_filters_are_deterministically_ordered() -> None:
    document_ids = {
        uuid.UUID("00000000-0000-0000-0000-000000000003"),
        uuid.UUID("00000000-0000-0000-0000-000000000001"),
        uuid.UUID("00000000-0000-0000-0000-000000000002"),
    }

    plan = FilterCompiler().compile(build_scope(document_ids=document_ids))

    assert [
        search.filters["value"]
        for search in plan.searches
        if search.filters is not None
    ] == [str(document_id) for document_id in sorted(document_ids, key=str)]
