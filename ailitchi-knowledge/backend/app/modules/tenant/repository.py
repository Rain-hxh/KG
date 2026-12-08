"""
模块名称：租户仓储模块

职责：封装 tenants 表的数据库访问。

主要能力：
- 按 ID 或 slug 查询租户。
- 创建租户记录。

依赖：AsyncSession、Tenant ORM 模型。

不负责内容：
- 不负责用户初始化。
- 不负责 RBAC 角色分配。
- 不负责 OGX 调用、RAG、文件上传或数据库迁移。
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.tenant.models import Tenant


class TenantRepository:
    """租户数据持久化边界。

    输入为 tenant_id、slug 或创建字段；输出为 Tenant ORM 对象。
    本类只访问租户表，不处理用户、角色或外部系统。
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, tenant_id: uuid.UUID) -> Tenant | None:
        """按租户 ID 查询租户，返回匹配对象或 None。"""

        return await self.session.get(Tenant, tenant_id)

    async def get_by_slug(self, slug: str) -> Tenant | None:
        """按唯一 slug 查询租户，返回匹配对象或 None。"""

        result = await self.session.execute(select(Tenant).where(Tenant.slug == slug))
        return result.scalar_one_or_none()

    async def create(self, name: str, slug: str, status: str = "active") -> Tenant:
        """创建租户。

        name/slug/status 是租户基础字段；返回已 flush 的 Tenant 对象。
        不创建默认用户或角色。
        """

        tenant = Tenant(name=name, slug=slug, status=status)
        self.session.add(tenant)
        await self.session.flush()
        return tenant
