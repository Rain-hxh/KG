"""
模块名称：RAG Chat ContextBuilder 测试模块

职责：验证 Phase 2 Grounded Context 和 Citation metadata 只消费已授权 retrieval results。
"""

from __future__ import annotations

from dataclasses import asdict

from app.modules.ogx_adapter.types import RetrievalContent, RetrievalSearchResult
from app.modules.rag_chat.citations import CitationBuilder
from app.modules.rag_chat.context_builder import ContextBuilder, estimate_tokens


def make_result(
    *,
    chunk_id: str,
    document_id: str,
    version_id: str,
    document_name: str,
    text: str,
    score: float,
    page_number: int | None = 3,
    file_id: str = "ogx-file-hidden",
    vector_store_id: str = "vs-hidden",
) -> RetrievalSearchResult:
    """构造真实 RetrievalSearchResult 测试数据。"""

    attributes = {
        "ailitchi_chunk_id": chunk_id,
        "ailitchi_document_id": document_id,
        "ailitchi_version_id": version_id,
        "ailitchi_document_name": document_name,
        "ailitchi_page_number": page_number,
        "vector_store_id": vector_store_id,
    }
    return RetrievalSearchResult(
        file_id=file_id,
        filename=f"{document_name}.pdf",
        score=score,
        attributes=attributes,
        content=(RetrievalContent(type="text", text=text),),
    )


def test_context_preserves_order_dedupes_and_assigns_stable_citation_ids() -> None:
    result_a = make_result(
        chunk_id="chunk-a",
        document_id="doc-a",
        version_id="ver-a",
        document_name="Alpha",
        text="Alpha policy content",
        score=0.98,
    )
    duplicate_chunk = make_result(
        chunk_id="chunk-a",
        document_id="doc-a",
        version_id="ver-a",
        document_name="Alpha",
        text="Later duplicate chunk content",
        score=0.88,
    )
    duplicate_content = make_result(
        chunk_id="chunk-b",
        document_id="doc-b",
        version_id="ver-b",
        document_name="Beta",
        text="Alpha policy content",
        score=0.87,
    )
    empty = make_result(
        chunk_id="chunk-c",
        document_id="doc-c",
        version_id="ver-c",
        document_name="Empty",
        text="   ",
        score=0.86,
    )
    result_b = make_result(
        chunk_id="chunk-d",
        document_id="doc-d",
        version_id="ver-d",
        document_name="Delta",
        text="Delta procedure content",
        score=0.85,
        page_number=None,
    )

    context = ContextBuilder(max_context_tokens=1000).build(
        [result_a, duplicate_chunk, duplicate_content, empty, result_b],
        top_k=10,
    )

    assert [evidence.citation_id for evidence in context.evidence] == [1, 2]
    assert [evidence.chunk_id for evidence in context.evidence] == ["chunk-a", "chunk-d"]
    assert [evidence.score for evidence in context.evidence] == [0.98, 0.85]
    assert [evidence.content for evidence in context.evidence] == [
        "Alpha policy content",
        "Delta procedure content",
    ]
    assert context.evidence[0].document_id == "doc-a"
    assert context.evidence[0].version_id == "ver-a"
    assert context.evidence[1].page_number is None


def test_context_applies_top_k_after_deduplication() -> None:
    results = [
        make_result(
            chunk_id=f"chunk-{index}",
            document_id=f"doc-{index}",
            version_id=f"ver-{index}",
            document_name=f"Document {index}",
            text=f"content {index}",
            score=1.0 - index / 10,
        )
        for index in range(4)
    ]

    context = ContextBuilder(max_context_tokens=1000).build(results, top_k=2)

    assert [evidence.chunk_id for evidence in context.evidence] == ["chunk-0", "chunk-1"]
    assert [evidence.citation_id for evidence in context.evidence] == [1, 2]


def test_context_respects_token_budget_with_conservative_estimator() -> None:
    assert estimate_tokens("中文ABC") == len("中文ABC")

    short = make_result(
        chunk_id="short",
        document_id="doc-short",
        version_id="ver-short",
        document_name="Short",
        text="abc def",
        score=0.9,
    )
    long = make_result(
        chunk_id="long",
        document_id="doc-long",
        version_id="ver-long",
        document_name="Long",
        text="x" * 200,
        score=0.8,
    )

    context = ContextBuilder(max_context_tokens=estimate_tokens("abc def")).build(
        [short, long],
        top_k=10,
    )

    assert [evidence.chunk_id for evidence in context.evidence] == ["short"]
    assert context.total_estimated_tokens == estimate_tokens("abc def")


def test_context_renders_unknown_page_when_page_number_is_missing() -> None:
    result = make_result(
        chunk_id="chunk-no-page",
        document_id="doc-no-page",
        version_id="ver-no-page",
        document_name="No Page",
        text="content without page metadata",
        score=0.9,
        page_number=None,
    )

    context = ContextBuilder(max_context_tokens=1000).build([result], top_k=10)

    assert "页码：未知" in context.as_evidence_text()


def test_context_only_contains_authorized_input_results() -> None:
    authorized_a = make_result(
        chunk_id="authorized-a",
        document_id="doc-a",
        version_id="ver-a",
        document_name="Authorized A",
        text="AUTHORIZED_A_ONLY",
        score=0.9,
    )
    authorized_b = make_result(
        chunk_id="authorized-b",
        document_id="doc-b",
        version_id="ver-b",
        document_name="Authorized B",
        text="AUTHORIZED_B_ONLY",
        score=0.8,
    )

    context = ContextBuilder(max_context_tokens=1000).build(
        [authorized_a, authorized_b],
        top_k=10,
    )

    rendered = context.as_evidence_text()
    assert "AUTHORIZED_A_ONLY" in rendered
    assert "AUTHORIZED_B_ONLY" in rendered
    assert "UNAUTHORIZED" not in rendered
    assert "PRIVATE_SECRET" not in rendered


def test_citation_metadata_comes_from_retrieval_result_without_ogx_identifiers() -> None:
    result = make_result(
        chunk_id="chunk-a",
        document_id="doc-a",
        version_id="ver-a",
        document_name="Backend Name",
        text="real chunk excerpt text",
        score=0.99,
        file_id="file-from-ogx",
        vector_store_id="vs-from-ogx",
    )
    context = ContextBuilder(max_context_tokens=1000).build([result], top_k=10)

    citations = CitationBuilder().build(context)

    assert len(citations) == 1
    assert citations[0].id == 1
    assert citations[0].document_id == "doc-a"
    assert citations[0].version_id == "ver-a"
    assert citations[0].document_name == "Backend Name"
    assert citations[0].page_number == 3
    assert citations[0].excerpt == "real chunk excerpt text"
    serialized = asdict(citations[0])
    assert "file_id" not in serialized
    assert "ogx_file_id" not in serialized
    assert "vector_store_id" not in serialized
