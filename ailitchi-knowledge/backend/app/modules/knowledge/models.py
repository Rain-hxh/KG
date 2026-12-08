"""
模块名称：知识库核心数据模型模块

职责：声明 KnowledgeBase、Document、DocumentVersion 和索引记录的 ORM 模型。

主要能力：
- 保存租户内知识库、文档、文档版本和索引状态。
- 预留 OGX 文件、VectorStore 和索引批次的映射字段。
- 维护知识库到文档、文档到版本、版本到索引记录的关系。

依赖：SQLAlchemy ORM、公共 BaseModel、租户和用户模型外键。

不负责内容：
- 不负责调用 OGX API。
- 不负责文件上传、解析、Embedding、RAG 或 Agent。
- 不负责数据库迁移执行。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import BaseModel


class KnowledgeBase(BaseModel):
    """知识库模型。

    输入输出对应 knowledge_bases 表；tenant_id 是企业隔离边界。
    ogx_vector_store_id 是未来 OGX VectorStore 映射字段，当前模型层不调用 OGX。
    """

    __tablename__ = "knowledge_bases"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_knowledge_bases_tenant_name"),
        Index("ix_knowledge_bases_tenant_id", "tenant_id"),
        Index("ix_knowledge_bases_tenant_status", "tenant_id", "status"),
        Index("ix_knowledge_bases_tenant_visibility", "tenant_id", "visibility"),
        Index("ix_knowledge_bases_ogx_vector_store_id", "ogx_vector_store_id"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    visibility: Mapped[str] = mapped_column(String(32), nullable=False, default="private")
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    ogx_vector_store_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column("metadata", JSON, nullable=False, default=dict)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    documents = relationship("Document", back_populates="knowledge_base")


class Document(BaseModel):
    """文档模型。

    输入输出对应 documents 表；每个文档必须归属一个租户内知识库。
    current_version_id 指向当前激活版本；删除采用软删除，不直接删除历史版本。
    """

    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "knowledge_base_id",
            "title",
            name="uq_documents_tenant_knowledge_title",
        ),
        Index("ix_documents_tenant_id", "tenant_id"),
        Index("ix_documents_knowledge_base_id", "knowledge_base_id"),
        Index("ix_documents_tenant_status", "tenant_id", "status"),
        Index("ix_documents_current_version_id", "current_version_id"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
    )
    knowledge_base_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, default="upload")
    visibility: Mapped[str] = mapped_column(String(32), nullable=False, default="private")
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("document_versions.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    metadata_json: Mapped[dict[str, Any]] = mapped_column("metadata", JSON, nullable=False, default=dict)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    knowledge_base = relationship("KnowledgeBase", back_populates="documents")
    versions = relationship(
        "DocumentVersion",
        back_populates="document",
        foreign_keys="DocumentVersion.document_id",
    )
    current_version = relationship(
        "DocumentVersion",
        foreign_keys=[current_version_id],
        post_update=True,
    )
    index_records = relationship("DocumentIndexRecord", back_populates="document")


class DocumentVersion(BaseModel):
    """文档版本模型。

    输入输出对应 document_versions 表；保存文件元数据和索引生命周期状态。
    ogx_file_id 与 ogx_vector_store_file_id 是未来外部执行引擎映射字段。
    """

    __tablename__ = "document_versions"
    __table_args__ = (
        UniqueConstraint(
            "document_id",
            "version_no",
            name="uq_document_versions_document_version_no",
        ),
        Index("ix_document_versions_tenant_id", "tenant_id"),
        Index("ix_document_versions_document_id", "document_id"),
        Index("ix_document_versions_knowledge_base_id", "knowledge_base_id"),
        Index("ix_document_versions_file_status", "file_status"),
        Index("ix_document_versions_index_status", "index_status"),
        Index("ix_document_versions_ogx_file_id", "ogx_file_id"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    knowledge_base_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"),
        nullable=False,
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    filename: Mapped[str] = mapped_column(String(512), nullable=False)
    mime_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    file_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    file_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    storage_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    ogx_file_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ogx_vector_store_file_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    file_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending_upload")
    index_status: Mapped[str] = mapped_column(String(32), nullable=False, default="not_indexed")
    chunking_strategy: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    document = relationship(
        "Document",
        back_populates="versions",
        foreign_keys=[document_id],
    )
    knowledge_base = relationship("KnowledgeBase")
    index_records = relationship("DocumentIndexRecord", back_populates="document_version")


class DocumentIndexRecord(BaseModel):
    """文档索引记录模型。

    输入输出对应 document_index_records 表；记录一次版本索引任务的状态和错误信息。
    本模型只保存状态，不执行索引、Embedding 或 Vector Store 写入。
    """

    __tablename__ = "document_index_records"
    __table_args__ = (
        Index("ix_document_index_records_tenant_id", "tenant_id"),
        Index("ix_document_index_records_knowledge_base_id", "knowledge_base_id"),
        Index("ix_document_index_records_document_id", "document_id"),
        Index("ix_document_index_records_document_version_id", "document_version_id"),
        Index("ix_document_index_records_status", "status"),
        Index("ix_document_index_records_ogx_batch_id", "ogx_batch_id"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
    )
    knowledge_base_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"),
        nullable=False,
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    document_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("document_versions.id", ondelete="CASCADE"),
        nullable=False,
    )
    ogx_vector_store_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ogx_file_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ogx_vector_store_file_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ogx_batch_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    chunk_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    knowledge_base = relationship("KnowledgeBase")
    document = relationship("Document", back_populates="index_records")
    document_version = relationship("DocumentVersion", back_populates="index_records")
