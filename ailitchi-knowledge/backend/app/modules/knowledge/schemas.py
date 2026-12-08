"""
模块名称：知识库 API Schema 模块

职责：声明 Knowledge Core REST API 使用的 Pydantic 请求和响应结构。

主要能力：
- 描述知识库、文档和文档版本的 create/update/read DTO。
- 对外使用 metadata 字段，隐藏 ORM 内部 metadata_json 命名。
- 保留 OGX 映射字段的只读输出位置。
- 描述文档版本同步状态查询响应。

依赖：Pydantic。

不负责内容：
- 不负责业务校验和权限判断。
- 不负责调用 OGX、文件上传、Embedding、RAG 或 Agent。
- 不负责数据库迁移执行。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class KnowledgeBaseBase(BaseModel):
    """知识库创建和读取共享字段。

    metadata 是业务扩展 JSON；当前不用于 OGX 调用。
    """

    name: str
    description: str | None = None
    visibility: str = "private"
    metadata: dict[str, Any] = Field(default_factory=dict)


class KnowledgeBaseCreate(KnowledgeBaseBase):
    """创建知识库请求结构。"""

    pass


class KnowledgeBaseUpdate(BaseModel):
    """更新知识库请求结构。

    只暴露允许修改的字段，不包含 tenant_id 或 ogx_vector_store_id。
    """

    name: str | None = None
    description: str | None = None
    visibility: str | None = None
    metadata: dict[str, Any] | None = None


class KnowledgeBaseRead(BaseModel):
    """知识库读取响应结构。

    包含审计字段和未来 OGX VectorStore 映射字段。
    """

    id: str
    tenant_id: str
    name: str
    description: str | None = None
    visibility: str
    status: str
    metadata: dict[str, Any]
    owner_user_id: str | None = None
    ogx_vector_store_id: str | None = None
    created_by: str | None = None
    updated_by: str | None = None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None


class DocumentBase(BaseModel):
    """文档创建和读取共享字段。"""

    title: str
    description: str | None = None
    source_type: str = "upload"
    visibility: str = "private"
    metadata: dict[str, Any] = Field(default_factory=dict)


class DocumentCreate(DocumentBase):
    """创建文档请求结构。

    knowledge_base_id 指定文档归属；文件内容不在本阶段处理。
    """

    knowledge_base_id: str


class DocumentUpdate(BaseModel):
    """更新文档请求结构。

    只允许修改标题、描述和 metadata。
    """

    title: str | None = None
    description: str | None = None
    metadata: dict[str, Any] | None = None


class DocumentRead(BaseModel):
    """文档读取响应结构。"""

    id: str
    tenant_id: str
    knowledge_base_id: str
    title: str
    description: str | None = None
    source_type: str = "upload"
    visibility: str = "private"
    status: str = "active"
    metadata: dict[str, Any]
    owner_user_id: str | None = None
    current_version_id: str | None = None
    created_by: str | None = None
    updated_by: str | None = None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None


class DocumentVersionCreate(BaseModel):
    """创建文档版本请求结构。

    仅记录文件元数据；不上传文件、不解析文件、不调用 OGX。
    """

    filename: str
    mime_type: str | None = None
    file_size: int | None = None
    file_hash: str | None = None
    storage_uri: str | None = None
    chunking_strategy: dict[str, Any] | None = None


class DocumentVersionRead(BaseModel):
    """文档版本读取响应结构。

    包含文件生命周期、索引状态和未来 OGX 文件映射字段。
    """

    id: str
    tenant_id: str
    document_id: str
    knowledge_base_id: str
    version_no: int
    filename: str
    mime_type: str | None = None
    file_size: int | None = None
    file_hash: str | None = None
    storage_uri: str | None = None
    ogx_file_id: str | None = None
    ogx_vector_store_file_id: str | None = None
    file_status: str
    index_status: str
    chunking_strategy: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class DocumentVersionSyncStatusRead(BaseModel):
    """文档版本同步状态读取响应结构。

    仅返回本地版本状态、OGX 映射 ID、OGX 原始状态摘要和错误信息。
    不包含文件内容、Chunk、Retrieval 或 Agent 信息。
    """

    document_version_id: str
    ogx_file_id: str | None = None
    ogx_vector_store_file_id: str | None = None
    file_status: str
    index_status: str
    ogx_status: str | None = None
    error_code: str | None = None
    error_message: str | None = None


class DocumentIndexRecordRead(BaseModel):
    """索引记录读取响应结构。

    当前用于内部状态表达；不会触发索引任务。
    """

    id: str
    tenant_id: str
    knowledge_base_id: str
    document_id: str
    document_version_id: str
    ogx_vector_store_id: str | None = None
    ogx_file_id: str | None = None
    ogx_vector_store_file_id: str | None = None
    ogx_batch_id: str | None = None
    status: str
    retry_count: int
    chunk_count: int | None = None
    last_error_code: str | None = None
    last_error_message: str | None = None
    created_at: datetime
    updated_at: datetime
