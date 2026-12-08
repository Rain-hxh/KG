"""
模块名称：权限服务模块

职责：封装 RBAC 权限种子、系统角色初始化、用户权限判断和 retrieval scope 解析。

主要能力：
- 幂等创建基础权限码。
- 幂等创建系统角色并绑定权限。
- 为用户分配角色并判断用户权限。
- 根据 USER、ROLE、DEPARTMENT 的资源 ACL grant 解析 AuthorizedScope。

依赖：PermissionRepository。

不负责内容：
- 不负责将 AuthorizedScope 编译为 OGX filter。
- 不负责 API token 解析。
- 不负责 OGX 调用、RAG、文件上传或数据库迁移。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from time import perf_counter

from app.modules.permission.models import Permission, Role
from app.modules.permission.repository import PermissionRepository

SUPER_ADMIN = "SUPER_ADMIN"
TENANT_ADMIN = "TENANT_ADMIN"
DEPARTMENT_ADMIN = "DEPARTMENT_ADMIN"
USER = "USER"
RETRIEVE_ACTION = "retrieve"
KNOWLEDGE_BASE_RETRIEVE_PERMISSION_CODE = "knowledge_base:retrieve"
DOCUMENT_RETRIEVE_PERMISSION_CODE = "document:retrieve"


def _trace(request_id: str, message: str) -> None:
    print(f"[RAG TRACE][{request_id}] {message}", flush=True)


@dataclass(frozen=True)
class PermissionSeed:
    """权限种子定义。

    输入用于初始化权限表；输出由 PermissionService 转换为 Permission ORM 对象。
    不包含租户信息，因为权限码是全局定义。
    """

    code: str
    name: str
    resource: str
    action: str
    description: str | None = None


@dataclass(frozen=True)
class RoleSeed:
    """系统角色种子定义。

    permission_codes 描述该角色默认拥有的权限范围。
    不用于表达资源级 ACL 或部门范围。
    """

    code: str
    name: str
    description: str
    permission_codes: tuple[str, ...]


@dataclass(frozen=True)
class AuthorizedScope:
    """当前用户在单个 KnowledgeBase 内的检索授权范围。

    tenant_id/current_user_id 均来自 Ailitchi 已认证上下文；document_ids 是 PostgreSQL
    权限事实源解析出的 Document UUID 集合，不来自客户端或 OGX attributes。
    """

    tenant_id: uuid.UUID
    knowledge_base_id: uuid.UUID
    action: str
    all_documents: bool = False
    document_ids: frozenset[uuid.UUID] = frozenset()

    @property
    def is_empty(self) -> bool:
        """判断当前 scope 是否不允许检索任何 Document。"""

        return not self.all_documents and not self.document_ids


# 平台级权限范围清单；新增 API 权限时应先在这里声明，再绑定到系统角色。
BASE_PERMISSION_SEEDS: tuple[PermissionSeed, ...] = (
    PermissionSeed("tenant:read", "Read tenant", "tenant", "read"),
    PermissionSeed("user:read", "Read users", "user", "read"),
    PermissionSeed("user:create", "Create users", "user", "create"),
    PermissionSeed("user:update", "Update users", "user", "update"),
    PermissionSeed("user:disable", "Disable users", "user", "disable"),
    PermissionSeed("department:read", "Read departments", "department", "read"),
    PermissionSeed("department:create", "Create departments", "department", "create"),
    PermissionSeed("department:update", "Update departments", "department", "update"),
    PermissionSeed("department:delete", "Delete departments", "department", "delete"),
    PermissionSeed("role:read", "Read roles", "role", "read"),
    PermissionSeed("role:create", "Create roles", "role", "create"),
    PermissionSeed("role:update", "Update roles", "role", "update"),
    PermissionSeed("role:delete", "Delete roles", "role", "delete"),
    PermissionSeed("permission:read", "Read permissions", "permission", "read"),
    PermissionSeed("knowledge_base:create", "Create knowledge bases", "knowledge_base", "create"),
    PermissionSeed("knowledge_base:read", "Read knowledge bases", "knowledge_base", "read"),
    PermissionSeed(
        KNOWLEDGE_BASE_RETRIEVE_PERMISSION_CODE,
        "Retrieve knowledge base documents",
        "knowledge_base",
        RETRIEVE_ACTION,
    ),
    PermissionSeed(
        "knowledge_base:manage_acl",
        "Manage knowledge base ACL",
        "knowledge_base",
        "manage_acl",
    ),
    PermissionSeed("knowledge_base:update", "Update knowledge bases", "knowledge_base", "update"),
    PermissionSeed("knowledge_base:delete", "Delete knowledge bases", "knowledge_base", "delete"),
    PermissionSeed("document:create", "Create documents", "document", "create"),
    PermissionSeed("document:read", "Read documents", "document", "read"),
    PermissionSeed(
        DOCUMENT_RETRIEVE_PERMISSION_CODE,
        "Retrieve document",
        "document",
        RETRIEVE_ACTION,
    ),
    PermissionSeed("document:update", "Update documents", "document", "update"),
    PermissionSeed("document:delete", "Delete documents", "document", "delete"),
    PermissionSeed(
        "document_version:create",
        "Create document versions",
        "document_version",
        "create",
    ),
    PermissionSeed("document_version:read", "Read document versions", "document_version", "read"),
    PermissionSeed(
        "document_version:upload",
        "Upload document version files",
        "document_version",
        "upload",
    ),
    PermissionSeed(
        "document_version:activate",
        "Activate document versions",
        "document_version",
        "activate",
    ),
)

# 系统管理员和租户管理员的权限范围，来自基础权限清单的完整集合。
ALL_PERMISSION_CODES = tuple(seed.code for seed in BASE_PERMISSION_SEEDS)
TENANT_ADMIN_PERMISSION_CODES = ALL_PERMISSION_CODES

# 部门管理员权限范围，V1 仅覆盖用户读取和部门维护。
DEPARTMENT_ADMIN_PERMISSION_CODES = (
    "user:read",
    "department:read",
    "department:create",
    "department:update",
)
USER_PERMISSION_CODES = ("tenant:read", "department:read")

# 系统角色初始化清单；角色权限来自上方权限范围变量。
SYSTEM_ROLE_SEEDS: tuple[RoleSeed, ...] = (
    RoleSeed(
        SUPER_ADMIN,
        "Super Admin",
        "Full platform administration role.",
        ALL_PERMISSION_CODES,
    ),
    RoleSeed(
        TENANT_ADMIN,
        "Tenant Admin",
        "Tenant administration role.",
        TENANT_ADMIN_PERMISSION_CODES,
    ),
    RoleSeed(
        DEPARTMENT_ADMIN,
        "Department Admin",
        "Department-scoped administration role.",
        DEPARTMENT_ADMIN_PERMISSION_CODES,
    ),
    RoleSeed(USER, "User", "Default end-user role.", USER_PERMISSION_CODES),
)


class PermissionService:
    """权限、RBAC 和 retrieval ACL resolution 业务边界。

    输入为权限种子、角色种子或当前用户权限查询；输出为 ORM 对象或布尔结果。
    Retrieval scope 只解析 PostgreSQL 权限事实源，不调用 OGX 或 RetrievalService。
    """

    def __init__(self, repository: PermissionRepository) -> None:
        self.repository = repository

    async def get_or_create_permission(self, seed: PermissionSeed) -> Permission:
        """幂等获取或创建权限码。

        seed 提供 code/name/resource/action；返回已有或新建 Permission。
        数据库唯一约束异常由仓储层传递。
        """

        permission = await self.repository.get_permission_by_code(seed.code)
        if permission is not None:
            return permission
        return await self.repository.create_permission(
            code=seed.code,
            name=seed.name,
            resource=seed.resource,
            action=seed.action,
            description=seed.description,
        )

    async def get_or_create_role(self, tenant_id: uuid.UUID, seed: RoleSeed) -> Role:
        """幂等获取或创建租户系统角色。

        tenant_id 限定角色归属；seed 提供角色编码和名称。
        返回已有或新建 Role。
        """

        role = await self.repository.get_role_by_code(tenant_id, seed.code)
        if role is not None:
            return role
        return await self.repository.create_role(
            tenant_id=tenant_id,
            code=seed.code,
            name=seed.name,
            description=seed.description,
            is_system=True,
        )

    async def ensure_base_permissions(self) -> dict[str, Permission]:
        """确保基础权限码存在。

        返回以权限 code 为 key 的 Permission 字典，供角色绑定使用。
        """

        permissions: dict[str, Permission] = {}
        for seed in BASE_PERMISSION_SEEDS:
            permission = await self.get_or_create_permission(seed)
            permissions[seed.code] = permission
        return permissions

    async def ensure_system_roles(
        self,
        tenant_id: uuid.UUID,
        permissions_by_code: dict[str, Permission],
    ) -> dict[str, Role]:
        """确保租户系统角色及其权限绑定存在。

        tenant_id 限定角色和绑定关系所属租户；permissions_by_code 来自基础权限初始化。
        返回以角色 code 为 key 的 Role 字典。
        """

        roles: dict[str, Role] = {}
        for seed in SYSTEM_ROLE_SEEDS:
            role = await self.get_or_create_role(tenant_id, seed)
            roles[seed.code] = role
            for permission_code in seed.permission_codes:
                await self.repository.assign_permission_to_role(
                    tenant_id=tenant_id,
                    role_id=role.id,
                    permission_id=permissions_by_code[permission_code].id,
                )
        return roles

    async def assign_role_to_user(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        role_id: uuid.UUID,
    ) -> None:
        """为用户分配角色。

        tenant_id 限定授权范围；user_id 和 role_id 指向授权两端。
        已存在关系由仓储层幂等处理。
        """

        await self.repository.assign_role_to_user(tenant_id, user_id, role_id)

    async def user_has_permission(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        code: str,
    ) -> bool:
        """判断用户是否拥有权限码。

        tenant_id 限定查询范围；code 是 API 或业务层要求的权限。
        返回 True/False；不判断资源 ACL。
        """

        return await self.repository.user_has_permission(tenant_id, user_id, code)

    async def resolve_retrieval_scope(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        request_id: str | None = None,
    ) -> AuthorizedScope:
        """解析当前用户在指定 KnowledgeBase 内的 Document retrieval 授权范围。

        tenant_id/current_user_id 来自 JWT 已认证上下文；knowledge_base_id 来自业务请求。
        状态流转：确认当前租户用户和 KB -> 收集 USER/ROLE/DEPARTMENT principal ->
        优先检查 KB 级 grant -> 汇总文档级 grant -> 构造 AuthorizedScope。
        查不到任何 grant 时返回 empty scope，实现 default deny。
        """

        trace_request_id = request_id or str(uuid.uuid4())
        acl_total_start = perf_counter()
        empty_scope = AuthorizedScope(
            tenant_id=tenant_id,
            knowledge_base_id=knowledge_base_id,
            action=RETRIEVE_ACTION,
            all_documents=False,
            document_ids=frozenset(),
        )
        active_user_start = perf_counter()
        active_user_id = await self.repository.get_active_user_id(
            tenant_id=tenant_id,
            user_id=current_user_id,
        )
        active_user_elapsed_ms = (perf_counter() - active_user_start) * 1000
        _trace(
            trace_request_id,
            f"acl_step=active_user elapsed_ms={active_user_elapsed_ms:.2f}",
        )
        if active_user_id is None:
            total_ms = (perf_counter() - acl_total_start) * 1000
            _trace(
                trace_request_id,
                f"acl_scope_done total_ms={total_ms:.2f} result=empty document_count=0",
            )
            return empty_scope

        kb_exists_start = perf_counter()
        existing_knowledge_base_id = await self.repository.get_knowledge_base_id(
            tenant_id=tenant_id,
            knowledge_base_id=knowledge_base_id,
        )
        kb_exists_elapsed_ms = (perf_counter() - kb_exists_start) * 1000
        _trace(
            trace_request_id,
            f"acl_step=kb_exists elapsed_ms={kb_exists_elapsed_ms:.2f}",
        )
        if existing_knowledge_base_id is None:
            total_ms = (perf_counter() - acl_total_start) * 1000
            _trace(
                trace_request_id,
                f"acl_scope_done total_ms={total_ms:.2f} result=empty document_count=0",
            )
            return empty_scope

        kb_owner_start = perf_counter()
        owner_user_id = await self.repository.get_knowledge_base_owner_user_id(
            tenant_id=tenant_id,
            knowledge_base_id=existing_knowledge_base_id,
        )
        kb_owner_elapsed_ms = (perf_counter() - kb_owner_start) * 1000
        _trace(
            trace_request_id,
            f"acl_step=kb_owner elapsed_ms={kb_owner_elapsed_ms:.2f}",
        )
        if owner_user_id == active_user_id:
            total_ms = (perf_counter() - acl_total_start) * 1000
            _trace(
                trace_request_id,
                f"acl_scope_done total_ms={total_ms:.2f} result=owner_all document_count=-1",
            )
            return AuthorizedScope(
                tenant_id=tenant_id,
                knowledge_base_id=existing_knowledge_base_id,
                action=RETRIEVE_ACTION,
                all_documents=True,
                document_ids=frozenset(),
            )

        user_roles_start = perf_counter()
        role_ids = await self.repository.list_user_role_ids(tenant_id, active_user_id)
        user_roles_elapsed_ms = (perf_counter() - user_roles_start) * 1000
        _trace(
            trace_request_id,
            f"acl_step=user_roles elapsed_ms={user_roles_elapsed_ms:.2f} count={len(role_ids)}",
        )
        user_departments_start = perf_counter()
        department_ids = await self.repository.list_user_department_ids(tenant_id, active_user_id)
        user_departments_elapsed_ms = (perf_counter() - user_departments_start) * 1000
        _trace(
            trace_request_id,
            "acl_step=user_departments "
            f"elapsed_ms={user_departments_elapsed_ms:.2f} count={len(department_ids)}",
        )

        kb_grant_start = perf_counter()
        has_kb_grant = await self.repository.has_knowledge_base_retrieve_grant(
            tenant_id=tenant_id,
            knowledge_base_id=existing_knowledge_base_id,
            user_id=active_user_id,
            role_ids=role_ids,
            department_ids=department_ids,
        )
        kb_grant_elapsed_ms = (perf_counter() - kb_grant_start) * 1000
        _trace(
            trace_request_id,
            "acl_step=kb_grant "
            f"elapsed_ms={kb_grant_elapsed_ms:.2f} granted={has_kb_grant}",
        )
        if has_kb_grant:
            total_ms = (perf_counter() - acl_total_start) * 1000
            _trace(
                trace_request_id,
                f"acl_scope_done total_ms={total_ms:.2f} result=kb_all document_count=-1",
            )
            return AuthorizedScope(
                tenant_id=tenant_id,
                knowledge_base_id=existing_knowledge_base_id,
                action=RETRIEVE_ACTION,
                all_documents=True,
                document_ids=frozenset(),
            )

        # DocumentVersion 不进入授权模型；所有版本继承 Document retrieval grant。
        document_grants_start = perf_counter()
        document_ids = await self.repository.list_document_retrieve_grant_ids(
            tenant_id=tenant_id,
            knowledge_base_id=existing_knowledge_base_id,
            user_id=active_user_id,
            role_ids=role_ids,
            department_ids=department_ids,
        )
        document_grants_elapsed_ms = (perf_counter() - document_grants_start) * 1000
        _trace(
            trace_request_id,
            "acl_step=document_grants "
            f"elapsed_ms={document_grants_elapsed_ms:.2f} count={len(document_ids)}",
        )
        result = "document_scope" if document_ids else "empty"
        total_ms = (perf_counter() - acl_total_start) * 1000
        _trace(
            trace_request_id,
            "acl_scope_done "
            f"total_ms={total_ms:.2f} result={result} document_count={len(document_ids)}",
        )
        return AuthorizedScope(
            tenant_id=tenant_id,
            knowledge_base_id=existing_knowledge_base_id,
            action=RETRIEVE_ACTION,
            all_documents=False,
            document_ids=frozenset(document_ids),
        )

    async def has_knowledge_base_retrieve_grant(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
    ) -> bool:
        """Return whether current user has a KB-level retrieve grant, excluding ownership."""

        active_user_id = await self.repository.get_active_user_id(
            tenant_id=tenant_id,
            user_id=current_user_id,
        )
        if active_user_id is None:
            return False
        existing_knowledge_base_id = await self.repository.get_knowledge_base_id(
            tenant_id=tenant_id,
            knowledge_base_id=knowledge_base_id,
        )
        if existing_knowledge_base_id is None:
            return False
        role_ids = await self.repository.list_user_role_ids(tenant_id, active_user_id)
        department_ids = await self.repository.list_user_department_ids(tenant_id, active_user_id)
        return await self.repository.has_knowledge_base_retrieve_grant(
            tenant_id=tenant_id,
            knowledge_base_id=existing_knowledge_base_id,
            user_id=active_user_id,
            role_ids=role_ids,
            department_ids=department_ids,
        )

    async def filter_authorized_retrieval_document_ids(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        document_ids: set[uuid.UUID],
    ) -> set[uuid.UUID]:
        """批量复核候选 Document 是否仍有 retrieval 权限。

        document_ids 来自 OGX candidate attributes 中的 Ailitchi Document UUID 投影。
        本方法重新解析当前 ACL 状态，覆盖 Search 期间权限被撤销的场景；只执行一次
        scope 解析，避免按 Chunk 或按 Candidate 产生 N+1 权限查询。
        """

        if not document_ids:
            return set()

        current_scope = await self.resolve_retrieval_scope(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base_id=knowledge_base_id,
        )
        if current_scope.is_empty:
            return set()
        if current_scope.all_documents:
            return set(document_ids)
        return set(document_ids) & set(current_scope.document_ids)
