"""
模块名称：知识库核心服务模块

职责：封装 KnowledgeBase、Document、DocumentVersion 的业务生命周期。

主要能力：
- 创建、查询、更新和软删除知识库与文档。
- 创建文档版本、激活已索引版本、重置失败索引状态。
- 将已创建的文档版本文件同步到 OGX File 与 VectorStoreFile。
- 查询并同步 DocumentVersion 的 OGX 文件处理状态。
- 提供 V1 可见性判断，预留后续 ACL 扩展点。

依赖：KnowledgeRepository、可选 PermissionService。

不负责内容：
- 不负责直接构造 OGX HTTP 请求，外部调用必须经由 Adapter。
- 不负责文件解析、Embedding、RAG 或 Agent。
- 不负责数据库迁移执行。
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.modules.knowledge.models import Document, DocumentVersion, KnowledgeBase
from app.modules.knowledge.repository import KnowledgeRepository
from app.modules.ogx_adapter.exceptions import OGXAdapterError, OGXRequestError, OGXUnavailableError
from app.modules.ogx_adapter.types import OGXVectorStoreFile


logger = logging.getLogger(__name__)


OGX_OUTCOME_UNKNOWN_ERROR_CODE = "OGX_OUTCOME_UNKNOWN"


@dataclass(frozen=True)
class DocumentVersionSyncStatus:
    """文档版本同步状态结果。

    输入来自本地 DocumentVersion 和 OGX 状态查询；输出用于 Service 和 API 返回。
    本类只表达状态查询结果，不执行权限判断或外部调用。
    """

    document_version_id: uuid.UUID
    ogx_file_id: str | None
    ogx_vector_store_file_id: str | None
    file_status: str
    index_status: str
    ogx_status: str | None = None
    error_code: str | None = None
    error_message: str | None = None


class KnowledgePermissionService:
    """V1 visibility checks for knowledge resources.

    Complex ACLs stay outside Sprint 2.2. Department visibility uses
    ``metadata["department_ids"]`` as the reserved binding point.
    """

    def check_kb_access(
        self,
        knowledge_base: KnowledgeBase,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        user_department_ids: set[uuid.UUID] | None = None,
    ) -> bool:
        """检查当前用户是否可访问知识库。

        knowledge_base 是目标资源；tenant_id/current_user_id 来自当前登录用户。
        user_department_ids 是用户部门集合；返回 True 表示 V1 可见性规则允许访问。
        """

        return self._check_visibility_access(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            resource_tenant_id=knowledge_base.tenant_id,
            owner_user_id=knowledge_base.owner_user_id,
            visibility=knowledge_base.visibility,
            metadata=knowledge_base.metadata_json,
            user_department_ids=user_department_ids,
        )

    def check_document_access(
        self,
        document: Document,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        user_department_ids: set[uuid.UUID] | None = None,
    ) -> bool:
        """检查当前用户是否可访问文档。

        document 是目标资源；tenant_id/current_user_id 来自当前登录用户。
        返回 True/False；不执行复杂 ACL 或索引过滤。
        """

        return self._check_visibility_access(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            resource_tenant_id=document.tenant_id,
            owner_user_id=document.owner_user_id,
            visibility=document.visibility,
            metadata=document.metadata_json,
            user_department_ids=user_department_ids,
        )

    def _check_visibility_access(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        resource_tenant_id: uuid.UUID,
        owner_user_id: uuid.UUID | None,
        visibility: str,
        metadata: dict[str, Any] | None,
        user_department_ids: set[uuid.UUID] | None,
    ) -> bool:
        """执行 private/department/tenant_public 三类可见性判断。

        资源租户不匹配时直接拒绝；未知 visibility 也拒绝。
        department 模式使用 metadata.department_ids 作为 V1 预留字段。
        """

        if resource_tenant_id != tenant_id:
            return False
        if visibility == "tenant_public":
            return True
        if visibility == "private":
            return owner_user_id == current_user_id
        if visibility == "department":
            resource_department_ids = self._metadata_department_ids(metadata or {})
            return bool(resource_department_ids & (user_department_ids or set()))
        return False

    def _metadata_department_ids(self, metadata: dict[str, Any]) -> set[uuid.UUID]:
        """从资源 metadata 中读取部门 ID 集合。

        metadata.department_ids 可以是 UUID 或字符串；格式错误会向上抛出 ValueError。
        """

        raw_department_ids = metadata.get("department_ids", [])
        department_ids: set[uuid.UUID] = set()
        for raw_department_id in raw_department_ids:
            if isinstance(raw_department_id, uuid.UUID):
                department_ids.add(raw_department_id)
            else:
                department_ids.add(uuid.UUID(str(raw_department_id)))
        return department_ids


class KnowledgeService:
    """Business boundary for knowledge core workflows."""

    def __init__(
        self,
        repository: KnowledgeRepository,
        permission_service: Any | None = None,
        access_service: KnowledgePermissionService | None = None,
        vector_store_adapter: Any | None = None,
        file_adapter: Any | None = None,
        vector_store_file_adapter: Any | None = None,
    ) -> None:
        self.repository = repository
        self.permission_service = permission_service
        self.access_service = access_service or KnowledgePermissionService()
        self.vector_store_adapter = vector_store_adapter
        self.file_adapter = file_adapter
        self.vector_store_file_adapter = vector_store_file_adapter

    async def commit(self) -> None:
        """提交当前 Knowledge 写事务。

        由 API 层在成功构造响应前调用，避免请求返回后才提交事务。
        """

        await self.repository.commit()

    async def rollback(self) -> None:
        """回滚当前 Knowledge 写事务。

        由 API 层在业务异常、序列化异常或提交失败时调用。
        """

        await self.repository.rollback()

    async def prepare_for_serialization(self, resource: object) -> None:
        """在同步 serializer 读取前加载写响应所需 ORM 字段。

        resource 是 Service 写操作返回值；对 ORM 实体执行 async refresh，
        确保 server-side default/onupdate 字段不会在 serializer 中触发隐式 IO。
        """

        if isinstance(resource, (KnowledgeBase, Document, DocumentVersion)):
            await self.repository.refresh_for_response(resource)

    async def create_knowledge_base(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        name: str,
        description: str | None = None,
        visibility: str = "private",
        metadata: dict[str, Any] | None = None,
        current_user_is_superuser: bool = False,
    ) -> KnowledgeBase:
        """创建知识库。

        tenant_id/current_user_id 来自当前用户；name 是知识库名称。
        成功返回 draft/private 默认状态的 KnowledgeBase；缺少权限时抛出 PermissionError。
        注入 vector_store_adapter 时，会先创建 OGX VectorStore，失败则不创建本地记录。
        """

        ogx_vector_store_id = await self._create_ogx_vector_store(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            name=name,
        )
        knowledge_base = await self.repository.create_knowledge_base(
            tenant_id=tenant_id,
            name=name,
            description=description,
            visibility=visibility,
            owner_user_id=current_user_id,
            status="draft",
            ogx_vector_store_id=ogx_vector_store_id,
            created_by=current_user_id,
            updated_by=current_user_id,
            metadata=metadata,
        )
        return knowledge_base

    async def list_knowledge_bases(
        self,
        tenant_id: uuid.UUID,
        visibility: str | None = None,
        status: str | None = None,
    ) -> list[KnowledgeBase]:
        """列出租户内知识库。

        visibility/status 是可选过滤条件；返回当前租户未软删除的知识库列表。
        """

        return await self.repository.list_knowledge_bases(
            tenant_id=tenant_id,
            visibility=visibility,
            status=status,
        )

    async def list_accessible_knowledge_bases(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
    ) -> list[KnowledgeBase]:
        """List knowledge bases owned by or KB-retrieve-granted to the user."""

        knowledge_bases = await self.list_knowledge_bases(tenant_id)
        allowed: list[KnowledgeBase] = []
        for knowledge_base in knowledge_bases:
            if knowledge_base.owner_user_id == current_user_id:
                allowed.append(knowledge_base)
                continue
            if await self._has_kb_retrieve_grant(
                tenant_id=tenant_id,
                current_user_id=current_user_id,
                knowledge_base_id=knowledge_base.id,
            ):
                allowed.append(knowledge_base)
        return allowed

    async def get_accessible_knowledge_base(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        current_user_is_superuser: bool = False,
    ) -> KnowledgeBase:
        """Get one KB when the current user is superuser, owner, or KB-granted."""

        knowledge_base = await self._get_existing_knowledge_base(tenant_id, knowledge_base_id)
        if current_user_is_superuser or await self._can_access_knowledge_base(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base=knowledge_base,
        ):
            return knowledge_base
        raise PermissionError("Knowledge base access denied")

    async def get_knowledge_base(
        self,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
    ) -> KnowledgeBase:
        """获取单个知识库。

        tenant_id 限定查询范围；不存在或已删除时抛出 ValueError。
        """

        return await self._get_existing_knowledge_base(tenant_id, knowledge_base_id)

    async def update_knowledge_base(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        name: str | None = None,
        description: str | None = None,
        visibility: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> KnowledgeBase:
        """更新知识库允许字段。

        仅允许 name、description、visibility、metadata。
        tenant_id 和 ogx_vector_store_id 不允许通过本方法修改；不存在时抛出 ValueError。
        """

        knowledge_base = await self._get_existing_knowledge_base(tenant_id, knowledge_base_id)
        if name is not None:
            knowledge_base.name = name
        if description is not None:
            knowledge_base.description = description
        if visibility is not None:
            knowledge_base.visibility = visibility
        if metadata is not None:
            knowledge_base.metadata_json = metadata
        knowledge_base.updated_by = current_user_id
        await self.repository.flush()
        return knowledge_base

    async def soft_delete_knowledge_base(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        current_user_is_superuser: bool = False,
    ) -> KnowledgeBase:
        """软删除知识库。

        将 status 置为 deleted 并写入 deleted_at；不物理删除文档或版本。
        V1 仅预留 OGX VectorStore 异步删除接口，不在当前请求中执行后台任务。
        """

        knowledge_base = await self._get_existing_knowledge_base(tenant_id, knowledge_base_id)
        if not current_user_is_superuser and knowledge_base.owner_user_id != current_user_id:
            raise PermissionError("Knowledge base delete denied")
        knowledge_base.status = "deleted"
        knowledge_base.deleted_at = datetime.now(UTC)
        knowledge_base.updated_by = current_user_id
        self._schedule_ogx_vector_store_delete(knowledge_base)
        await self.repository.flush()
        return knowledge_base

    async def create_document(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        title: str,
        description: str | None = None,
        source_type: str = "upload",
        visibility: str = "private",
        metadata: dict[str, Any] | None = None,
        current_user_is_superuser: bool = False,
    ) -> Document:
        """创建文档。

        knowledge_base_id 必须属于当前租户；成功返回 active 文档。
        缺少 document:create 权限时抛出 PermissionError；知识库不存在时抛出 ValueError。
        """

        knowledge_base = await self._get_existing_knowledge_base(tenant_id, knowledge_base_id)
        if not current_user_is_superuser and not await self._can_upload_to_knowledge_base(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base=knowledge_base,
        ):
            raise PermissionError("Document create denied")
        return await self.repository.create_document(
            tenant_id=tenant_id,
            knowledge_base_id=knowledge_base.id,
            title=title,
            description=description,
            source_type=source_type,
            visibility=visibility,
            owner_user_id=current_user_id,
            status="active",
            metadata=metadata,
            created_by=current_user_id,
            updated_by=current_user_id,
        )

    async def list_documents(
        self,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID | None = None,
    ) -> list[Document]:
        """列出租户内文档。

        knowledge_base_id 可选；传入时先校验知识库属于当前租户。
        返回未软删除文档，不包含文件内容。
        """

        if knowledge_base_id is not None:
            await self._get_existing_knowledge_base(tenant_id, knowledge_base_id)
        return await self.repository.list_documents(
            tenant_id=tenant_id,
            knowledge_base_id=knowledge_base_id,
        )

    async def list_accessible_documents(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
    ) -> list[Document]:
        """List documents inside one KB that are effectively retrievable by the user."""

        knowledge_base = await self._get_existing_knowledge_base(tenant_id, knowledge_base_id)
        documents = await self.list_documents(tenant_id, knowledge_base.id)
        if knowledge_base.owner_user_id == current_user_id:
            return documents
        if self.permission_service is None:
            return []
        scope = await self.permission_service.resolve_retrieval_scope(
            tenant_id, current_user_id, knowledge_base.id
        )
        if scope.is_empty:
            return []
        if scope.all_documents:
            return documents
        return [document for document in documents if document.id in scope.document_ids]

    async def get_accessible_document(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        document_id: uuid.UUID,
        current_user_is_superuser: bool = False,
    ) -> Document:
        """Get one document when the current user may view it."""

        document = await self._get_existing_document(tenant_id, document_id)
        if current_user_is_superuser:
            return document
        knowledge_base = await self._get_existing_knowledge_base(
            tenant_id,
            document.knowledge_base_id,
        )
        if knowledge_base.owner_user_id == current_user_id:
            return document
        scope = await self._resolve_retrieval_scope(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base_id=knowledge_base.id,
        )
        if scope.all_documents or document.id in scope.document_ids:
            return document
        raise PermissionError("Document access denied")

    async def get_document(
        self,
        tenant_id: uuid.UUID,
        document_id: uuid.UUID,
    ) -> Document:
        """获取单个文档。

        tenant_id 限定查询范围；不存在或已删除时抛出 ValueError。
        """

        return await self._get_existing_document(tenant_id, document_id)

    async def update_document(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        document_id: uuid.UUID,
        title: str | None = None,
        description: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Document:
        """更新文档允许字段。

        仅允许 title、description、metadata；不修改 tenant_id、knowledge_base_id 或版本指针。
        """

        document = await self._get_existing_document(tenant_id, document_id)
        if title is not None:
            document.title = title
        if description is not None:
            document.description = description
        if metadata is not None:
            document.metadata_json = metadata
        document.updated_by = current_user_id
        await self.repository.flush()
        return document

    async def soft_delete_document(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        document_id: uuid.UUID,
        current_user_is_superuser: bool = False,
    ) -> Document:
        """软删除文档。

        将文档 status 置为 deleted 并写 deleted_at。
        历史版本保留；V1 仅记录 OGX VectorStoreFile 清理边界，不执行远端删除。
        """

        document = await self._get_existing_document(tenant_id, document_id)
        await self._assert_can_manage_document(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            current_user_is_superuser=current_user_is_superuser,
            document=document,
        )
        document.status = "deleted"
        document.deleted_at = datetime.now(UTC)
        document.updated_by = current_user_id
        versions = await self.repository.list_document_versions(tenant_id, document.id)
        self._schedule_ogx_document_version_file_delete(document, versions)
        await self.repository.flush()
        return document

    async def create_document_version(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        document_id: uuid.UUID,
        filename: str,
        current_user_is_superuser: bool = False,
        **kwargs: Any,
    ) -> DocumentVersion:
        """创建文档版本。

        自动计算 version_no，并默认设置 file_status=pending_upload、index_status=not_indexed。
        不接收文件流，不上传文件，不调用 OGX。
        """

        document = await self._get_existing_document(tenant_id, document_id)
        await self._assert_can_manage_document(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            current_user_is_superuser=current_user_is_superuser,
            document=document,
        )
        version_no = await self.repository.get_next_document_version_no(tenant_id, document_id)
        return await self.repository.create_document_version(
            tenant_id=tenant_id,
            knowledge_base_id=document.knowledge_base_id,
            document_id=document.id,
            version_no=version_no,
            filename=filename,
            file_status="pending_upload",
            index_status="not_indexed",
            created_by=current_user_id,
            **kwargs,
        )

    async def upload_document_version_file(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        document_id: uuid.UUID,
        document_version_id: uuid.UUID,
        file_bytes: bytes,
        filename: str,
        mime_type: str | None = None,
        file_size: int | None = None,
        current_user_is_superuser: bool = False,
    ) -> DocumentVersion:
        """上传并绑定文档版本文件。

        OGX File 创建成功后先建立 durable checkpoint，再执行不可回滚的 VectorStore attach。
        attach 的 transport failure 只表示结果未知：保留 ``ogx_file_id``，将索引状态保持
        processing，并等待 ``sync-status`` reconciliation。重复调用同一 DocumentVersion 时，
        已有 ``ogx_file_id`` 将被复用，避免创建第二个 OGX File。
        """

        document = await self._get_existing_document(tenant_id, document_id)
        await self._assert_can_manage_document(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            current_user_is_superuser=current_user_is_superuser,
            document=document,
        )
        version = await self._get_existing_document_version(tenant_id, document_version_id)
        if version.document_id != document.id:
            raise ValueError("Document version does not belong to the document.")

        knowledge_base = await self._get_existing_knowledge_base(tenant_id, document.knowledge_base_id)
        if not knowledge_base.ogx_vector_store_id:
            raise ValueError("Knowledge base is not synced to OGX VectorStore.")
        if self.file_adapter is None or self.vector_store_file_adapter is None:
            raise ValueError("OGX file adapters are not configured.")

        # 同一业务版本已有 OGX File 时绝不重新 POST /v1/files。若先前 attach 已返回
        # binding，或 transport outcome 仍未知，则只做 reconciliation，不制造第二个副作用。
        if version.ogx_file_id:
            # 任意已有 File checkpoint 都先 reconciliation。这样即使上一请求已在 OGX
            # 完成 attach、但本地最终 commit 尚未成功，也能先 adopt 而不是重复提交。
            await self.get_document_version_sync_status(
                tenant_id=tenant_id,
                document_id=document.id,
                document_version_id=version.id,
            )
            if (
                version.ogx_vector_store_file_id
                or version.error_code == OGX_OUTCOME_UNKNOWN_ERROR_CODE
                or version.index_status in {"processing", "completed", "failed"}
            ):
                return version
            ogx_file_id = version.ogx_file_id
        else:
            try:
                ogx_file = self.file_adapter.upload(
                    file_bytes=file_bytes,
                    filename=filename,
                    purpose="user_data",
                    metadata={
                        "tenant_id": str(tenant_id),
                        "ailitchi_document_id": str(document.id),
                        "ailitchi_document_version_id": str(version.id),
                    },
                )
            except OGXAdapterError as exc:
                await self._mark_document_version_sync_failed(version, exc)
                # 失败状态需要在 Router 的异常 rollback 之前持久化。
                await self.commit()
                raise

            # Phase 1 durable checkpoint：从此即使后续 attach timeout/rollback，也不会丢失
            # 已经创建的 OGX File identity。
            version.filename = filename
            version.mime_type = mime_type
            version.file_size = file_size
            version.ogx_file_id = ogx_file.id
            version.ogx_vector_store_file_id = None
            version.file_status = self._map_ogx_file_status(ogx_file.status)
            version.index_status = "not_indexed"
            version.error_code = None
            version.error_message = None
            await self.repository.flush()
            await self.commit()
            ogx_file_id = ogx_file.id

        try:
            ogx_vector_store_file = self.vector_store_file_adapter.attach_file_to_vector_store(
                vector_store_id=knowledge_base.ogx_vector_store_id,
                file_id=ogx_file_id,
                metadata={
                    "tenant_id": str(tenant_id),
                    "ailitchi_document_id": str(document.id),
                    "ailitchi_document_version_id": str(version.id),
                },
                attributes=self._build_ogx_vector_store_file_attributes(
                    tenant_id=tenant_id,
                    knowledge_base_id=knowledge_base.id,
                    document_id=document.id,
                    document_version_id=version.id,
                ),
                chunking_strategy=version.chunking_strategy,
            )
        except OGXUnavailableError as exc:
            # 请求已经可能到达 OGX，transport failure 不能证明远端失败。
            await self._mark_document_version_attach_outcome_unknown(version, exc)
            # outcome-unknown 必须在 API 返回前 durable commit，避免 Router rollback 回到
            # not_indexed 并诱发下一次请求重复 attach。
            await self.commit()
            return version
        except OGXAdapterError as exc:
            # 非 transport 的明确 OGX 请求失败仍按失败返回，但必须保留 File checkpoint。
            await self._mark_document_version_attach_failed(version, exc)
            await self.commit()
            raise

        version.ogx_vector_store_file_id = ogx_vector_store_file.id
        version.index_status = self._map_ogx_index_status(ogx_vector_store_file.status)
        self._apply_vector_store_file_error(version, ogx_vector_store_file)
        await self.repository.flush()
        return version

    async def get_document_version_sync_status(
        self,
        tenant_id: uuid.UUID,
        document_id: uuid.UUID,
        document_version_id: uuid.UUID,
    ) -> DocumentVersionSyncStatus:
        """查询并 reconciliation 文档版本的 OGX 状态。

        只要本地已有 ``ogx_file_id`` 就可以继续对账；缺少
        ``ogx_vector_store_file_id`` 时，利用 OGX v1.2.2 的
        ``VectorStoreFile.id == File.id`` 直接按 File ID O(1) 查询。
        outcome-unknown 场景查询到 404 时保持 processing，绝不自动 re-attach。
        """

        document = await self._get_existing_document(tenant_id, document_id)
        version = await self._get_existing_document_version(tenant_id, document_version_id)
        if version.document_id != document.id:
            raise ValueError("Document version does not belong to the document.")

        knowledge_base = await self._get_existing_knowledge_base(tenant_id, document.knowledge_base_id)
        if not version.ogx_file_id:
            return self._build_document_version_sync_status(version)
        if not knowledge_base.ogx_vector_store_id:
            return self._build_document_version_sync_status(
                version,
                error_message="Knowledge base is not synced to OGX VectorStore.",
            )
        if self.file_adapter is None or self.vector_store_file_adapter is None:
            return self._build_document_version_sync_status(
                version,
                error_message="OGX file adapters are not configured.",
            )

        try:
            ogx_file_status = self.file_adapter.get_file_status(version.ogx_file_id)
        except OGXAdapterError as exc:
            # 查询失败不等于远端资源失败，不降级 file/index 业务状态。
            if version.error_code != OGX_OUTCOME_UNKNOWN_ERROR_CODE:
                version.error_code = exc.__class__.__name__
                version.error_message = str(exc)
                await self.repository.flush()
            return self._build_document_version_sync_status(version, error_message=str(exc))

        mapped_file_status = self._map_ogx_file_status(ogx_file_status.status)
        version.file_status = mapped_file_status
        missing_vector_mapping = not version.ogx_vector_store_file_id

        try:
            if missing_vector_mapping:
                ogx_vector_store_file_status = (
                    self.vector_store_file_adapter.get_vector_store_file_by_file_id(
                        vector_store_id=knowledge_base.ogx_vector_store_id,
                        file_id=version.ogx_file_id,
                    )
                )
            else:
                ogx_vector_store_file_status = (
                    self.vector_store_file_adapter.get_vector_store_file_status(
                        vector_store_id=knowledge_base.ogx_vector_store_id,
                        vector_store_file_id=version.ogx_vector_store_file_id,
                    )
                )
        except OGXRequestError as exc:
            if exc.status_code == 404 and missing_vector_mapping:
                # attach timeout 时 OGX 可能仍在 FileProcessor/Embedding 阶段，尚未将 file_id
                # 写入 VectorStore 元数据。此时立即 re-attach 会产生并发重复处理。
                if version.error_code == OGX_OUTCOME_UNKNOWN_ERROR_CODE:
                    version.index_status = "processing"
                await self.repository.flush()
                return self._build_document_version_sync_status(
                    version,
                    ogx_status=f"file={ogx_file_status.status}; vector_store_file=not_found",
                )

            version.index_status = "failed"
            version.error_code = (
                "OGX_VECTOR_STORE_FILE_NOT_FOUND" if exc.status_code == 404 else exc.__class__.__name__
            )
            version.error_message = str(exc)
            await self.repository.flush()
            return self._build_document_version_sync_status(version, error_message=str(exc))
        except OGXAdapterError as exc:
            # 传输/查询异常保持最后一次可信索引状态，而不是误标记 failed。
            if version.error_code != OGX_OUTCOME_UNKNOWN_ERROR_CODE:
                version.error_code = exc.__class__.__name__
                version.error_message = str(exc)
            await self.repository.flush()
            return self._build_document_version_sync_status(version, error_message=str(exc))

        if missing_vector_mapping:
            # OGX 查询成功即完成 adoption；在当前 OGX 实现中该 id 等于 ogx_file_id。
            version.ogx_vector_store_file_id = ogx_vector_store_file_status.id

        mapped_index_status = self._map_ogx_index_status(ogx_vector_store_file_status.status)
        version.index_status = mapped_index_status
        self._apply_vector_store_file_error(version, ogx_vector_store_file_status)

        ogx_status = (
            f"file={ogx_file_status.status}; "
            f"vector_store_file={ogx_vector_store_file_status.status}"
        )
        await self.repository.flush()
        return self._build_document_version_sync_status(version, ogx_status=ogx_status)

    async def list_document_versions(
        self,
        tenant_id: uuid.UUID,
        document_id: uuid.UUID,
        current_user_id: uuid.UUID | None = None,
        current_user_is_superuser: bool = False,
    ) -> list[DocumentVersion]:
        """列出文档版本。

        document_id 必须属于当前租户；返回该文档的全部版本。
        """

        if current_user_id is None:
            document = await self._get_existing_document(tenant_id, document_id)
        else:
            document = await self.get_accessible_document(
                tenant_id=tenant_id,
                current_user_id=current_user_id,
                current_user_is_superuser=current_user_is_superuser,
                document_id=document_id,
            )
        return await self.repository.list_document_versions(tenant_id, document.id)

    async def activate_document_version(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        document_version_id: uuid.UUID,
        current_user_is_superuser: bool = False,
    ) -> DocumentVersion:
        """激活已完成索引的文档版本。

        只有 index_status 为 completed 的版本可以激活；激活后更新
        Document.current_version_id。原 active 版本仅取消 active 状态，
        其索引仍然有效，因此保持 completed。
        """

        version = await self._get_existing_document_version(tenant_id, document_version_id)
        if version.index_status != "completed":
            raise ValueError("Only completed document versions can be activated.")

        document = await self._get_existing_document(tenant_id, version.document_id)
        await self._assert_can_manage_document(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            current_user_is_superuser=current_user_is_superuser,
            document=document,
        )
        versions = await self.repository.list_document_versions(tenant_id, document.id)
        for existing_version in versions:
            if existing_version.id == version.id:
                continue
            if existing_version.is_active:
                existing_version.is_active = False


        version.is_active = True
        document.current_version_id = version.id
        document.updated_by = current_user_id
        await self.repository.flush()
        return version

    async def retry_index(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        document_version_id: uuid.UUID,
    ) -> DocumentVersion:
        """重试失败索引，优先 reconciliation 已存在的 OGX 远端身份。

        已有 ``ogx_file_id`` 时不能盲目清状态或创建新资源，而是先查询 OGX 当前
        VectorStoreFile；只有完全没有远端 File identity 的失败版本才退回旧的
        ``failed -> not_indexed`` 本地重置语义。
        """

        version = await self._get_existing_document_version(tenant_id, document_version_id)
        if version.index_status != "failed":
            raise ValueError("Only failed document versions can be retried.")

        document = await self._get_existing_document(tenant_id, version.document_id)
        if version.ogx_file_id:
            await self.get_document_version_sync_status(
                tenant_id=tenant_id,
                document_id=document.id,
                document_version_id=version.id,
            )
            document.updated_by = current_user_id
            await self.repository.flush()
            return version

        version.index_status = "not_indexed"
        version.error_code = None
        version.error_message = None
        document.updated_by = current_user_id
        await self.repository.flush()
        return version

    async def _resolve_retrieval_scope(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
    ):
        """Resolve retrieval scope through the injected permission service."""

        if self.permission_service is None:
            raise PermissionError("Permission service is not configured")
        return await self.permission_service.resolve_retrieval_scope(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base_id=knowledge_base_id,
        )

    async def _has_kb_retrieve_grant(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
    ) -> bool:
        """Return whether the user has an explicit/effective KB retrieve grant."""

        if self.permission_service is None:
            return False
        has_grant = getattr(self.permission_service, "has_knowledge_base_retrieve_grant", None)
        if has_grant is None:
            scope = await self.permission_service.resolve_retrieval_scope(
                tenant_id,
                current_user_id,
                knowledge_base_id,
            )
            return scope.all_documents
        return await has_grant(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base_id=knowledge_base_id,
        )

    async def _can_access_knowledge_base(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base: KnowledgeBase,
    ) -> bool:
        """Allow KB owners or users with KB retrieve grant to see a KB."""

        return knowledge_base.owner_user_id == current_user_id or await self._has_kb_retrieve_grant(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base_id=knowledge_base.id,
        )

    async def _can_upload_to_knowledge_base(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base: KnowledgeBase,
    ) -> bool:
        """Allow owners or KB-retrieve-granted users to upload new documents."""

        return await self._can_access_knowledge_base(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base=knowledge_base,
        )

    async def _assert_can_manage_document(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        current_user_is_superuser: bool,
        document: Document,
    ) -> None:
        """Enforce document delete/new-version permissions for the current user."""

        if current_user_is_superuser:
            return
        knowledge_base = await self._get_existing_knowledge_base(
            tenant_id,
            document.knowledge_base_id,
        )
        if knowledge_base.owner_user_id == current_user_id:
            return
        if not await self._has_kb_retrieve_grant(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base_id=knowledge_base.id,
        ):
            raise PermissionError("Document management denied")
        if document.created_by == current_user_id or document.owner_user_id == current_user_id:
            return
        raise PermissionError("Document management denied")

    async def _require_permission(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        code: str,
    ) -> None:
        """执行可选 RBAC 权限校验。

        permission_service 未注入时跳过，用于单元测试或纯服务调用。
        注入后缺少权限会抛出 PermissionError。
        """

        if self.permission_service is None:
            return
        allowed = await self.permission_service.user_has_permission(tenant_id, current_user_id, code)
        if not allowed:
            raise PermissionError(f"Missing permission: {code}")

    async def _create_ogx_vector_store(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        name: str,
    ) -> str | None:
        """创建 OGX VectorStore 并返回映射 ID。

        vector_store_adapter 未注入时返回 None，保持纯企业侧服务调用可用。
        OGX 失败时记录错误并抛出原异常，调用方事务不应提交本地 KnowledgeBase。
        """

        if self.vector_store_adapter is None:
            return None

        try:
            vector_store = self.vector_store_adapter.create_vector_store(
                name=name,
                metadata={
                    "tenant_id": str(tenant_id),
                    "created_by": str(current_user_id),
                    "ailitchi_purpose": "knowledge_base",
                },
            )
        except OGXAdapterError:
            logger.exception(
                "Failed to create OGX VectorStore for knowledge base.",
                extra={
                    "tenant_id": str(tenant_id),
                    "created_by": str(current_user_id),
                    "knowledge_base_name": name,
                },
            )
            raise
        return vector_store.id

    def _schedule_ogx_vector_store_delete(self, knowledge_base: KnowledgeBase) -> None:
        """预留 OGX VectorStore 异步删除入口。

        V1 不启动后台任务，只记录调度意图；后续可替换为任务队列投递，并调用
        VectorStoreAdapter.delete_vector_store()。
        """

        if knowledge_base.ogx_vector_store_id:
            logger.info(
                "OGX VectorStore delete scheduled.",
                extra={
                    "knowledge_base_id": str(knowledge_base.id),
                    "ogx_vector_store_id": knowledge_base.ogx_vector_store_id,
                },
            )

    def _schedule_ogx_document_version_file_delete(
        self,
        document: Document,
        versions: list[DocumentVersion],
    ) -> None:
        """预留 Document 软删除后的 OGX VectorStoreFile 清理入口。

        V1 不执行远端删除，避免在同步 HTTP 请求中引入不可回滚副作用。后续可替换为
        任务队列投递，并调用 VectorStoreFileAdapter.remove_file_from_vector_store()。
        """

        for version in versions:
            if not version.ogx_vector_store_file_id:
                continue
            logger.info(
                "OGX VectorStoreFile delete scheduled.",
                extra={
                    "document_id": str(document.id),
                    "document_version_id": str(version.id),
                    "knowledge_base_id": str(document.knowledge_base_id),
                    "ogx_vector_store_file_id": version.ogx_vector_store_file_id,
                    "ogx_file_id": version.ogx_file_id,
                },
            )

    async def _mark_document_version_sync_failed(
        self,
        version: DocumentVersion,
        exc: OGXAdapterError,
    ) -> None:
        """记录 OGX File 创建阶段失败。

        该阶段尚未拿到可用于 reconciliation 的远端 File ID，因此保持原有 failed
        语义并清空外部映射。
        """

        version.file_status = "failed"
        version.index_status = "failed"
        version.error_code = exc.__class__.__name__
        version.error_message = str(exc)
        version.ogx_file_id = None
        version.ogx_vector_store_file_id = None
        await self.repository.flush()

    async def _mark_document_version_attach_outcome_unknown(
        self,
        version: DocumentVersion,
        exc: OGXUnavailableError,
    ) -> None:
        """记录 attach transport failure 的未知结果，不丢失 File identity。"""

        version.ogx_vector_store_file_id = None
        version.index_status = "processing"
        version.error_code = OGX_OUTCOME_UNKNOWN_ERROR_CODE
        version.error_message = str(exc)
        await self.repository.flush()

    async def _mark_document_version_attach_failed(
        self,
        version: DocumentVersion,
        exc: OGXAdapterError,
    ) -> None:
        """记录明确 attach 请求失败，同时保留已持久化 OGX File ID。"""

        version.ogx_vector_store_file_id = None
        version.index_status = "failed"
        version.error_code = exc.__class__.__name__
        version.error_message = str(exc)
        await self.repository.flush()

    def _apply_vector_store_file_error(
        self,
        version: DocumentVersion,
        ogx_vector_store_file: OGXVectorStoreFile,
    ) -> None:
        """把 OGX VectorStoreFile 的失败详情映射到 DocumentVersion。"""

        mapped_index_status = self._map_ogx_index_status(ogx_vector_store_file.status)
        if "failed" in {version.file_status, mapped_index_status}:
            version.error_code = ogx_vector_store_file.last_error_code or "OGX_STATUS_FAILED"
            version.error_message = (
                ogx_vector_store_file.last_error_message or "OGX reported failed status."
            )
            return
        version.error_code = None
        version.error_message = None

    def _build_ogx_vector_store_file_attributes(
        self,
        *,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        document_id: uuid.UUID,
        document_version_id: uuid.UUID,
    ) -> dict[str, str | int | float | bool]:
        """构造写入 OGX VectorStoreFile 的 Ailitchi attributes。

        所有 ID 均来源于当前认证租户和数据库中的业务对象，不接受客户端覆盖。
        这些 namespaced keys 用于后续 OGX Filter Pushdown 与防御性校验。
        """

        return {
            # 当前登录上下文中的 Ailitchi Tenant UUID。
            "ailitchi_tenant_id": str(tenant_id),
            # 数据库 KnowledgeBase UUID，对应本次 VectorStore 绑定所属知识库。
            "ailitchi_kb_id": str(knowledge_base_id),
            # 数据库 Document UUID，用于后续按业务文档过滤 OGX Search 结果。
            "ailitchi_document_id": str(document_id),
            # 数据库 DocumentVersion UUID，用于后续定位具体上传版本。
            "ailitchi_version_id": str(document_version_id),
        }

    def _map_ogx_file_status(self, ogx_status: str | None) -> str:
        """将 OGX File 状态映射为 Ailitchi 文件状态。

        ogx_status 是 OGX 返回的原始状态；返回 pending_upload、uploaded、processing、
        completed 或 failed。未知状态按 processing 处理，避免过早标记完成。
        """

        # OGX File 状态映射表，生产联调如发现新状态应优先扩展这里。
        completed_statuses = {"completed", "processed", "ready", "succeeded", "success"}
        failed_statuses = {"failed", "error", "cancelled", "canceled"}
        uploaded_statuses = {"uploaded", "created"}
        processing_statuses = {"processing", "in_progress", "running", "queued", "pending"}
        normalized_status = (ogx_status or "").lower()
        if not normalized_status:
            return "pending_upload"
        if normalized_status in completed_statuses:
            return "completed"
        if normalized_status in failed_statuses:
            return "failed"
        if normalized_status in uploaded_statuses:
            return "uploaded"
        if normalized_status in processing_statuses:
            return "processing"
        return "processing"

    def _map_ogx_index_status(self, ogx_status: str | None) -> str:
        """将 OGX VectorStoreFile 状态映射为 Ailitchi 索引状态。

        ogx_status 是 OGX 返回的原始绑定/索引状态；返回 pending_upload、uploaded、
        processing、completed 或 failed。indexed 作为历史兼容状态映射为 completed。
        """

        # OGX VectorStoreFile 状态映射表，indexed 是 Sprint 4.2 旧状态兼容项。
        completed_statuses = {"completed", "processed", "ready", "succeeded", "success", "indexed"}
        failed_statuses = {"failed", "error", "cancelled", "canceled"}
        uploaded_statuses = {"uploaded", "created", "attached"}
        processing_statuses = {"processing", "in_progress", "running", "queued", "pending"}
        normalized_status = (ogx_status or "").lower()
        if not normalized_status:
            return "processing"
        if normalized_status in completed_statuses:
            return "completed"
        if normalized_status in failed_statuses:
            return "failed"
        if normalized_status in uploaded_statuses:
            return "uploaded"
        if normalized_status in processing_statuses:
            return "processing"
        return "processing"

    def _build_document_version_sync_status(
        self,
        version: DocumentVersion,
        *,
        ogx_status: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> DocumentVersionSyncStatus:
        """根据当前 DocumentVersion 构造同步状态返回对象。

        version 是本地版本；ogx_status 是可选 OGX 原始状态摘要；
        error_message 优先覆盖 version.error_message，用于返回本次查询错误。
        """

        return DocumentVersionSyncStatus(
            document_version_id=version.id,
            ogx_file_id=version.ogx_file_id,
            ogx_vector_store_file_id=version.ogx_vector_store_file_id,
            file_status=version.file_status,
            index_status=version.index_status,
            ogx_status=ogx_status,
            error_code=error_code or version.error_code,
            error_message=error_message or version.error_message,
        )

    async def _get_existing_knowledge_base(
        self,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
    ) -> KnowledgeBase:
        """获取当前租户内未删除知识库，不存在时抛出 ValueError。"""

        knowledge_base = await self.repository.get_knowledge_base(tenant_id, knowledge_base_id)
        if knowledge_base is None:
            raise ValueError("Knowledge base does not exist in the current tenant.")
        return knowledge_base

    async def _get_existing_document(
        self,
        tenant_id: uuid.UUID,
        document_id: uuid.UUID,
    ) -> Document:
        """获取当前租户内未删除文档，不存在时抛出 ValueError。"""

        document = await self.repository.get_document(tenant_id, document_id)
        if document is None:
            raise ValueError("Document does not exist in the current tenant.")
        return document

    async def _get_existing_document_version(
        self,
        tenant_id: uuid.UUID,
        document_version_id: uuid.UUID,
    ) -> DocumentVersion:
        """获取当前租户内文档版本，不存在时抛出 ValueError。"""

        version = await self.repository.get_document_version(tenant_id, document_version_id)
        if version is None:
            raise ValueError("Document version does not exist in the current tenant.")
        return version
