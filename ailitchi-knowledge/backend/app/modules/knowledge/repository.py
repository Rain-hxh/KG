"""
模块名称：知识库核心仓储模块

职责：封装知识库、文档、版本和索引记录的数据库访问。

主要能力：
- 按租户查询和创建 KnowledgeBase、Document、DocumentVersion。
- 支持软删除过滤、状态过滤和版本号递增查询。
- 创建文档索引记录并 flush 当前会话。

依赖：AsyncSession、Knowledge Core ORM 模型。

不负责内容：
- 不负责业务权限判断。
- 不负责调用 OGX API、文件上传、Embedding、RAG 或 Agent。
- 不负责数据库迁移执行。
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.knowledge.models import (
    Document,
    DocumentIndexRecord,
    DocumentVersion,
    KnowledgeBase,
)


class KnowledgeRepository:
    """Knowledge Core 数据持久化边界。

    输入为 tenant_id、资源 ID 和筛选条件；输出为 ORM 对象或对象列表。
    所有查询都以 tenant_id 为首要边界，不处理 RBAC 或 ACL。
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_knowledge_base(
        self,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        include_deleted: bool = False,
    ) -> KnowledgeBase | None:
        """按租户和知识库 ID 查询知识库。

        include_deleted 为 False 时排除软删除记录；返回匹配对象或 None。
        """

        filters = [
            KnowledgeBase.tenant_id == tenant_id,
            KnowledgeBase.id == knowledge_base_id,
        ]
        if not include_deleted:
            filters.append(KnowledgeBase.deleted_at.is_(None))

        result = await self.session.execute(select(KnowledgeBase).where(*filters))
        return result.scalar_one_or_none()

    async def list_knowledge_bases(
        self,
        tenant_id: uuid.UUID,
        visibility: str | None = None,
        status: str | None = None,
    ) -> list[KnowledgeBase]:
        """列出租户内知识库。

        visibility/status 是可选过滤条件；软删除记录始终排除。
        返回按创建时间倒序排列的知识库列表。
        """

        filters = [
            KnowledgeBase.tenant_id == tenant_id,
            KnowledgeBase.deleted_at.is_(None),
        ]
        if visibility is not None:
            filters.append(KnowledgeBase.visibility == visibility)
        if status is not None:
            filters.append(KnowledgeBase.status == status)

        result = await self.session.execute(
            select(KnowledgeBase)
            .where(*filters)
            .order_by(KnowledgeBase.created_at.desc())
        )
        return list(result.scalars().all())

    async def create_knowledge_base(
        self,
        tenant_id: uuid.UUID,
        name: str,
        description: str | None = None,
        visibility: str = "private",
        owner_user_id: uuid.UUID | None = None,
        status: str = "draft",
        ogx_vector_store_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        created_by: uuid.UUID | None = None,
        updated_by: uuid.UUID | None = None,
    ) -> KnowledgeBase:
        """创建知识库记录。

        输入为租户、名称、可见性、所有者和元数据；返回已 flush 的 KnowledgeBase。
        不创建 OGX VectorStore。
        """

        knowledge_base = KnowledgeBase(
            tenant_id=tenant_id,
            name=name,
            description=description,
            visibility=visibility,
            owner_user_id=owner_user_id,
            status=status,
            ogx_vector_store_id=ogx_vector_store_id,
            metadata_json=metadata or {},
            created_by=created_by,
            updated_by=updated_by or created_by,
        )
        self.session.add(knowledge_base)
        await self.session.flush()
        return knowledge_base

    async def get_document(
        self,
        tenant_id: uuid.UUID,
        document_id: uuid.UUID,
        include_deleted: bool = False,
    ) -> Document | None:
        """按租户和文档 ID 查询文档。

        include_deleted 为 False 时排除软删除记录；返回匹配对象或 None。
        """

        filters = [
            Document.tenant_id == tenant_id,
            Document.id == document_id,
        ]
        if not include_deleted:
            filters.append(Document.deleted_at.is_(None))

        result = await self.session.execute(select(Document).where(*filters))
        return result.scalar_one_or_none()

    async def list_documents(
        self,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID | None = None,
    ) -> list[Document]:
        """列出租户内文档。

        knowledge_base_id 可将结果限定在某个知识库；软删除记录始终排除。
        """

        filters = [
            Document.tenant_id == tenant_id,
            Document.deleted_at.is_(None),
        ]
        if knowledge_base_id is not None:
            filters.append(Document.knowledge_base_id == knowledge_base_id)

        result = await self.session.execute(
            select(Document)
            .where(*filters)
            .order_by(Document.created_at.desc())
        )
        return list(result.scalars().all())

    async def create_document(
        self,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        title: str,
        description: str | None = None,
        source_type: str = "upload",
        visibility: str = "private",
        owner_user_id: uuid.UUID | None = None,
        status: str = "active",
        metadata: dict[str, Any] | None = None,
        created_by: uuid.UUID | None = None,
        updated_by: uuid.UUID | None = None,
    ) -> Document:
        """创建文档记录。

        输入为租户、知识库、标题和文档元数据；返回已 flush 的 Document。
        不创建文件版本，也不上传文件。
        """

        document = Document(
            tenant_id=tenant_id,
            knowledge_base_id=knowledge_base_id,
            title=title,
            description=description,
            source_type=source_type,
            visibility=visibility,
            owner_user_id=owner_user_id,
            status=status,
            metadata_json=metadata or {},
            created_by=created_by,
            updated_by=updated_by or created_by,
        )
        self.session.add(document)
        await self.session.flush()
        return document

    async def get_next_document_version_no(
        self,
        tenant_id: uuid.UUID,
        document_id: uuid.UUID,
    ) -> int:
        """计算文档的下一个版本号。

        tenant_id 和 document_id 限定版本集合；返回当前最大 version_no 加一。
        并发冲突仍由数据库唯一约束兜底。
        """

        result = await self.session.execute(
            select(func.max(DocumentVersion.version_no)).where(
                DocumentVersion.tenant_id == tenant_id,
                DocumentVersion.document_id == document_id,
            )
        )
        current_max = result.scalar_one_or_none()
        return (current_max or 0) + 1

    async def get_document_version(
        self,
        tenant_id: uuid.UUID,
        document_version_id: uuid.UUID,
    ) -> DocumentVersion | None:
        """按租户和版本 ID 查询文档版本。"""

        result = await self.session.execute(
            select(DocumentVersion).where(
                DocumentVersion.tenant_id == tenant_id,
                DocumentVersion.id == document_version_id,
            )
        )
        return result.scalar_one_or_none()

    async def list_document_versions(
        self,
        tenant_id: uuid.UUID,
        document_id: uuid.UUID,
    ) -> list[DocumentVersion]:
        """列出文档的全部版本。

        tenant_id 和 document_id 限定查询范围；返回按 version_no 升序排列的版本列表。
        """

        result = await self.session.execute(
            select(DocumentVersion)
            .where(
                DocumentVersion.tenant_id == tenant_id,
                DocumentVersion.document_id == document_id,
            )
            .order_by(DocumentVersion.version_no.asc())
        )
        return list(result.scalars().all())

    async def list_retrievable_document_version_pairs(
        self,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        document_version_pairs: set[tuple[uuid.UUID, uuid.UUID]],
    ) -> set[tuple[uuid.UUID, uuid.UUID]]:
        """批量校验候选 Document/DocumentVersion 是否处于可检索业务状态。

        document_version_pairs 来自 OGX attributes 中的 Ailitchi 投影 ID；返回仍属于当前
        tenant/KnowledgeBase 的有效 pair。状态规则复用当前版本激活语义：Document 未软删除
        且非 deleted，Version 是该 Document 的 current_version_id、is_active=True，并且
        file_status/index_status 均为 completed。
        """

        if not document_version_pairs:
            return set()

        pair_filters = [
            and_(
                Document.id == document_id,
                DocumentVersion.id == document_version_id,
            )
            for document_id, document_version_id in document_version_pairs
        ]
        result = await self.session.execute(
            select(Document.id, DocumentVersion.id)
            .join(DocumentVersion, DocumentVersion.document_id == Document.id)
            .where(
                Document.tenant_id == tenant_id,
                Document.knowledge_base_id == knowledge_base_id,
                Document.deleted_at.is_(None),
                Document.status != "deleted",
                DocumentVersion.tenant_id == tenant_id,
                DocumentVersion.knowledge_base_id == knowledge_base_id,
                DocumentVersion.file_status == "completed",
                DocumentVersion.index_status == "completed",
                DocumentVersion.is_active.is_(True),
                Document.current_version_id == DocumentVersion.id,
                or_(*pair_filters),
            )
        )
        return {(row[0], row[1]) for row in result.all()}

    async def create_document_version(
        self,
        tenant_id: uuid.UUID,
        document_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        version_no: int,
        filename: str,
        created_by: uuid.UUID | None = None,
        **kwargs: Any,
    ) -> DocumentVersion:
        """创建文档版本记录。

        输入包含文件元数据和索引状态；返回已 flush 的 DocumentVersion。
        不解析文件、不切 Chunk、不写入外部向量库。
        """

        version = DocumentVersion(
            tenant_id=tenant_id,
            document_id=document_id,
            knowledge_base_id=knowledge_base_id,
            version_no=version_no,
            filename=filename,
            created_by=created_by,
            **kwargs,
        )
        self.session.add(version)
        await self.session.flush()
        return version

    async def create_index_record(
        self,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        document_id: uuid.UUID,
        document_version_id: uuid.UUID,
        status: str = "queued",
        **kwargs: Any,
    ) -> DocumentIndexRecord:
        """创建索引记录。

        输入为文档版本及未来 OGX 索引映射字段；返回已 flush 的索引记录。
        不启动索引任务，也不调用 OGX。
        """

        record = DocumentIndexRecord(
            tenant_id=tenant_id,
            knowledge_base_id=knowledge_base_id,
            document_id=document_id,
            document_version_id=document_version_id,
            status=status,
            **kwargs,
        )
        self.session.add(record)
        await self.session.flush()
        return record

    async def flush(self) -> None:
        """将当前会话中的变更 flush 到数据库事务。"""

        await self.session.flush()

    async def refresh_for_response(self, resource: object) -> None:
        """刷新即将返回给 API serializer 的 ORM 对象。

        resource 是写流程返回的 ORM 实体；refresh 会在 async 上下文中加载 server-side
        default/onupdate 字段，避免同步 serializer 触发隐式数据库 IO。
        """

        await self.session.refresh(resource)

    async def commit(self) -> None:
        """提交当前数据库事务。

        本方法只作为 Service/API 事务边界的底层会话出口，不由 CRUD 方法自行调用。
        """

        await self.session.commit()

    async def rollback(self) -> None:
        """回滚当前数据库事务。

        本方法用于 Service/API 写流程异常时撤销未提交变更。
        """

        await self.session.rollback()
