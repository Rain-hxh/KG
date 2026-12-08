"""
模块名称：权限数据模型模块

职责：声明 RBAC 角色、权限、用户角色、角色权限和资源 ACL grant 的 ORM 模型。

主要能力：
- 保存租户内角色。
- 保存全局权限码。
- 保存用户到角色、角色到权限的授权关系。
- 保存 USER、ROLE、DEPARTMENT 对具体 KnowledgeBase/Document 的 allow grant。

依赖：SQLAlchemy ORM、公共 BaseModel、用户和租户模型关系。

不负责内容：
- 不负责部门层级继承或显式 DENY。
- 不负责权限解析算法。
- 不负责 OGX 调用、RAG、文件上传或数据库迁移。
"""

from __future__ import annotations

import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import BaseModel


class Role(BaseModel):
    """租户内角色模型。

    输入输出对应 roles 表；tenant_id 和 code 共同唯一。
    本模型只表达角色定义，不直接判断用户权限。
    """

    __tablename__ = "roles"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_roles_tenant_code"),
        Index("ix_roles_tenant_id", "tenant_id"),
        Index("ix_roles_tenant_code", "tenant_id", "code"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
    )
    code: Mapped[str] = mapped_column(String(100), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    tenant = relationship("Tenant", back_populates="roles")
    user_links = relationship("UserRole", back_populates="role")
    permission_links = relationship("RolePermission", back_populates="role")


class Permission(BaseModel):
    """全局权限码模型。

    输入输出对应 permissions 表；code 全局唯一。
    resource/action 用于描述权限范围，不承载具体资源 ACL。
    """

    __tablename__ = "permissions"
    __table_args__ = (
        UniqueConstraint("code", name="uq_permissions_code"),
        Index("ix_permissions_resource_action", "resource", "action"),
    )

    code: Mapped[str] = mapped_column(String(150), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    resource: Mapped[str] = mapped_column(String(100), nullable=False)
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    role_links = relationship("RolePermission", back_populates="permission")
    resource_acl_grants = relationship("ResourceACLGrant", back_populates="permission")


class UserRole(BaseModel):
    """用户与角色的授权关系模型。

    tenant_id、user_id、role_id 共同确定一次角色授予。
    本模型不存储权限码快照，权限通过角色权限关系实时解析。
    """

    __tablename__ = "user_roles"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", "role_id", name="uq_user_roles_tenant_user_role"),
        Index("ix_user_roles_tenant_id", "tenant_id"),
        Index("ix_user_roles_user_id", "user_id"),
        Index("ix_user_roles_role_id", "role_id"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("roles.id", ondelete="CASCADE"),
        nullable=False,
    )

    user = relationship("User", back_populates="role_links")
    role = relationship("Role", back_populates="user_links")


class RolePermission(BaseModel):
    """角色与权限的授权关系模型。

    tenant_id、role_id、permission_id 共同确定一次权限授予。
    不表达文档级或知识库级 ACL。
    """

    __tablename__ = "role_permissions"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "role_id",
            "permission_id",
            name="uq_role_permissions_tenant_role_permission",
        ),
        Index("ix_role_permissions_tenant_id", "tenant_id"),
        Index("ix_role_permissions_role_id", "role_id"),
        Index("ix_role_permissions_permission_id", "permission_id"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("roles.id", ondelete="CASCADE"),
        nullable=False,
    )
    permission_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("permissions.id", ondelete="CASCADE"),
        nullable=False,
    )

    role = relationship("Role", back_populates="permission_links")
    permission = relationship("Permission", back_populates="role_links")


class ResourceACLGrant(BaseModel):
    """资源 ACL allow grant 模型。

    本表是 ACL Grant 的事实源：tenant 内某个 USER、ROLE 或 DEPARTMENT 被授予某个
    Permission 对某个 concrete KnowledgeBase 或 Document 的 allow 权限。
    resource_type 决定 resource_id 的语义；V1 只支持 knowledge_base 和 document。
    """

    __tablename__ = "resource_acl_grants"
    __table_args__ = (
        CheckConstraint(
            "principal_type in ('USER', 'ROLE', 'DEPARTMENT')",
            name="ck_resource_acl_grants_principal_type",
        ),
        CheckConstraint(
            "resource_type in ('knowledge_base', 'document')",
            name="ck_resource_acl_grants_resource_type",
        ),
        CheckConstraint(
            """
            (
                principal_type = 'USER'
                and user_id is not null
                and role_id is null
                and department_id is null
            )
            or (
                principal_type = 'ROLE'
                and user_id is null
                and role_id is not null
                and department_id is null
            )
            or (
                principal_type = 'DEPARTMENT'
                and user_id is null
                and role_id is null
                and department_id is not null
            )
            """,
            name="ck_resource_acl_grants_principal_target",
        ),
        CheckConstraint(
            """
            (
                resource_type = 'knowledge_base'
                and knowledge_base_id is not null
                and document_id is null
            )
            or (
                resource_type = 'document'
                and knowledge_base_id is not null
                and document_id is not null
            )
            """,
            name="ck_resource_acl_grants_resource_target",
        ),
        Index("ix_resource_acl_grants_tenant_id", "tenant_id"),
        Index(
            "ix_resource_acl_grants_tenant_permission_resource",
            "tenant_id",
            "permission_id",
            "resource_type",
            "knowledge_base_id",
            "document_id",
            "enabled",
        ),
        Index(
            "ix_resource_acl_grants_user",
            "tenant_id",
            "principal_type",
            "user_id",
            "permission_id",
            "resource_type",
            "enabled",
        ),
        Index(
            "ix_resource_acl_grants_role",
            "tenant_id",
            "principal_type",
            "role_id",
            "permission_id",
            "resource_type",
            "enabled",
        ),
        Index(
            "ix_resource_acl_grants_department",
            "tenant_id",
            "principal_type",
            "department_id",
            "permission_id",
            "resource_type",
            "enabled",
        ),
        Index(
            "uq_resource_acl_grants_user_kb",
            "tenant_id",
            "user_id",
            "permission_id",
            "knowledge_base_id",
            unique=True,
            postgresql_where=text(
                "principal_type = 'USER' and resource_type = 'knowledge_base' "
                "and document_id is null"
            ),
        ),
        Index(
            "uq_resource_acl_grants_role_kb",
            "tenant_id",
            "role_id",
            "permission_id",
            "knowledge_base_id",
            unique=True,
            postgresql_where=text(
                "principal_type = 'ROLE' and resource_type = 'knowledge_base' "
                "and document_id is null"
            ),
        ),
        Index(
            "uq_resource_acl_grants_department_kb",
            "tenant_id",
            "department_id",
            "permission_id",
            "knowledge_base_id",
            unique=True,
            postgresql_where=text(
                "principal_type = 'DEPARTMENT' and resource_type = 'knowledge_base' "
                "and document_id is null"
            ),
        ),
        Index(
            "uq_resource_acl_grants_user_document",
            "tenant_id",
            "user_id",
            "permission_id",
            "document_id",
            unique=True,
            postgresql_where=text("principal_type = 'USER' and resource_type = 'document'"),
        ),
        Index(
            "uq_resource_acl_grants_role_document",
            "tenant_id",
            "role_id",
            "permission_id",
            "document_id",
            unique=True,
            postgresql_where=text("principal_type = 'ROLE' and resource_type = 'document'"),
        ),
        Index(
            "uq_resource_acl_grants_department_document",
            "tenant_id",
            "department_id",
            "permission_id",
            "document_id",
            unique=True,
            postgresql_where=text("principal_type = 'DEPARTMENT' and resource_type = 'document'"),
        ),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
    )
    permission_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("permissions.id", ondelete="CASCADE"),
        nullable=False,
    )
    principal_type: Mapped[str] = mapped_column(String(32), nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
    )
    role_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("roles.id", ondelete="CASCADE"),
        nullable=True,
    )
    department_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("departments.id", ondelete="CASCADE"),
        nullable=True,
    )
    resource_type: Mapped[str] = mapped_column(String(32), nullable=False)
    knowledge_base_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"),
        nullable=False,
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=True,
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    permission = relationship("Permission", back_populates="resource_acl_grants")
    user = relationship("User")
    role = relationship("Role")
    department = relationship("Department")
    knowledge_base = relationship("KnowledgeBase")
    document = relationship("Document")
