"""
模块名称：租户服务模块

职责：封装租户初始化相关业务流程。

主要能力：
- 幂等获取或创建默认租户。

依赖：TenantRepository。

不负责内容：
- 不负责创建管理员用户。
- 不负责角色或权限初始化。
- 不负责 OGX 调用、RAG、文件上传或数据库迁移。
"""

from __future__ import annotations

from app.modules.tenant.models import Tenant
from app.modules.tenant.repository import TenantRepository


class TenantService:
    """租户业务边界。

    输入来自初始化脚本或未来租户 API；输出为 Tenant 对象。
    本类不跨租户查询，也不处理身份和权限数据。
    """

    def __init__(self, repository: TenantRepository) -> None:
        self.repository = repository

    async def get_or_create_default_tenant(self, name: str, slug: str) -> Tenant:
        """幂等获取或创建默认租户。

        name 和 slug 来自配置；slug 已存在时返回原租户。
        新建时默认状态为 active；异常由数据库唯一约束或仓储层冒出。
        """

        tenant = await self.repository.get_by_slug(slug)
        if tenant is not None:
            return tenant
        return await self.repository.create(name=name, slug=slug, status="active")
