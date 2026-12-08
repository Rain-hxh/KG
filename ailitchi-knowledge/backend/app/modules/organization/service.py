"""
模块名称：组织架构服务模块

职责：封装部门初始化和组织结构业务流程。

主要能力：
- 幂等获取或创建部门。

依赖：OrganizationRepository。

不负责内容：
- 不负责 RBAC 授权。
- 不负责知识库 ACL 或可见性计算。
- 不负责 OGX 调用、RAG、文件上传或数据库迁移。
"""

from __future__ import annotations

import uuid

from app.modules.organization.models import Department
from app.modules.organization.repository import OrganizationRepository


class OrganizationService:
    """组织架构业务边界。

    输入来自初始化或未来组织 API；输出为 Department 对象。
    本类不跨租户处理部门，也不直接维护用户权限。
    """

    def __init__(self, repository: OrganizationRepository) -> None:
        self.repository = repository

    async def get_or_create_department(
        self,
        tenant_id: uuid.UUID,
        name: str,
        parent_id: uuid.UUID | None = None,
        path: str = "/",
        sort_order: int = 0,
    ) -> Department:
        """幂等获取或创建部门。

        tenant_id 限定部门所属租户，name 和 parent_id 共同确定部门唯一性。
        返回已有或新建部门；数据库异常由仓储层传递。
        """

        department = await self.repository.get_department_by_name(tenant_id, name, parent_id)
        if department is not None:
            return department
        return await self.repository.create_department(
            tenant_id=tenant_id,
            name=name,
            parent_id=parent_id,
            path=path,
            sort_order=sort_order,
        )
