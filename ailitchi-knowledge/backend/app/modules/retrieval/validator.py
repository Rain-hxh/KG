"""
模块名称：Retrieval 防御性校验模块

职责：对 OGX Search 候选结果执行 Ailitchi 数据库二次权限和状态校验。

主要能力：
- 解析 OGX attributes 中由 Ailitchi 后端写入的 tenant/kb/document/version UUID。
- 对缺失、非法或跨租户/跨知识库 candidate fail closed。
- 批量校验 Document 与 DocumentVersion 当前业务状态。
- 批量复核当前 ACL，覆盖 Search 过程中权限被撤销的场景。

依赖：KnowledgeRepository、PermissionService、RetrievalSearchResult、AuthorizedScope。

不负责内容：
- 不负责编译 OGX filter。
- 不负责调用 OGX Search。
- 不负责 Section ACL、Chunk ACL、RAG、LLM 或前端。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from app.modules.knowledge.repository import KnowledgeRepository
from app.modules.ogx_adapter.types import RetrievalSearchResult
from app.modules.permission.service import AuthorizedScope, PermissionService
from app.modules.retrieval.filter_compiler import (
    AILITCHI_DOCUMENT_ID_ATTRIBUTE,
    AILITCHI_KB_ID_ATTRIBUTE,
    AILITCHI_TENANT_ID_ATTRIBUTE,
    AILITCHI_VERSION_ID_ATTRIBUTE,
)


@dataclass(frozen=True)
class CandidateIdentity:
    """从 OGX Candidate attributes 中解析出的 Ailitchi 业务身份。

    四个 UUID 均来源于 Phase 3A 由 Ailitchi Backend 写入的 OGX attributes，不来自客户端。
    """

    tenant_id: uuid.UUID
    knowledge_base_id: uuid.UUID
    document_id: uuid.UUID
    document_version_id: uuid.UUID


@dataclass(frozen=True)
class ParsedCandidate:
    """已通过基础 attributes 校验的 Candidate。"""

    result: RetrievalSearchResult
    identity: CandidateIdentity


class DefensiveValidator:
    """OGX Candidate 到授权结果的防御性校验边界。

    本类是权限过滤的第二道防线；主权限实现仍是搜索前的 AuthorizedScope 和 OGX pre-filter。
    """

    def __init__(
        self,
        *,
        knowledge_repository: KnowledgeRepository,
        permission_service: PermissionService,
    ) -> None:
        self.knowledge_repository = knowledge_repository
        self.permission_service = permission_service

    async def filter_authorized_results(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        scope: AuthorizedScope,
        candidates: list[RetrievalSearchResult],
    ) -> list[RetrievalSearchResult]:
        """过滤 OGX Candidates，只返回当前仍授权且业务状态有效的结果。

        状态流转：解析 Ailitchi attributes -> scope 初筛 -> 批量 Document/Version 状态校验
        -> 批量 ACL 二次复核 -> 保持原候选顺序返回授权结果。
        """

        parsed_candidates = [
            parsed_candidate
            for candidate in candidates
            if (
                parsed_candidate := self._parse_candidate(
                    candidate=candidate,
                    tenant_id=tenant_id,
                    knowledge_base_id=knowledge_base_id,
                    scope=scope,
                )
            )
            is not None
        ]
        if not parsed_candidates:
            return []

        document_version_pairs = {
            (candidate.identity.document_id, candidate.identity.document_version_id)
            for candidate in parsed_candidates
        }
        retrievable_pairs = await self.knowledge_repository.list_retrievable_document_version_pairs(
            tenant_id=tenant_id,
            knowledge_base_id=knowledge_base_id,
            document_version_pairs=document_version_pairs,
        )
        if not retrievable_pairs:
            return []

        document_ids = {document_id for document_id, _version_id in retrievable_pairs}
        authorized_document_ids = (
            await self.permission_service.filter_authorized_retrieval_document_ids(
                tenant_id=tenant_id,
                current_user_id=current_user_id,
                knowledge_base_id=knowledge_base_id,
                document_ids=document_ids,
            )
        )
        if not authorized_document_ids:
            return []

        return [
            candidate.result
            for candidate in parsed_candidates
            if (
                candidate.identity.document_id,
                candidate.identity.document_version_id,
            )
            in retrievable_pairs
            and candidate.identity.document_id in authorized_document_ids
        ]

    def _parse_candidate(
        self,
        *,
        candidate: RetrievalSearchResult,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        scope: AuthorizedScope,
    ) -> ParsedCandidate | None:
        """解析并基础校验单个 Candidate 的 Ailitchi attributes。

        任一 attribute 缺失或非法都返回 None；历史缺 attributes 数据必须 fail closed。
        """

        identity = self._parse_identity(candidate.attributes)
        if identity is None:
            return None
        if identity.tenant_id != tenant_id or identity.knowledge_base_id != knowledge_base_id:
            return None
        if not scope.all_documents and identity.document_id not in scope.document_ids:
            return None
        return ParsedCandidate(result=candidate, identity=identity)

    def _parse_identity(
        self,
        attributes: dict[str, str | int | float | bool | None],
    ) -> CandidateIdentity | None:
        """从 attributes 中解析 Ailitchi UUID identity。

        OGX attributes 是外部系统返回值；即使这些值最初由 Ailitchi 写入，返回路径仍按不可信
        输入处理。非字符串、缺失或 UUID 格式非法均拒绝。
        """

        raw_tenant_id = attributes.get(AILITCHI_TENANT_ID_ATTRIBUTE)
        raw_knowledge_base_id = attributes.get(AILITCHI_KB_ID_ATTRIBUTE)
        raw_document_id = attributes.get(AILITCHI_DOCUMENT_ID_ATTRIBUTE)
        raw_version_id = attributes.get(AILITCHI_VERSION_ID_ATTRIBUTE)
        if not all(
            isinstance(value, str)
            for value in (
                raw_tenant_id,
                raw_knowledge_base_id,
                raw_document_id,
                raw_version_id,
            )
        ):
            return None

        try:
            return CandidateIdentity(
                tenant_id=uuid.UUID(raw_tenant_id),
                knowledge_base_id=uuid.UUID(raw_knowledge_base_id),
                document_id=uuid.UUID(raw_document_id),
                document_version_id=uuid.UUID(raw_version_id),
            )
        except ValueError:
            return None
