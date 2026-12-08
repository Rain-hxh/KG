"""
模块名称：知识库 REST API 路由模块

职责：将 Knowledge Core 服务暴露为 FastAPI REST 接口。

主要能力：
- 提供知识库、文档、文档版本的 CRUD 和版本激活接口。
- 提供 DocumentVersion 原始文件上传同步入口。
- 提供 DocumentVersion 与 OGX 的同步状态查询入口。
- 解析当前用户并执行 RBAC 权限依赖。
- 将业务层 ValueError 映射为 404，将权限问题映射为 403/401。

依赖：FastAPI、数据库会话、Auth/UserRepository、PermissionService、KnowledgeService。

不负责内容：
- 不负责直接构造 OGX HTTP 请求，外部调用必须经由 Adapter。
- 不负责文件解析、Embedding、RAG 或 Agent。
- 不负责数据库迁移执行。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Annotated, Any, Callable

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import InvalidTokenError, decode_access_token
from app.db.session import get_db_session
from app.modules.auth.repository import UserRepository
from app.modules.knowledge.models import Document, DocumentVersion, KnowledgeBase
from app.modules.knowledge.repository import KnowledgeRepository
from app.modules.knowledge.schemas import (
    DocumentCreate,
    DocumentRead,
    DocumentUpdate,
    DocumentVersionCreate,
    DocumentVersionRead,
    DocumentVersionSyncStatusRead,
    KnowledgeBaseCreate,
    KnowledgeBaseRead,
    KnowledgeBaseUpdate,
)
from app.modules.knowledge.service import (
    OGX_OUTCOME_UNKNOWN_ERROR_CODE,
    DocumentVersionSyncStatus,
    KnowledgeService,
)
from app.modules.ogx_adapter.client import OGXClient
from app.modules.ogx_adapter.exceptions import OGXAdapterError
from app.modules.ogx_adapter.file_adapter import FileAdapter
from app.modules.ogx_adapter.vector_store_adapter import VectorStoreAdapter
from app.modules.ogx_adapter.vector_store_file_adapter import VectorStoreFileAdapter
from app.modules.permission.repository import PermissionRepository
from app.modules.permission.service import PermissionService


router = APIRouter(prefix="/api/v1", tags=["knowledge"])
bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class CurrentUser:
    """Authenticated user identity propagated into tenant-scoped APIs."""

    id: uuid.UUID
    tenant_id: uuid.UUID
    is_superuser: bool = False


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> CurrentUser:
    """从 Bearer token 解析当前用户。

    credentials 来自 Authorization 头；session 用于校验用户仍存在且启用。
    返回 CurrentUser；缺少 token、token 无效或用户不可用时抛出 401。
    """

    if credentials is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")

    try:
        token_payload = decode_access_token(credentials.credentials)
        tenant_id = uuid.UUID(token_payload.tenant_id)
        user_id = uuid.UUID(token_payload.subject)
    except (InvalidTokenError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token") from exc

    user = await UserRepository(session).get(tenant_id=tenant_id, user_id=user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid user")
    return CurrentUser(id=user.id, tenant_id=user.tenant_id, is_superuser=user.is_superuser)


async def get_permission_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> PermissionService:
    """构造 RBAC 权限服务依赖。"""

    return PermissionService(PermissionRepository(session))


async def get_knowledge_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    permission_service: Annotated[PermissionService, Depends(get_permission_service)],
) -> KnowledgeService:
    """构造 KnowledgeService 依赖。

    注入 PermissionService 和 OGX Adapter，让业务层执行权限校验和最小 OGX 同步。
    """

    ogx_client = OGXClient()
    return KnowledgeService(
        KnowledgeRepository(session),
        permission_service=permission_service,
        vector_store_adapter=VectorStoreAdapter(ogx_client),
        file_adapter=FileAdapter(ogx_client),
        vector_store_file_adapter=VectorStoreFileAdapter(ogx_client),
    )


def require_permission(
    code: str,
) -> Callable[[CurrentUser, PermissionService], Any]:
    """生成 API 权限依赖。

    code 是接口所需权限码；返回 FastAPI dependency。
    当前用户缺少权限时抛出 403。
    """

    async def dependency(
        current_user: Annotated[CurrentUser, Depends(get_current_user)],
        permission_service: Annotated[PermissionService, Depends(get_permission_service)],
    ) -> None:
        allowed = await permission_service.user_has_permission(
            current_user.tenant_id,
            current_user.id,
            code,
        )
        if not allowed:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Permission denied")

    return dependency


@router.post(
    "/knowledge-bases",
    response_model=KnowledgeBaseRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_knowledge_base(
    payload: KnowledgeBaseCreate,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> KnowledgeBaseRead:
    """创建知识库 API。

    payload 是创建请求；当前用户提供 tenant_id 和 created_by。
    返回 KnowledgeBaseRead；权限不足时由依赖返回 403。
    """

    return await persist_knowledge_write(
        service.create_knowledge_base(
            tenant_id=current_user.tenant_id,
            current_user_id=current_user.id,
            current_user_is_superuser=current_user.is_superuser,
            name=payload.name,
            description=payload.description,
            visibility=payload.visibility,
            metadata=payload.metadata,
        ),
        service,
        serialize_knowledge_base,
    )


@router.get(
    "/knowledge-bases",
    response_model=list[KnowledgeBaseRead],
)
async def list_knowledge_bases(
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    visibility: Annotated[str | None, Query()] = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
) -> list[KnowledgeBaseRead]:
    """查询知识库列表 API。

    visibility/status_filter 是可选筛选条件；结果限定在当前用户租户内。
    """

    if current_user.is_superuser:
        knowledge_bases = await service.list_knowledge_bases(
            tenant_id=current_user.tenant_id,
            visibility=visibility,
            status=status_filter,
        )
    else:
        knowledge_bases = await service.list_accessible_knowledge_bases(
            tenant_id=current_user.tenant_id,
            current_user_id=current_user.id,
        )
        if visibility is not None:
            knowledge_bases = [kb for kb in knowledge_bases if kb.visibility == visibility]
        if status_filter is not None:
            knowledge_bases = [kb for kb in knowledge_bases if kb.status == status_filter]
    return [serialize_knowledge_base(knowledge_base) for knowledge_base in knowledge_bases]


@router.get(
    "/knowledge-bases/{knowledge_base_id}",
    response_model=KnowledgeBaseRead,
)
async def get_knowledge_base(
    knowledge_base_id: uuid.UUID,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> KnowledgeBaseRead:
    """查询单个知识库 API，不存在或跨租户时返回 404。"""

    return serialize_knowledge_base(
        await fetch_or_404(
            service.get_accessible_knowledge_base(
                tenant_id=current_user.tenant_id,
                current_user_id=current_user.id,
                current_user_is_superuser=current_user.is_superuser,
                knowledge_base_id=knowledge_base_id,
            )
        )
    )


@router.patch(
    "/knowledge-bases/{knowledge_base_id}",
    response_model=KnowledgeBaseRead,
    dependencies=[Depends(require_permission("knowledge_base:update"))],
)
async def update_knowledge_base(
    knowledge_base_id: uuid.UUID,
    payload: KnowledgeBaseUpdate,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> KnowledgeBaseRead:
    """更新知识库 API。

    仅透传业务层允许字段；tenant_id 和 ogx_vector_store_id 不可由 API 修改。
    """

    return await persist_knowledge_write(
        fetch_or_404(
            service.update_knowledge_base(
                tenant_id=current_user.tenant_id,
                current_user_id=current_user.id,
                knowledge_base_id=knowledge_base_id,
                name=payload.name,
                description=payload.description,
                visibility=payload.visibility,
                metadata=payload.metadata,
            )
        ),
        service,
        serialize_knowledge_base,
    )


@router.delete(
    "/knowledge-bases/{knowledge_base_id}",
    response_model=KnowledgeBaseRead,
)
async def delete_knowledge_base(
    knowledge_base_id: uuid.UUID,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> KnowledgeBaseRead:
    """软删除知识库 API。

    返回被标记删除后的知识库；不物理删除数据，不调用 OGX。
    """

    return await persist_knowledge_write(
        fetch_or_404(
            service.soft_delete_knowledge_base(
                tenant_id=current_user.tenant_id,
                current_user_id=current_user.id,
                current_user_is_superuser=current_user.is_superuser,
                knowledge_base_id=knowledge_base_id,
            )
        ),
        service,
        serialize_knowledge_base,
    )


@router.post(
    "/documents",
    response_model=DocumentRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_document(
    payload: DocumentCreate,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> DocumentRead:
    """创建文档 API。

    payload.knowledge_base_id 必须属于当前租户；返回 DocumentRead。
    当前阶段不接收文件内容。
    """

    return await persist_knowledge_write(
        fetch_or_404(
            service.create_document(
                tenant_id=current_user.tenant_id,
                current_user_id=current_user.id,
                current_user_is_superuser=current_user.is_superuser,
                knowledge_base_id=uuid.UUID(payload.knowledge_base_id),
                title=payload.title,
                description=payload.description,
                source_type=payload.source_type,
                visibility=payload.visibility,
                metadata=payload.metadata,
            )
        ),
        service,
        serialize_document,
    )


@router.get(
    "/documents",
    response_model=list[DocumentRead],
)
async def list_documents(
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    knowledge_base_id: Annotated[uuid.UUID | None, Query()] = None,
) -> list[DocumentRead]:
    """查询文档列表 API。

    knowledge_base_id 可选；结果限定在当前用户租户内且不包含软删除文档。
    """

    if current_user.is_superuser:
        documents = await service.list_documents(
            tenant_id=current_user.tenant_id,
            knowledge_base_id=knowledge_base_id,
        )
    elif knowledge_base_id is not None:
        documents = await service.list_accessible_documents(
            tenant_id=current_user.tenant_id,
            current_user_id=current_user.id,
            knowledge_base_id=knowledge_base_id,
        )
    else:
        documents = []
        for kb in await service.list_accessible_knowledge_bases(
            current_user.tenant_id, current_user.id
        ):
            documents.extend(
                await service.list_accessible_documents(
                    current_user.tenant_id, current_user.id, kb.id
                )
            )
    return [serialize_document(document) for document in documents]


@router.get(
    "/documents/{document_id}",
    response_model=DocumentRead,
)
async def get_document(
    document_id: uuid.UUID,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> DocumentRead:
    """查询单个文档 API，不存在或跨租户时返回 404。"""

    return serialize_document(
        await fetch_or_404(
            service.get_accessible_document(
                tenant_id=current_user.tenant_id,
                current_user_id=current_user.id,
                current_user_is_superuser=current_user.is_superuser,
                document_id=document_id,
            )
        )
    )


@router.patch(
    "/documents/{document_id}",
    response_model=DocumentRead,
    dependencies=[Depends(require_permission("document:update"))],
)
async def update_document(
    document_id: uuid.UUID,
    payload: DocumentUpdate,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> DocumentRead:
    """更新文档 API，仅允许 title、description、metadata。"""

    return await persist_knowledge_write(
        fetch_or_404(
            service.update_document(
                tenant_id=current_user.tenant_id,
                current_user_id=current_user.id,
                document_id=document_id,
                title=payload.title,
                description=payload.description,
                metadata=payload.metadata,
            )
        ),
        service,
        serialize_document,
    )


@router.delete(
    "/documents/{document_id}",
    response_model=DocumentRead,
)
async def delete_document(
    document_id: uuid.UUID,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> DocumentRead:
    """软删除文档 API。

    保留历史版本，不调用 OGX 删除文件或索引。
    """

    return await persist_knowledge_write(
        fetch_or_404(
            service.soft_delete_document(
                tenant_id=current_user.tenant_id,
                current_user_id=current_user.id,
                current_user_is_superuser=current_user.is_superuser,
                document_id=document_id,
            )
        ),
        service,
        serialize_document,
    )


@router.post(
    "/documents/{document_id}/versions",
    response_model=DocumentVersionRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_document_version(
    document_id: uuid.UUID,
    payload: DocumentVersionCreate,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> DocumentVersionRead:
    """创建文档版本 API。

    当前阶段仅记录文件元数据和版本状态，不处理文件上传。
    """

    return await persist_knowledge_write(
        fetch_or_404(
            service.create_document_version(
                tenant_id=current_user.tenant_id,
                current_user_id=current_user.id,
                current_user_is_superuser=current_user.is_superuser,
                document_id=document_id,
                filename=payload.filename,
                mime_type=payload.mime_type,
                file_size=payload.file_size,
                file_hash=payload.file_hash,
                storage_uri=payload.storage_uri,
                chunking_strategy=payload.chunking_strategy,
            )
        ),
        service,
        serialize_document_version,
    )


@router.get(
    "/documents/{document_id}/versions",
    response_model=list[DocumentVersionRead],
)
async def list_document_versions(
    document_id: uuid.UUID,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> list[DocumentVersionRead]:
    """查询文档版本列表 API。"""

    versions = await fetch_or_404(
        service.list_document_versions(
            tenant_id=current_user.tenant_id,
            current_user_id=current_user.id,
            current_user_is_superuser=current_user.is_superuser,
            document_id=document_id,
        )
    )
    return [serialize_document_version(version) for version in versions]


@router.post(
    "/documents/{document_id}/versions/{version_id}/upload",
    response_model=DocumentVersionRead,
)
async def upload_document_version_file(
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    file_bytes: Annotated[bytes, Body(media_type="application/octet-stream")],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    filename: Annotated[str, Query()],
    response: Response,
    content_type: Annotated[str | None, Header(alias="content-type")] = None,
) -> DocumentVersionRead:
    """上传文档版本文件 API。

    document_id/version_id 指定本地文档版本；file_bytes 是原始文件内容。
    filename 来自 query 参数；content_type 来自请求头。
    成功返回写入 OGX File 和 VectorStoreFile 映射后的版本。
    """

    try:
        result = await persist_knowledge_write(
            fetch_or_404(
                service.upload_document_version_file(
                    tenant_id=current_user.tenant_id,
                    current_user_id=current_user.id,
                    current_user_is_superuser=current_user.is_superuser,
                    document_id=document_id,
                    document_version_id=version_id,
                    file_bytes=file_bytes,
                    filename=filename,
                    mime_type=content_type,
                    file_size=len(file_bytes),
                )
            ),
            service,
            serialize_document_version,
        )
        if result.error_code == OGX_OUTCOME_UNKNOWN_ERROR_CODE:
            response.status_code = status.HTTP_202_ACCEPTED
        return result
    except OGXAdapterError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="OGX request failed",
        ) from exc


@router.get(
    "/documents/{document_id}/versions/{version_id}/sync-status",
    response_model=DocumentVersionSyncStatusRead,
)
async def get_document_version_sync_status(
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> DocumentVersionSyncStatusRead:
    """查询文档版本 OGX 同步状态 API。

    document_id/version_id 指定本地资源；返回本地状态、OGX 映射 ID 和错误摘要。
    OGX 状态查询失败由业务层转为 failed 状态，不导致 API 崩溃。
    """

    async def get_accessible_status() -> DocumentVersionSyncStatus:
        await fetch_or_404(
            service.get_accessible_document(
                tenant_id=current_user.tenant_id,
                current_user_id=current_user.id,
                current_user_is_superuser=current_user.is_superuser,
                document_id=document_id,
            )
        )
        return await fetch_or_404(
            service.get_document_version_sync_status(
                tenant_id=current_user.tenant_id,
                document_id=document_id,
                document_version_id=version_id,
            )
        )

    return await persist_knowledge_write(
        get_accessible_status(),
        service,
        serialize_document_version_sync_status,
    )


@router.post(
    "/documents/{document_id}/versions/{version_id}/activate",
    response_model=DocumentVersionRead,
)
async def activate_document_version(
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> DocumentVersionRead:
    """激活文档版本 API。

    document_id 用于确认路径资源归属；version_id 是待激活版本。
    版本不存在、跨文档或跨租户时返回 404。
    """

    async def activate_existing_version() -> DocumentVersion:
        """校验路径文档后激活版本。"""

        await fetch_or_404(
            service.get_accessible_document(
                tenant_id=current_user.tenant_id,
                current_user_id=current_user.id,
                current_user_is_superuser=current_user.is_superuser,
                document_id=document_id,
            )
        )
        version = await fetch_or_404(
            service.activate_document_version(
                tenant_id=current_user.tenant_id,
                current_user_id=current_user.id,
                current_user_is_superuser=current_user.is_superuser,
                document_version_id=version_id,
            )
        )
        if version.document_id != document_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resource not found")
        return version

    return await persist_knowledge_write(
        activate_existing_version(),
        service,
        serialize_document_version,
    )


async def fetch_or_404(awaitable: Any) -> Any:
    """将业务层 ValueError 转换为 HTTP 404。"""

    try:
        return await awaitable
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Permission denied") from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resource not found") from exc


async def persist_knowledge_write(
    awaitable: Any,
    service: KnowledgeService,
    serializer: Callable[[Any], Any],
) -> Any:
    """执行 Knowledge 写流程并在响应返回前提交事务。

    awaitable 是 Service 写操作；serializer 在 commit 前构造响应对象，避免提交后序列化失败。
    状态流转：业务成功并完成响应构造 -> commit -> 返回；任一异常 -> rollback -> 抛出。
    """

    try:
        resource = await awaitable
        await service.prepare_for_serialization(resource)
        response = serializer(resource)
        await service.commit()
        return response
    except PermissionError as exc:
        await service.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Permission denied") from exc
    except Exception:
        await service.rollback()
        raise


def serialize_knowledge_base(knowledge_base: KnowledgeBase) -> KnowledgeBaseRead:
    """将 KnowledgeBase ORM 对象转换为 API 响应结构。"""

    return KnowledgeBaseRead(
        id=str(knowledge_base.id),
        tenant_id=str(knowledge_base.tenant_id),
        name=knowledge_base.name,
        description=knowledge_base.description,
        visibility=knowledge_base.visibility,
        status=knowledge_base.status,
        metadata=knowledge_base.metadata_json,
        owner_user_id=to_optional_str(knowledge_base.owner_user_id),
        ogx_vector_store_id=knowledge_base.ogx_vector_store_id,
        created_by=to_optional_str(knowledge_base.created_by),
        updated_by=to_optional_str(knowledge_base.updated_by),
        created_at=knowledge_base.created_at,
        updated_at=knowledge_base.updated_at,
        deleted_at=knowledge_base.deleted_at,
    )


def serialize_document(document: Document) -> DocumentRead:
    """将 Document ORM 对象转换为 API 响应结构。"""

    return DocumentRead(
        id=str(document.id),
        tenant_id=str(document.tenant_id),
        knowledge_base_id=str(document.knowledge_base_id),
        title=document.title,
        description=document.description,
        source_type=document.source_type,
        visibility=document.visibility,
        status=document.status,
        metadata=document.metadata_json,
        owner_user_id=to_optional_str(document.owner_user_id),
        current_version_id=to_optional_str(document.current_version_id),
        created_by=to_optional_str(document.created_by),
        updated_by=to_optional_str(document.updated_by),
        created_at=document.created_at,
        updated_at=document.updated_at,
        deleted_at=document.deleted_at,
    )


def serialize_document_version(version: DocumentVersion) -> DocumentVersionRead:
    """将 DocumentVersion ORM 对象转换为 API 响应结构。"""

    return DocumentVersionRead(
        id=str(version.id),
        tenant_id=str(version.tenant_id),
        document_id=str(version.document_id),
        knowledge_base_id=str(version.knowledge_base_id),
        version_no=version.version_no,
        filename=version.filename,
        mime_type=version.mime_type,
        file_size=version.file_size,
        file_hash=version.file_hash,
        storage_uri=version.storage_uri,
        ogx_file_id=version.ogx_file_id,
        ogx_vector_store_file_id=version.ogx_vector_store_file_id,
        file_status=version.file_status,
        index_status=version.index_status,
        chunking_strategy=version.chunking_strategy,
        error_code=version.error_code,
        error_message=version.error_message,
        is_active=version.is_active,
        created_at=version.created_at,
        updated_at=version.updated_at,
    )


def serialize_document_version_sync_status(
    sync_status: DocumentVersionSyncStatus,
) -> DocumentVersionSyncStatusRead:
    """将 DocumentVersionSyncStatus 转换为 API 响应结构。"""

    return DocumentVersionSyncStatusRead(
        document_version_id=str(sync_status.document_version_id),
        ogx_file_id=sync_status.ogx_file_id,
        ogx_vector_store_file_id=sync_status.ogx_vector_store_file_id,
        file_status=sync_status.file_status,
        index_status=sync_status.index_status,
        ogx_status=sync_status.ogx_status,
        error_code=sync_status.error_code,
        error_message=sync_status.error_message,
    )


def to_optional_str(value: object | None) -> str | None:
    """将可空 ID 字段转换为响应中的字符串。"""

    if value is None:
        return None
    return str(value)
