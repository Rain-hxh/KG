"""
模块名称：租户数据模型模块

职责：声明企业租户表的 SQLAlchemy ORM 模型。

主要能力：
- 保存租户名称、唯一 slug 和状态。
- 提供用户、部门、角色的租户级关系入口。

依赖：SQLAlchemy ORM、公共 BaseModel。

不负责内容：
- 不负责用户认证。
- 不负责权限判断。
- 不负责 OGX 调用、RAG、文件上传或数据库迁移。
"""

from __future__ import annotations

from sqlalchemy import Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import BaseModel


class Tenant(BaseModel):
    """企业租户模型。

    输入输出对应 tenants 表；租户是所有企业对象隔离的根边界。
    本模型不处理租户创建策略或跨租户访问控制。
    """

    __tablename__ = "tenants"
    __table_args__ = (
        UniqueConstraint("slug", name="uq_tenants_slug"),
        Index("ix_tenants_status", "status"),
    )

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")

    users = relationship("User", back_populates="tenant")
    departments = relationship("Department", back_populates="tenant")
    roles = relationship("Role", back_populates="tenant")
