"""
模块名称：认证服务模块

职责：封装用户认证、管理员初始化和访问令牌创建流程。

主要能力：
- 创建或复用默认管理员用户。
- 校验用户密码并返回认证结果。
- 为已认证用户生成 access token。

依赖：UserRepository、核心安全工具。

不负责内容：
- 不负责 RBAC 权限判断。
- 不负责部门组织管理。
- 不负责 OGX 调用、RAG、文件上传或数据库迁移。
"""

from __future__ import annotations

import uuid

from app.core.security import create_access_token, hash_password, verify_password
from app.modules.auth.models import User
from app.modules.auth.repository import UserRepository
from app.modules.permission.repository import PermissionRepository
from app.modules.permission.service import USER, PermissionService


class DuplicateUserEmailError(ValueError):
    """Raised when a tenant already has a user with the requested email."""


class UserSystemRoleMissingError(RuntimeError):
    """Raised when the tenant USER system role has not been seeded."""


class UserManagementForbiddenError(PermissionError):
    """Raised when the current user cannot perform a user-management action."""


class UserNotFoundError(ValueError):
    """Raised when a tenant-scoped target user does not exist."""


class CannotDeleteCurrentUserError(ValueError):
    """Raised when a user attempts to delete their own account."""


class CannotDeleteSuperuserError(ValueError):
    """Raised when deletion targets a superuser account."""


class AuthService:
    """认证和用户身份业务边界。

    输入来自登录或初始化流程；输出为 User 对象或 access token。
    本类不直接访问数据库表，也不决定用户拥有哪些权限。
    """

    def __init__(self, user_repository: UserRepository) -> None:
        self.user_repository = user_repository

    @staticmethod
    def hash_password(password: str) -> str:
        """生成密码哈希，供创建用户时保存。"""

        return hash_password(password)

    @staticmethod
    def verify_password(password: str, password_hash: str) -> bool:
        """校验明文密码与数据库哈希是否匹配。"""

        return verify_password(password, password_hash)

    async def get_or_create_admin_user(
        self,
        tenant_id: uuid.UUID,
        email: str,
        password: str,
        display_name: str,
    ) -> User:
        """获取或创建默认管理员。

        tenant_id 限定管理员所属租户；email 用于幂等查询。
        返回已有或新建管理员；不会分配角色，角色绑定由权限服务完成。
        """

        user = await self.user_repository.get_by_email(tenant_id, email)
        if user is not None:
            return user
        return await self.user_repository.create(
            tenant_id=tenant_id,
            email=email,
            display_name=display_name,
            hashed_password=self.hash_password(password),
            is_active=True,
            is_superuser=True,
        )

    async def authenticate_user(
        self,
        tenant_id: uuid.UUID,
        email: str,
        password: str,
    ) -> User | None:
        """认证租户内用户。

        tenant_id 限定登录范围，email/password 是用户凭据。
        返回有效用户；用户不存在、停用或密码错误时返回 None。
        """

        user = await self.user_repository.get_by_email(tenant_id, email)
        if user is None or not user.is_active:
            return None
        if not self.verify_password(password, user.hashed_password):
            return None
        return user

    def create_user_access_token(self, user: User) -> str:
        """为用户创建包含 user_id 与 tenant_id 的访问令牌。"""

        return create_access_token(subject=user.id, tenant_id=user.tenant_id)


class UserManagementService:
    """内网用户管理业务边界。"""

    def __init__(
        self,
        *,
        user_repository: UserRepository,
        permission_repository: PermissionRepository,
        auth_service: AuthService,
        permission_service: PermissionService,
    ) -> None:
        self.user_repository = user_repository
        self.permission_repository = permission_repository
        self.auth_service = auth_service
        self.permission_service = permission_service

    async def create_employee_user(
        self,
        *,
        tenant_id: uuid.UUID,
        email: str,
        display_name: str,
        initial_password: str,
    ) -> User:
        """创建当前租户员工账号，并自动绑定 USER 系统角色。"""

        normalized_email = email.strip().lower()
        existing = await self.user_repository.get_by_email(tenant_id, normalized_email)
        if existing is not None:
            raise DuplicateUserEmailError("user email already exists")

        user = await self.user_repository.create(
            tenant_id=tenant_id,
            email=normalized_email,
            display_name=display_name,
            hashed_password=self.auth_service.hash_password(initial_password),
            is_active=True,
            is_superuser=False,
        )
        user_role = await self.permission_repository.get_role_by_code(tenant_id, USER)
        if user_role is None:
            raise UserSystemRoleMissingError("tenant USER role is not seeded")

        await self.permission_service.assign_role_to_user(
            tenant_id=tenant_id,
            user_id=user.id,
            role_id=user_role.id,
        )
        return user

    async def list_users(self, *, tenant_id: uuid.UUID, q: str | None = None) -> list[User]:
        """列出当前租户用户，可按 email/display_name 搜索。"""

        return await self.user_repository.list_by_tenant(tenant_id, q=q)

    async def delete_user(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        target_user_id: uuid.UUID,
    ) -> None:
        """Hard-delete one non-superuser employee account and its account bindings."""

        current_user = await self.user_repository.get(tenant_id, current_user_id)
        if current_user is None or not current_user.is_superuser:
            raise UserManagementForbiddenError("current user is not a superuser")

        if target_user_id == current_user_id:
            raise CannotDeleteCurrentUserError("cannot delete current user")

        target_user = await self.user_repository.get(tenant_id, target_user_id)
        if target_user is None:
            raise UserNotFoundError("user not found")
        if target_user.is_superuser:
            raise CannotDeleteSuperuserError("cannot delete superuser")

        await self.user_repository.delete_user_acl_grants(tenant_id, target_user_id)
        await self.user_repository.delete_user_role_bindings(tenant_id, target_user_id)
        await self.user_repository.delete_user_department_memberships(tenant_id, target_user_id)
        await self.user_repository.delete(target_user)
