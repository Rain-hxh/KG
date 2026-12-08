"""
模块名称：权限仓储模块

职责：封装 RBAC 和资源 ACL grant 相关表的数据库访问。

主要能力：
- 查询和创建权限码、角色。
- 幂等维护角色权限、用户角色关系。
- 判断用户是否拥有指定权限码。
- 查询当前用户的检索 ACL principal 集合与授权文档范围。

依赖：AsyncSession、Permission、Role、RolePermission、UserRole、ResourceACLGrant ORM 模型。

不负责内容：
- 不负责构造 AuthorizedScope 领域对象。
- 不负责 API 当前用户解析。
- 不负责 OGX 调用、RAG、文件上传或数据库迁移。
"""

from __future__ import annotations

import uuid

from sqlalchemy import and_, false, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import User
from app.modules.knowledge.models import Document, KnowledgeBase
from app.modules.organization.models import Department, UserDepartment
from app.modules.permission.models import (
    Permission,
    ResourceACLGrant,
    Role,
    RolePermission,
    UserRole,
)


class PermissionRepository:
    """RBAC 数据持久化边界。

    输入为租户、用户、角色和权限码条件；输出为 ORM 对象或布尔判断。
    本类只关心权限码授权链路，不判断资源级可见性。
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def _cap_search_limit(limit: int) -> int:
        return max(0, min(limit, 20))

    async def get_permission_by_code(self, code: str) -> Permission | None:
        """按全局权限码查询权限。

        code 是权限唯一标识；返回匹配 Permission 或 None。
        """

        result = await self.session.execute(select(Permission).where(Permission.code == code))
        return result.scalar_one_or_none()

    async def create_permission(
        self,
        code: str,
        name: str,
        resource: str,
        action: str,
        description: str | None = None,
    ) -> Permission:
        """创建权限码。

        code/resource/action 描述权限范围；返回已 flush 的 Permission 对象。
        不会自动绑定到任何角色。
        """

        permission = Permission(
            code=code,
            name=name,
            resource=resource,
            action=action,
            description=description,
        )
        self.session.add(permission)
        await self.session.flush()
        return permission

    async def get_role_by_code(self, tenant_id: uuid.UUID, code: str) -> Role | None:
        """按租户和角色编码查询角色。"""

        result = await self.session.execute(
            select(Role).where(Role.tenant_id == tenant_id, Role.code == code)
        )
        return result.scalar_one_or_none()

    async def create_role(
        self,
        tenant_id: uuid.UUID,
        code: str,
        name: str,
        description: str | None = None,
        is_system: bool = False,
    ) -> Role:
        """创建租户内角色。

        tenant_id 限定角色归属；is_system 标记系统初始化角色。
        返回已 flush 的 Role 对象。
        """

        role = Role(
            tenant_id=tenant_id,
            code=code,
            name=name,
            description=description,
            is_system=is_system,
        )
        self.session.add(role)
        await self.session.flush()
        return role

    async def assign_permission_to_role(
        self,
        tenant_id: uuid.UUID,
        role_id: uuid.UUID,
        permission_id: uuid.UUID,
    ) -> RolePermission:
        """幂等授予角色权限。

        tenant_id 限定授权关系所属租户；role_id 和 permission_id 指向授权两端。
        已存在时返回原关系，否则创建新关系。
        """

        result = await self.session.execute(
            select(RolePermission).where(
                RolePermission.tenant_id == tenant_id,
                RolePermission.role_id == role_id,
                RolePermission.permission_id == permission_id,
            )
        )
        existing = result.scalar_one_or_none()
        if existing is not None:
            return existing

        link = RolePermission(
            tenant_id=tenant_id,
            role_id=role_id,
            permission_id=permission_id,
        )
        self.session.add(link)
        await self.session.flush()
        return link

    async def assign_role_to_user(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        role_id: uuid.UUID,
    ) -> UserRole:
        """幂等授予用户角色。

        tenant_id 限定授权关系所属租户；user_id 和 role_id 指向授权两端。
        已存在时返回原关系，否则创建新关系。
        """

        result = await self.session.execute(
            select(UserRole).where(
                UserRole.tenant_id == tenant_id,
                UserRole.user_id == user_id,
                UserRole.role_id == role_id,
            )
        )
        existing = result.scalar_one_or_none()
        if existing is not None:
            return existing

        link = UserRole(tenant_id=tenant_id, user_id=user_id, role_id=role_id)
        self.session.add(link)
        await self.session.flush()
        return link

    async def user_has_permission(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        code: str,
    ) -> bool:
        """判断用户在租户内是否拥有权限码。

        tenant_id 限定 RBAC 查询范围，user_id 是当前用户，code 是目标权限码。
        返回 True 表示存在 user_role -> role_permission -> permission 的授权链路。
        """

        result = await self.session.execute(
            select(Permission.id)
            .join(RolePermission, RolePermission.permission_id == Permission.id)
            .join(UserRole, UserRole.role_id == RolePermission.role_id)
            .where(
                UserRole.tenant_id == tenant_id,
                UserRole.user_id == user_id,
                RolePermission.tenant_id == tenant_id,
                Permission.code == code,
            )
            .limit(1)
        )
        return result.scalar_one_or_none() is not None

    async def get_active_user_id(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> uuid.UUID | None:
        """按租户确认当前用户仍存在且启用。

        tenant_id/current_user_id 均来自已认证上下文；返回匹配用户 ID 或 None。
        """

        result = await self.session.execute(
            select(User.id).where(
                User.tenant_id == tenant_id,
                User.id == user_id,
                User.is_active.is_(True),
            )
        )
        return result.scalar_one_or_none()

    async def get_active_user_principal(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> User | None:
        """按租户查询启用中的用户 principal。"""

        result = await self.session.execute(
            select(User).where(
                User.tenant_id == tenant_id,
                User.id == user_id,
                User.is_active.is_(True),
            )
        )
        return result.scalar_one_or_none()

    async def get_role_principal(
        self,
        tenant_id: uuid.UUID,
        role_id: uuid.UUID,
    ) -> Role | None:
        """按租户查询角色 principal。"""

        result = await self.session.execute(
            select(Role).where(
                Role.tenant_id == tenant_id,
                Role.id == role_id,
            )
        )
        return result.scalar_one_or_none()

    async def get_department_principal(
        self,
        tenant_id: uuid.UUID,
        department_id: uuid.UUID,
    ) -> Department | None:
        """按租户查询部门 principal。"""

        result = await self.session.execute(
            select(Department).where(
                Department.tenant_id == tenant_id,
                Department.id == department_id,
            )
        )
        return result.scalar_one_or_none()

    async def get_knowledge_base_id(
        self,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
    ) -> uuid.UUID | None:
        """按租户确认 KnowledgeBase 存在且未软删除。

        tenant_id 是权限解析的固定边界；返回匹配 KnowledgeBase ID 或 None。
        """

        result = await self.session.execute(
            select(KnowledgeBase.id).where(
                KnowledgeBase.tenant_id == tenant_id,
                KnowledgeBase.id == knowledge_base_id,
                KnowledgeBase.deleted_at.is_(None),
            )
        )
        return result.scalar_one_or_none()

    async def get_knowledge_base_owner_user_id(
        self,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
    ) -> uuid.UUID | None:
        """Return the owner of an existing current-tenant, non-deleted KnowledgeBase."""

        result = await self.session.execute(
            select(KnowledgeBase.owner_user_id).where(
                KnowledgeBase.tenant_id == tenant_id,
                KnowledgeBase.id == knowledge_base_id,
                KnowledgeBase.deleted_at.is_(None),
            )
        )
        return result.scalar_one_or_none()

    async def list_user_role_ids(self, tenant_id: uuid.UUID, user_id: uuid.UUID) -> set[uuid.UUID]:
        """列出当前租户内用户拥有的角色 ID 集合。

        通过 roles 再次校验 role.tenant_id，避免跨租户角色关系污染权限解析。
        """

        result = await self.session.execute(
            select(Role.id)
            .join(UserRole, UserRole.role_id == Role.id)
            .where(
                UserRole.tenant_id == tenant_id,
                UserRole.user_id == user_id,
                Role.tenant_id == tenant_id,
            )
        )
        return set(result.scalars().all())

    async def list_user_department_ids(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> set[uuid.UUID]:
        """列出当前租户内用户所属部门 ID 集合。

        项目当前模型支持用户和部门多对多，因此返回 set 而不是单值。
        """

        result = await self.session.execute(
            select(Department.id)
            .join(UserDepartment, UserDepartment.department_id == Department.id)
            .where(
                UserDepartment.tenant_id == tenant_id,
                UserDepartment.user_id == user_id,
                Department.tenant_id == tenant_id,
            )
        )
        return set(result.scalars().all())

    async def list_resource_acl_grants(
        self,
        *,
        tenant_id: uuid.UUID,
        permission_id: uuid.UUID,
        resource_type: str,
        knowledge_base_id: uuid.UUID,
        document_id: uuid.UUID | None,
        enabled: bool | None = None,
    ) -> list[ResourceACLGrant]:
        """按 tenant/resource 条件列出 grant，可选按 enabled 过滤。"""

        stmt = select(ResourceACLGrant).where(
            ResourceACLGrant.tenant_id == tenant_id,
            ResourceACLGrant.permission_id == permission_id,
            ResourceACLGrant.resource_type == resource_type,
            ResourceACLGrant.knowledge_base_id == knowledge_base_id,
            ResourceACLGrant.document_id == document_id,
        )
        if enabled is not None:
            stmt = stmt.where(ResourceACLGrant.enabled.is_(enabled))

        result = await self.session.execute(
            stmt.order_by(ResourceACLGrant.created_at.asc(), ResourceACLGrant.id.asc())
        )
        return list(result.scalars().all())

    async def get_resource_acl_grant(
        self,
        *,
        tenant_id: uuid.UUID,
        permission_id: uuid.UUID,
        principal_type: str,
        resource_type: str,
        knowledge_base_id: uuid.UUID,
        document_id: uuid.UUID | None,
        user_id: uuid.UUID | None = None,
        role_id: uuid.UUID | None = None,
        department_id: uuid.UUID | None = None,
    ) -> ResourceACLGrant | None:
        """按 tenant/resource/principal 精确条件查询单条 grant。"""

        result = await self.session.execute(
            self._resource_acl_grant_select(
                tenant_id=tenant_id,
                permission_id=permission_id,
                principal_type=principal_type,
                resource_type=resource_type,
                knowledge_base_id=knowledge_base_id,
                document_id=document_id,
                user_id=user_id,
                role_id=role_id,
                department_id=department_id,
            ).limit(1)
        )
        return result.scalar_one_or_none()

    async def get_resource_acl_grant_by_id(
        self,
        *,
        tenant_id: uuid.UUID,
        grant_id: uuid.UUID,
    ) -> ResourceACLGrant | None:
        """按租户和 grant ID 查询 grant。"""

        result = await self.session.execute(
            select(ResourceACLGrant).where(
                ResourceACLGrant.tenant_id == tenant_id,
                ResourceACLGrant.id == grant_id,
            )
        )
        return result.scalar_one_or_none()

    async def create_resource_acl_grant(
        self,
        *,
        tenant_id: uuid.UUID,
        permission_id: uuid.UUID,
        principal_type: str,
        resource_type: str,
        knowledge_base_id: uuid.UUID,
        document_id: uuid.UUID | None,
        user_id: uuid.UUID | None = None,
        role_id: uuid.UUID | None = None,
        department_id: uuid.UUID | None = None,
        enabled: bool = True,
    ) -> ResourceACLGrant:
        """创建并 flush 资源 ACL grant。"""

        grant = ResourceACLGrant(
            tenant_id=tenant_id,
            permission_id=permission_id,
            principal_type=principal_type,
            user_id=user_id,
            role_id=role_id,
            department_id=department_id,
            resource_type=resource_type,
            knowledge_base_id=knowledge_base_id,
            document_id=document_id,
            enabled=enabled,
        )
        self.session.add(grant)
        await self.session.flush()
        return grant

    async def set_resource_acl_grant_enabled(
        self,
        grant: ResourceACLGrant,
        enabled: bool,
    ) -> ResourceACLGrant:
        """更新 grant 启用状态并 flush。"""

        grant.enabled = enabled
        await self.session.flush()
        return grant

    async def search_active_users(
        self,
        tenant_id: uuid.UUID,
        q: str | None = None,
        limit: int = 20,
    ) -> list[User]:
        """搜索当前租户启用用户。"""

        stmt = (
            select(User)
            .where(
                User.tenant_id == tenant_id,
                User.is_active.is_(True),
            )
            .order_by(User.display_name.asc(), User.id.asc())
            .limit(self._cap_search_limit(limit))
        )
        if q:
            pattern = f"%{q}%"
            stmt = stmt.where(
                or_(
                    User.display_name.ilike(pattern),
                    User.email.ilike(pattern),
                )
            )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def search_roles(
        self,
        tenant_id: uuid.UUID,
        q: str | None = None,
        limit: int = 20,
    ) -> list[Role]:
        """搜索当前租户角色。"""

        stmt = (
            select(Role)
            .where(Role.tenant_id == tenant_id)
            .order_by(Role.name.asc(), Role.id.asc())
            .limit(self._cap_search_limit(limit))
        )
        if q:
            pattern = f"%{q}%"
            stmt = stmt.where(or_(Role.name.ilike(pattern), Role.code.ilike(pattern)))
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def search_departments(
        self,
        tenant_id: uuid.UUID,
        q: str | None = None,
        limit: int = 20,
    ) -> list[Department]:
        """搜索当前租户部门。"""

        stmt = (
            select(Department)
            .where(Department.tenant_id == tenant_id)
            .order_by(Department.name.asc(), Department.id.asc())
            .limit(self._cap_search_limit(limit))
        )
        if q:
            pattern = f"%{q}%"
            stmt = stmt.where(Department.name.ilike(pattern))
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def has_knowledge_base_retrieve_grant(
        self,
        *,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        user_id: uuid.UUID,
        role_ids: set[uuid.UUID],
        department_ids: set[uuid.UUID],
    ) -> bool:
        """判断当前 principal 集合是否拥有 KB 级 retrieve grant。

        Grant、Permission、KnowledgeBase 均在当前 tenant 内解析；命中表示当前 KB
        全部未删除文档可被检索，但不会跨 KB 扩展。
        """

        result = await self.session.execute(
            select(ResourceACLGrant.id)
            .join(Permission, Permission.id == ResourceACLGrant.permission_id)
            .join(KnowledgeBase, KnowledgeBase.id == ResourceACLGrant.knowledge_base_id)
            .where(
                ResourceACLGrant.tenant_id == tenant_id,
                ResourceACLGrant.enabled.is_(True),
                ResourceACLGrant.resource_type == "knowledge_base",
                ResourceACLGrant.knowledge_base_id == knowledge_base_id,
                ResourceACLGrant.document_id.is_(None),
                KnowledgeBase.tenant_id == tenant_id,
                KnowledgeBase.deleted_at.is_(None),
                Permission.code == "knowledge_base:retrieve",
                self._principal_filter(user_id, role_ids, department_ids),
            )
            .limit(1)
        )
        return result.scalar_one_or_none() is not None

    async def list_document_retrieve_grant_ids(
        self,
        *,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        user_id: uuid.UUID,
        role_ids: set[uuid.UUID],
        department_ids: set[uuid.UUID],
    ) -> set[uuid.UUID]:
        """列出当前 principal 集合拥有 retrieve grant 的 Document ID。

        结果只包含当前 tenant、当前 KnowledgeBase、未软删除且非 deleted 状态的文档。
        DocumentVersion 不参与授权查询，版本继承 Document 权限。
        """

        result = await self.session.execute(
            select(Document.id)
            .join(ResourceACLGrant, ResourceACLGrant.document_id == Document.id)
            .join(Permission, Permission.id == ResourceACLGrant.permission_id)
            .where(
                ResourceACLGrant.tenant_id == tenant_id,
                ResourceACLGrant.enabled.is_(True),
                ResourceACLGrant.resource_type == "document",
                ResourceACLGrant.knowledge_base_id == knowledge_base_id,
                Document.tenant_id == tenant_id,
                Document.knowledge_base_id == knowledge_base_id,
                Document.deleted_at.is_(None),
                Document.status != "deleted",
                Permission.code == "document:retrieve",
                self._principal_filter(user_id, role_ids, department_ids),
            )
        )
        return set(result.scalars().all())

    def _principal_filter(
        self,
        user_id: uuid.UUID,
        role_ids: set[uuid.UUID],
        department_ids: set[uuid.UUID],
    ):
        """构造 USER、ROLE、DEPARTMENT grant 的 OR 查询条件。

        role_ids/department_ids 均来自当前 tenant 的 membership 查询，空集合不会匹配任何
        ROLE/DEPARTMENT grant。
        """

        return or_(
            and_(
                ResourceACLGrant.principal_type == "USER",
                ResourceACLGrant.user_id == user_id,
            ),
            and_(
                ResourceACLGrant.principal_type == "ROLE",
                ResourceACLGrant.role_id.in_(role_ids) if role_ids else false(),
            ),
            and_(
                ResourceACLGrant.principal_type == "DEPARTMENT",
                ResourceACLGrant.department_id.in_(department_ids) if department_ids else false(),
            ),
        )

    def _resource_acl_grant_select(
        self,
        *,
        tenant_id: uuid.UUID,
        permission_id: uuid.UUID,
        principal_type: str,
        resource_type: str,
        knowledge_base_id: uuid.UUID,
        document_id: uuid.UUID | None,
        user_id: uuid.UUID | None = None,
        role_id: uuid.UUID | None = None,
        department_id: uuid.UUID | None = None,
    ):
        """构造带 tenant/resource/principal 边界的 grant 查询。"""

        principal_filters = {
            "USER": and_(
                ResourceACLGrant.user_id == user_id,
                ResourceACLGrant.role_id.is_(None),
                ResourceACLGrant.department_id.is_(None),
                role_id is None,
                department_id is None,
            ),
            "ROLE": and_(
                ResourceACLGrant.user_id.is_(None),
                ResourceACLGrant.role_id == role_id,
                ResourceACLGrant.department_id.is_(None),
                user_id is None,
                department_id is None,
            ),
            "DEPARTMENT": and_(
                ResourceACLGrant.user_id.is_(None),
                ResourceACLGrant.role_id.is_(None),
                ResourceACLGrant.department_id == department_id,
                user_id is None,
                role_id is None,
            ),
        }
        return select(ResourceACLGrant).where(
            ResourceACLGrant.tenant_id == tenant_id,
            ResourceACLGrant.permission_id == permission_id,
            ResourceACLGrant.principal_type == principal_type,
            ResourceACLGrant.resource_type == resource_type,
            ResourceACLGrant.knowledge_base_id == knowledge_base_id,
            ResourceACLGrant.document_id == document_id,
            principal_filters[principal_type],
        )
