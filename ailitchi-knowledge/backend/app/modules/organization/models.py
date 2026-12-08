"""
模块名称：组织架构数据模型模块

职责：声明部门与用户部门关系的 SQLAlchemy ORM 模型。

主要能力：
- 保存租户内部门树。
- 保存用户和部门的多对多归属关系。

依赖：SQLAlchemy ORM、公共 BaseModel、用户和租户模型关系。

不负责内容：
- 不负责 RBAC 角色授权。
- 不负责知识库部门共享策略。
- 不负责 OGX 调用、RAG、文件上传或数据库迁移。
"""

from __future__ import annotations

import uuid

from sqlalchemy import ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import BaseModel


class Department(BaseModel):
    """租户内部门模型。

    输入输出对应 departments 表；tenant_id 限定部门树归属。
    path 用于保留层级路径，不在模型层计算复杂组织规则。
    """

    __tablename__ = "departments"
    __table_args__ = (
        UniqueConstraint("tenant_id", "parent_id", "name", name="uq_departments_tenant_parent_name"),
        Index("ix_departments_tenant_id", "tenant_id"),
        Index("ix_departments_parent_id", "parent_id"),
        Index("ix_departments_tenant_path", "tenant_id", "path"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("departments.id", ondelete="SET NULL"),
        nullable=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    path: Mapped[str] = mapped_column(String(1024), nullable=False, default="/")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    tenant = relationship("Tenant", back_populates="departments")
    parent = relationship("Department", remote_side="Department.id", back_populates="children")
    children = relationship("Department", back_populates="parent")
    user_links = relationship("UserDepartment", back_populates="department")


class UserDepartment(BaseModel):
    """用户与部门的归属关系模型。

    输入输出对应 user_departments 表；tenant_id 保证成员关系不跨租户。
    本模型不表达角色权限，也不决定知识库可见性。
    """

    __tablename__ = "user_departments"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "user_id",
            "department_id",
            name="uq_user_departments_tenant_user_department",
        ),
        Index("ix_user_departments_tenant_id", "tenant_id"),
        Index("ix_user_departments_user_id", "user_id"),
        Index("ix_user_departments_department_id", "department_id"),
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
    department_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("departments.id", ondelete="CASCADE"),
        nullable=False,
    )

    user = relationship("User", back_populates="department_links")
    department = relationship("Department", back_populates="user_links")
