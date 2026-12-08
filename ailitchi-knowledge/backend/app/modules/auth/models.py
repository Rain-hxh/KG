"""
模块名称：认证用户数据模型模块

职责：声明用户身份表的 SQLAlchemy ORM 模型。

主要能力：
- 保存租户内用户账号、密码哈希和启用状态。
- 维护用户与租户、部门、角色之间的关系入口。

依赖：SQLAlchemy ORM、公共 BaseModel、租户和权限模块的关系声明。

不负责内容：
- 不负责用户登录流程。
- 不负责 RBAC 权限判断。
- 不负责 OGX 调用、RAG、文件上传或数据库迁移。
"""

from __future__ import annotations

import uuid

from sqlalchemy import Boolean, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import BaseModel


class User(BaseModel):
    """租户内用户账号模型。

    输入输出对应 users 表；业务层通过 tenant_id 保证用户隔离。
    本模型只描述数据结构和关系，不执行认证、授权或外部系统调用。
    """

    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("tenant_id", "email", name="uq_users_tenant_email"),
        Index("ix_users_tenant_id", "tenant_id"),
        Index("ix_users_tenant_email", "tenant_id", "email"),
        Index("ix_users_is_active", "is_active"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_superuser: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    tenant = relationship("Tenant", back_populates="users")
    department_links = relationship("UserDepartment", back_populates="user")
    role_links = relationship("UserRole", back_populates="user")
