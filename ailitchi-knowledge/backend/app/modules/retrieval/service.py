"""
模块名称：Retrieval 服务模块

职责：封装权限感知 Retrieval Search 业务流程。

主要能力：
- 使用当前 tenant 查询 KnowledgeBase。
- 读取 KnowledgeBase 的 OGX VectorStore 外部系统 ID。
- 使用 PermissionService 解析当前用户 AuthorizedScope。
- 使用 FilterCompiler 生成安全 OGX pre-filter 计划。
- 调用 RetrievalAdapter 执行单文档或 FANOUT_EQ OGX VectorStore Search。
- 使用 DefensiveValidator 执行数据库二次状态和 ACL 校验。
- 将检索结果转换为 API schema。

依赖：KnowledgeService、PermissionService、FilterCompiler、RetrievalAdapter、DefensiveValidator。

不负责内容：
- 不负责 ACL 数据建模、ABAC、Section ACL、RAG、LLM、数据库写入或前端。
- 不直接构造 OGX HTTP 请求。
"""

from __future__ import annotations

import uuid
from time import perf_counter

from app.core.config import settings
from app.modules.knowledge.service import KnowledgeService
from app.modules.ogx_adapter.retrieval_adapter import RetrievalAdapter
from app.modules.ogx_adapter.types import RetrievalSearchResult
from app.modules.permission.service import AuthorizedScope, PermissionService
from app.modules.retrieval.filter_compiler import CompiledFilterPlan, FilterCompiler
from app.modules.retrieval.schemas import (
    RetrievalContentRead,
    RetrievalSearchResponse,
    RetrievalSearchResultRead,
)
from app.modules.retrieval.validator import DefensiveValidator


def _trace(request_id: str, message: str) -> None:
    print(f"[RAG TRACE][{request_id}] {message}", flush=True)


def _filter_plan_kind(filter_plan: CompiledFilterPlan, scope: AuthorizedScope) -> str:
    if filter_plan.is_empty:
        return "EMPTY"
    if scope.all_documents:
        return "ALL_DOCUMENTS"
    if len(filter_plan.searches) == 1:
        return "SINGLE"
    return "FANOUT"


class KnowledgeBaseNotSearchableError(ValueError):
    """知识库尚未具备可检索 VectorStore 时抛出。

    该异常表示业务状态冲突，而不是资源不存在或 OGX 调用失败。
    """


class RetrievalService:
    """权限感知 Retrieval Search 业务边界。

    输入来自已认证 API 用户；输出为 RetrievalSearchResponse。
    本类只读数据库并调用 RetrievalAdapter，不产生数据库写操作或直接访问 OGX 协议。
    """

    def __init__(
        self,
        *,
        knowledge_service: KnowledgeService,
        permission_service: PermissionService,
        filter_compiler: FilterCompiler,
        retrieval_adapter: RetrievalAdapter,
        defensive_validator: DefensiveValidator,
    ) -> None:
        self.knowledge_service = knowledge_service
        self.permission_service = permission_service
        self.filter_compiler = filter_compiler
        self.retrieval_adapter = retrieval_adapter
        self.defensive_validator = defensive_validator

    async def search(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        query: str,
        document_ids: list[uuid.UUID] | None = None,
        top_k: int = 10,
        request_id: str | None = None,
    ) -> RetrievalSearchResponse:
        """执行租户内知识库检索。

        tenant_id/current_user_id 来自 JWT 当前用户上下文；knowledge_base_id 来自请求体。
        状态流转：租户内 KB 存在 -> AuthorizedScope -> FilterCompiler -> OGX pre-filtered
        Search -> merge/dedupe/rank -> DefensiveValidator -> 标准 API 响应。
        """

        trace_request_id = request_id or str(uuid.uuid4())
        retrieval_total_start = perf_counter()
        kb_start = perf_counter()
        knowledge_base = await self.knowledge_service.get_knowledge_base(
            tenant_id=tenant_id,
            knowledge_base_id=knowledge_base_id,
        )
        kb_elapsed_ms = (perf_counter() - kb_start) * 1000
        _trace(trace_request_id, f"stage=kb_lookup elapsed_ms={kb_elapsed_ms:.2f}")
        acl_start = perf_counter()
        scope = await self.permission_service.resolve_retrieval_scope(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base_id=knowledge_base.id,
            request_id=trace_request_id,
        )
        acl_elapsed_ms = (perf_counter() - acl_start) * 1000
        authorized_document_count = -1 if scope.all_documents else len(scope.document_ids)
        _trace(
            trace_request_id,
            "stage=acl_scope "
            f"elapsed_ms={acl_elapsed_ms:.2f} "
            f"scope_all_documents={scope.all_documents} "
            f"authorized_document_count={authorized_document_count}",
        )
        if scope.is_empty:
            total_ms = (perf_counter() - retrieval_total_start) * 1000
            _trace(
                trace_request_id,
                "retrieval_done "
                f"total_ms={total_ms:.2f} filter_plan_kind=EMPTY "
                "ogx_search_count=0 final_count=0 reason=empty_acl_scope",
            )
            return RetrievalSearchResponse(
                knowledge_base_id=str(knowledge_base.id),
                query=query,
                results=[],
            )
        restrict_start = perf_counter()
        scope = self._restrict_scope_to_selected_documents(
            scope=scope,
            document_ids=document_ids,
        )
        restrict_elapsed_ms = (perf_counter() - restrict_start) * 1000
        selected_document_count = len(document_ids) if document_ids is not None else 0
        remaining_document_count = -1 if scope.all_documents else len(scope.document_ids)
        _trace(
            trace_request_id,
            "stage=scope_restrict "
            f"elapsed_ms={restrict_elapsed_ms:.2f} "
            f"selected_document_count={selected_document_count} "
            f"remaining_document_count={remaining_document_count}",
        )
        if scope.is_empty:
            total_ms = (perf_counter() - retrieval_total_start) * 1000
            _trace(
                trace_request_id,
                "retrieval_done "
                f"total_ms={total_ms:.2f} filter_plan_kind=EMPTY "
                "ogx_search_count=0 final_count=0 reason=empty_selected_scope",
            )
            return RetrievalSearchResponse(
                knowledge_base_id=str(knowledge_base.id),
                query=query,
                results=[],
            )

        # ogx_vector_store_id 来源于 KnowledgeBase 创建/同步时保存的 OGX 外部系统 ID。
        vector_store_id = knowledge_base.ogx_vector_store_id
        if not vector_store_id:
            raise KnowledgeBaseNotSearchableError("Knowledge base is not searchable yet")

        filter_start = perf_counter()
        filter_plan = self.filter_compiler.compile(scope)
        filter_elapsed_ms = (perf_counter() - filter_start) * 1000
        filter_plan_kind = _filter_plan_kind(filter_plan, scope)
        search_count = len(filter_plan.searches)
        _trace(
            trace_request_id,
            "stage=filter_compile "
            f"elapsed_ms={filter_elapsed_ms:.2f} "
            f"filter_plan_kind={filter_plan_kind} search_count={search_count}",
        )
        if filter_plan.is_empty:
            total_ms = (perf_counter() - retrieval_total_start) * 1000
            _trace(
                trace_request_id,
                "retrieval_done "
                f"total_ms={total_ms:.2f} filter_plan_kind={filter_plan_kind} "
                "ogx_search_count=0 final_count=0 reason=empty_filter_plan",
            )
            return RetrievalSearchResponse(
                knowledge_base_id=str(knowledge_base.id),
                query=query,
                results=[],
            )

        candidates = await self._execute_filter_plan(
            filter_plan=filter_plan,
            vector_store_id=vector_store_id,
            query=query,
            top_k=top_k,
            request_id=trace_request_id,
        )
        deduplicate_start = perf_counter()
        deduplicated_candidates = self._deduplicate_results(candidates)
        deduplicate_elapsed_ms = (perf_counter() - deduplicate_start) * 1000
        _trace(
            trace_request_id,
            "stage=deduplicate "
            f"elapsed_ms={deduplicate_elapsed_ms:.2f} "
            f"before_count={len(candidates)} after_count={len(deduplicated_candidates)}",
        )
        rank_start = perf_counter()
        ranked_candidates = self._rank_results(deduplicated_candidates)
        rank_elapsed_ms = (perf_counter() - rank_start) * 1000
        _trace(
            trace_request_id,
            "stage=rank_candidates "
            f"elapsed_ms={rank_elapsed_ms:.2f} candidate_count={len(ranked_candidates)}",
        )
        validation_start = perf_counter()
        authorized_results = await self.defensive_validator.filter_authorized_results(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base_id=knowledge_base.id,
            scope=scope,
            candidates=ranked_candidates,
        )
        validation_elapsed_ms = (perf_counter() - validation_start) * 1000
        _trace(
            trace_request_id,
            "stage=defensive_validation "
            f"elapsed_ms={validation_elapsed_ms:.2f} "
            f"before_count={len(ranked_candidates)} after_count={len(authorized_results)}",
        )
        final_rank_start = perf_counter()
        final_results = self._rank_results(authorized_results)[:top_k]
        final_rank_elapsed_ms = (perf_counter() - final_rank_start) * 1000
        _trace(
            trace_request_id,
            "stage=final_rank "
            f"elapsed_ms={final_rank_elapsed_ms:.2f} "
            f"authorized_count={len(authorized_results)} "
            f"final_count={len(final_results)} top_k={top_k}",
        )
        total_ms = (perf_counter() - retrieval_total_start) * 1000
        _trace(
            trace_request_id,
            "retrieval_done "
            f"total_ms={total_ms:.2f} filter_plan_kind={filter_plan_kind} "
            f"ogx_search_count={search_count} final_count={len(final_results)}",
        )
        return RetrievalSearchResponse(
            knowledge_base_id=str(knowledge_base.id),
            query=query,
            results=[self._to_result_read(result) for result in final_results],
        )

    def _restrict_scope_to_selected_documents(
        self,
        *,
        scope: AuthorizedScope,
        document_ids: list[uuid.UUID] | None,
    ) -> AuthorizedScope:
        """将本次请求选择的 Document IDs 与当前 ACL scope 取交集。"""

        if document_ids is None:
            return scope

        selected_document_ids = frozenset(document_ids)
        if scope.all_documents:
            return AuthorizedScope(
                tenant_id=scope.tenant_id,
                knowledge_base_id=scope.knowledge_base_id,
                action=scope.action,
                all_documents=False,
                document_ids=selected_document_ids,
            )

        return AuthorizedScope(
            tenant_id=scope.tenant_id,
            knowledge_base_id=scope.knowledge_base_id,
            action=scope.action,
            all_documents=False,
            document_ids=frozenset(scope.document_ids & selected_document_ids),
        )

    async def _execute_filter_plan(
        self,
        *,
        filter_plan: CompiledFilterPlan,
        vector_store_id: str,
        query: str,
        top_k: int,
        request_id: str | None = None,
    ) -> list[RetrievalSearchResult]:
        """按 FilterCompiler 计划执行 OGX Search。

        vector_store_id 是 KnowledgeBase 保存的 OGX 外部系统 ID。FANOUT_EQ 会按授权
        Document 分别搜索；绝不在多 Document 场景退回 filters=None。
        """

        trace_request_id = request_id or str(uuid.uuid4())
        candidates: list[RetrievalSearchResult] = []
        search_total_start = perf_counter()
        total_searches = len(filter_plan.searches)
        ranking_options = (
            {
                "ranker": "neural",
                "model": settings.rag_reranker_model,
            }
            if settings.rag_reranker_enabled
            else None
        )
        for index, search in enumerate(filter_plan.searches, start=1):
            search_start = perf_counter()
            results = await self.retrieval_adapter.search(
                vector_store_id=vector_store_id,
                query=query,
                max_num_results=top_k,
                filters=search.filters,
                ranking_options=ranking_options,
                rewrite_query=False,
                search_mode="vector",
            )
            search_elapsed_ms = (perf_counter() - search_start) * 1000
            _trace(
                trace_request_id,
                "stage=ogx_search "
                f"index={index}/{total_searches} "
                f"elapsed_ms={search_elapsed_ms:.2f} result_count={len(results)} "
                f"reranker_enabled={settings.rag_reranker_enabled}",
            )
            candidates.extend(results)
        search_total_elapsed_ms = (perf_counter() - search_total_start) * 1000
        _trace(
            trace_request_id,
            "stage=ogx_search_total "
            f"search_count={total_searches} elapsed_ms={search_total_elapsed_ms:.2f} "
            f"candidate_count={len(candidates)}",
        )
        return candidates

    def _deduplicate_results(
        self,
        results: list[RetrievalSearchResult],
    ) -> list[RetrievalSearchResult]:
        """按稳定内容身份去重并保留更高分候选。

        去重键不使用 filename，而使用 OGX file_id、Ailitchi document/version attributes 和
        content 文本身份，避免不同文件重名导致错误合并。
        """

        best_by_key: dict[tuple[object, ...], RetrievalSearchResult] = {}
        for result in results:
            key = self._dedupe_key(result)
            existing = best_by_key.get(key)
            if existing is None or result.score > existing.score:
                best_by_key[key] = result
        return list(best_by_key.values())

    def _dedupe_key(self, result: RetrievalSearchResult) -> tuple[object, ...]:
        """构造单条 RetrievalSearchResult 的去重键。"""

        content_identity = tuple((content.type, content.text) for content in result.content)
        return (
            result.file_id,
            result.attributes.get("ailitchi_document_id"),
            result.attributes.get("ailitchi_version_id"),
            content_identity,
        )

    def _rank_results(
        self,
        results: list[RetrievalSearchResult],
    ) -> list[RetrievalSearchResult]:
        """按 score 降序排列候选结果。"""

        return sorted(results, key=lambda result: result.score, reverse=True)

    def _to_result_read(self, result: RetrievalSearchResult) -> RetrievalSearchResultRead:
        """将 Adapter 标准结果转换为 API 响应结构。"""

        return RetrievalSearchResultRead(
            file_id=result.file_id,
            filename=result.filename,
            score=result.score,
            attributes=result.attributes,
            content=[
                RetrievalContentRead(type=content.type, text=content.text)
                for content in result.content
            ],
        )
