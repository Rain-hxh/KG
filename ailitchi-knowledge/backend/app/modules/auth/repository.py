"""
模块名称：认证用户仓储模块

职责：封装 users 表的数据库访问。

主要能力：
- 按租户和用户 ID 查询用户。
- 按租户和邮箱查询用户。
- 创建用户并列出租户内用户。

依赖：AsyncSession、User ORM 模型。

不负责内容：
- 不负责密码校验或 token 生成。
- 不负责 RBAC 权限判断。
- 不负责 OGX 调用、RAG、文件上传或数据库迁移。
"""

from __future__ import annotations

import uuid

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import User
from app.modules.organization.models import UserDepartment
from app.modules.permission.models import ResourceACLGrant, UserRole


class UserRepository:
    """用户数据持久化边界。

    输入为 tenant_id、user_id、email 等查询条件；输出为 User ORM 对象。
    所有查询都保持租户作用域，不承担认证业务或权限判断。
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, tenant_id: uuid.UUID, user_id: uuid.UUID) -> User | None:
        """按租户和用户 ID 查询用户。

        tenant_id 限定查询范围，user_id 是目标用户。
        返回匹配用户或 None；不会跨租户查找。
        """

        result = await self.session.execute(
            select(User).where(User.tenant_id == tenant_id, User.id == user_id)
        )
        return result.scalar_one_or_none()

    async def get_by_email(self, tenant_id: uuid.UUID, email: str) -> User | None:
        """按租户和邮箱查询用户。

        email 会规范化为小写；返回匹配用户或 None。
        """

        result = await self.session.execute(
            select(User).where(User.tenant_id == tenant_id, User.email == email.lower())
        )
        return result.scalar_one_or_none()

    async def create(
        self,
        tenant_id: uuid.UUID,
        email: str,
        display_name: str,
        hashed_password: str,
        is_active: bool = True,
        is_superuser: bool = False,
    ) -> User:
        """创建用户记录。

        输入为租户、邮箱、展示名和已哈希密码；返回已 flush 的 User 对象。
        本方法不校验密码强度，也不分配角色。
        """

        user = User(
            tenant_id=tenant_id,
            email=email.lower(),
            display_name=display_name,
            hashed_password=hashed_password,
            is_active=is_active,
            is_superuser=is_superuser,
        )
        self.session.add(user)
        await self.session.flush()
        return user

    async def list_by_tenant(self, tenant_id: uuid.UUID, q: str | None = None) -> list[User]:
        """列出租户内用户。

        tenant_id 是唯一查询范围；返回该租户下全部用户。
        """

        stmt = select(User).where(User.tenant_id == tenant_id)
        if q:
            pattern = f"%{q.strip().lower()}%"
            stmt = stmt.where(
                or_(
                    User.email.ilike(pattern),
                    User.display_name.ilike(pattern),
                )
            )
        result = await self.session.execute(stmt.order_by(User.created_at.desc(), User.id.asc()))
        return list(result.scalars().all())

    async def disable(self, tenant_id: uuid.UUID, user_id: uuid.UUID) -> User | None:
        """Soft-delete an employee account by disabling login access."""

        user = await self.get(tenant_id, user_id)
        if user is None:
            return None
        user.is_active = False
        await self.session.flush()
        return user

    async def delete_user_acl_grants(self, tenant_id: uuid.UUID, user_id: uuid.UUID) -> None:
        """Delete USER principal ACL grants for one tenant user."""

        await self.session.execute(
            delete(ResourceACLGrant).where(
                ResourceACLGrant.tenant_id == tenant_id,
                ResourceACLGrant.principal_type == "USER",
                ResourceACLGrant.user_id == user_id,
            )
        )

    async def delete_user_role_bindings(self, tenant_id: uuid.UUID, user_id: uuid.UUID) -> None:
        """Delete role memberships for one tenant user."""

        await self.session.execute(
            delete(UserRole).where(
                UserRole.tenant_id == tenant_id,
                UserRole.user_id == user_id,
            )
        )

    async def delete_user_department_memberships(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> None:
        """Delete department memberships for one tenant user."""

        await self.session.execute(
            delete(UserDepartment).where(
                UserDepartment.tenant_id == tenant_id,
                UserDepartment.user_id == user_id,
            )
        )

    async def delete(self, user: User) -> None:
        """Hard-delete a user row."""

        await self.session.delete(user)
        await self.session.flush()

