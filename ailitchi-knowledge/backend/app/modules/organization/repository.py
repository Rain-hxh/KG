"""
模块名称：组织架构仓储模块

职责：封装部门和用户部门关系的数据库访问。

主要能力：
- 查询和创建租户内部门。
- 幂等维护用户与部门的归属关系。

依赖：AsyncSession、Department、UserDepartment ORM 模型。

不负责内容：
- 不负责部门权限策略。
- 不负责 RBAC 角色绑定。
- 不负责 OGX 调用、RAG、文件上传或数据库迁移。
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.organization.models import Department, UserDepartment


class OrganizationRepository:
    """组织架构数据持久化边界。

    输入为 tenant_id、department_id、user_id 等组织字段；输出为部门或成员关系对象。
    所有查询都以 tenant_id 为边界，不处理权限语义。
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_department(self, tenant_id: uuid.UUID, department_id: uuid.UUID) -> Department | None:
        """按租户和部门 ID 查询部门。

        返回匹配部门或 None；不会跨租户查询。
        """

        result = await self.session.execute(
            select(Department).where(
                Department.tenant_id == tenant_id,
                Department.id == department_id,
            )
        )
        return result.scalar_one_or_none()

    async def get_department_by_name(
        self,
        tenant_id: uuid.UUID,
        name: str,
        parent_id: uuid.UUID | None = None,
    ) -> Department | None:
        """按租户、父部门和名称查询部门。

        parent_id 为 None 表示根级部门；返回匹配部门或 None。
        """

        result = await self.session.execute(
            select(Department).where(
                Department.tenant_id == tenant_id,
                Department.parent_id == parent_id,
                Department.name == name,
            )
        )
        return result.scalar_one_or_none()

    async def create_department(
        self,
        tenant_id: uuid.UUID,
        name: str,
        parent_id: uuid.UUID | None = None,
        path: str = "/",
        sort_order: int = 0,
    ) -> Department:
        """创建部门。

        tenant_id 限定部门所属租户；path/sort_order 保留给组织树展示。
        返回已 flush 的 Department 对象。
        """

        department = Department(
            tenant_id=tenant_id,
            name=name,
            parent_id=parent_id,
            path=path,
            sort_order=sort_order,
        )
        self.session.add(department)
        await self.session.flush()
        return department

    async def add_user_to_department(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        department_id: uuid.UUID,
    ) -> UserDepartment:
        """幂等添加用户到部门。

        tenant_id、user_id、department_id 共同确定成员关系。
        已存在时返回原关系；否则创建新关系并 flush。
        """

        result = await self.session.execute(
            select(UserDepartment).where(
                UserDepartment.tenant_id == tenant_id,
                UserDepartment.user_id == user_id,
                UserDepartment.department_id == department_id,
            )
        )
        existing = result.scalar_one_or_none()
        if existing is not None:
            return existing

        link = UserDepartment(tenant_id=tenant_id, user_id=user_id, department_id=department_id)
        self.session.add(link)
        await self.session.flush()
        return link
