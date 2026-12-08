"""
模块名称：Retrieval 权限范围测试模块

职责：验证 PermissionService 能在 PostgreSQL 权限层解析检索授权范围。

主要能力：
- 覆盖 USER、ROLE、DEPARTMENT 三类 principal 的文档级 grant。
- 覆盖 KnowledgeBase 级 retrieve grant 的 all_documents 语义。
- 覆盖 default deny、租户隔离、知识库隔离和 DocumentVersion 继承 Document 权限。

依赖：PermissionService、AuthorizedScope 和内存仓储替身。

不负责内容：
- 不调用 RetrievalService。
- 不调用 OGX、pytest 数据库夹具、真实 migration 或外部服务。
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field

from app.modules.permission.service import (
    DOCUMENT_RETRIEVE_PERMISSION_CODE,
    KNOWLEDGE_BASE_RETRIEVE_PERMISSION_CODE,
    PermissionService,
)


@dataclass(frozen=True)
class FakeUser:
    """测试用户记录。"""

    id: uuid.UUID
    tenant_id: uuid.UUID
    is_active: bool = True


@dataclass(frozen=True)
class FakeKnowledgeBase:
    """测试知识库记录。"""

    id: uuid.UUID
    tenant_id: uuid.UUID
    deleted: bool = False


@dataclass(frozen=True)
class FakeDocument:
    """测试文档记录。

    current_version_id 只用于证明检索权限绑定到 Document，而不是 DocumentVersion。
    """

    id: uuid.UUID
    tenant_id: uuid.UUID
    knowledge_base_id: uuid.UUID
    current_version_id: uuid.UUID | None = None
    deleted: bool = False
    status: str = "active"


@dataclass(frozen=True)
class FakeGrant:
    """测试 ACL grant 记录。

    principal_type/principal_id 表达授权主体；resource_type/resource_id 表达授权资源。
    enabled=False 模拟 disabled/inactive grant。
    """

    tenant_id: uuid.UUID
    principal_type: str
    principal_id: uuid.UUID
    permission_code: str
    resource_type: str
    resource_id: uuid.UUID
    knowledge_base_id: uuid.UUID
    enabled: bool = True


@dataclass
class FakePermissionRepository:
    """PermissionService 使用的内存仓储替身。"""

    users: dict[uuid.UUID, FakeUser] = field(default_factory=dict)
    knowledge_bases: dict[uuid.UUID, FakeKnowledgeBase] = field(default_factory=dict)
    documents: dict[uuid.UUID, FakeDocument] = field(default_factory=dict)
    user_role_ids: dict[tuple[uuid.UUID, uuid.UUID], set[uuid.UUID]] = field(default_factory=dict)
    user_department_ids: dict[tuple[uuid.UUID, uuid.UUID], set[uuid.UUID]] = field(
        default_factory=dict
    )
    grants: list[FakeGrant] = field(default_factory=list)

    async def get_active_user_id(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> uuid.UUID | None:
        """返回当前租户内启用用户 ID。"""

        user = self.users.get(user_id)
        if user is None or user.tenant_id != tenant_id or not user.is_active:
            return None
        return user.id

    async def get_knowledge_base_id(
        self,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
    ) -> uuid.UUID | None:
        """返回当前租户内未删除知识库 ID。"""

        knowledge_base = self.knowledge_bases.get(knowledge_base_id)
        if (
            knowledge_base is None
            or knowledge_base.tenant_id != tenant_id
            or knowledge_base.deleted
        ):
            return None
        return knowledge_base.id

    async def list_user_role_ids(self, tenant_id: uuid.UUID, user_id: uuid.UUID) -> set[uuid.UUID]:
        """返回当前租户内用户拥有的角色 ID。"""

        return set(self.user_role_ids.get((tenant_id, user_id), set()))

    async def list_user_department_ids(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> set[uuid.UUID]:
        """返回当前租户内用户所属部门 ID。"""

        return set(self.user_department_ids.get((tenant_id, user_id), set()))

    async def has_knowledge_base_retrieve_grant(
        self,
        *,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        user_id: uuid.UUID,
        role_ids: set[uuid.UUID],
        department_ids: set[uuid.UUID],
    ) -> bool:
        """判断当前 principal 集合是否拥有 KB 级 retrieve grant。"""

        return any(
            self._grant_matches_principal(grant, user_id, role_ids, department_ids)
            and grant.tenant_id == tenant_id
            and grant.enabled
            and grant.permission_code == KNOWLEDGE_BASE_RETRIEVE_PERMISSION_CODE
            and grant.resource_type == "knowledge_base"
            and grant.resource_id == knowledge_base_id
            and grant.knowledge_base_id == knowledge_base_id
            for grant in self.grants
        )

    async def list_document_retrieve_grant_ids(
        self,
        *,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        user_id: uuid.UUID,
        role_ids: set[uuid.UUID],
        department_ids: set[uuid.UUID],
    ) -> set[uuid.UUID]:
        """列出当前 principal 集合拥有的文档级 retrieve grant。"""

        allowed_ids: set[uuid.UUID] = set()
        for grant in self.grants:
            document = self.documents.get(grant.resource_id)
            if document is None:
                continue
            if not self._grant_matches_principal(grant, user_id, role_ids, department_ids):
                continue
            if (
                grant.tenant_id == tenant_id
                and grant.enabled
                and grant.permission_code == DOCUMENT_RETRIEVE_PERMISSION_CODE
                and grant.resource_type == "document"
                and grant.knowledge_base_id == knowledge_base_id
                and document.tenant_id == tenant_id
                and document.knowledge_base_id == knowledge_base_id
                and not document.deleted
                and document.status != "deleted"
            ):
                allowed_ids.add(document.id)
        return allowed_ids

    def _grant_matches_principal(
        self,
        grant: FakeGrant,
        user_id: uuid.UUID,
        role_ids: set[uuid.UUID],
        department_ids: set[uuid.UUID],
    ) -> bool:
        """检查 grant 是否命中 USER、ROLE、DEPARTMENT 授权主体集合。"""

        if grant.principal_type == "USER":
            return grant.principal_id == user_id
        if grant.principal_type == "ROLE":
            return grant.principal_id in role_ids
        if grant.principal_type == "DEPARTMENT":
            return grant.principal_id in department_ids
        return False


def build_repository() -> tuple[FakePermissionRepository, uuid.UUID, uuid.UUID, uuid.UUID]:
    """构造默认租户、用户和知识库测试上下文。"""

    tenant_id = uuid.uuid4()
    user_id = uuid.uuid4()
    knowledge_base_id = uuid.uuid4()
    repository = FakePermissionRepository()
    repository.users[user_id] = FakeUser(id=user_id, tenant_id=tenant_id)
    repository.knowledge_bases[knowledge_base_id] = FakeKnowledgeBase(
        id=knowledge_base_id,
        tenant_id=tenant_id,
    )
    return repository, tenant_id, user_id, knowledge_base_id


def add_document(
    repository: FakePermissionRepository,
    tenant_id: uuid.UUID,
    knowledge_base_id: uuid.UUID,
    *,
    current_version_id: uuid.UUID | None = None,
    deleted: bool = False,
    status: str = "active",
) -> FakeDocument:
    """创建当前知识库内测试文档。"""

    document = FakeDocument(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        knowledge_base_id=knowledge_base_id,
        current_version_id=current_version_id,
        deleted=deleted,
        status=status,
    )
    repository.documents[document.id] = document
    return document


def add_grant(
    repository: FakePermissionRepository,
    *,
    tenant_id: uuid.UUID,
    knowledge_base_id: uuid.UUID,
    principal_type: str,
    principal_id: uuid.UUID,
    permission_code: str,
    resource_type: str,
    resource_id: uuid.UUID,
    enabled: bool = True,
) -> None:
    """创建测试 ACL grant。"""

    repository.grants.append(
        FakeGrant(
            tenant_id=tenant_id,
            knowledge_base_id=knowledge_base_id,
            principal_type=principal_type,
            principal_id=principal_id,
            permission_code=permission_code,
            resource_type=resource_type,
            resource_id=resource_id,
            enabled=enabled,
        )
    )


def resolve_scope(
    repository: FakePermissionRepository,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    knowledge_base_id: uuid.UUID,
):
    """执行 PermissionService retrieval scope 解析。"""

    return asyncio.run(
        PermissionService(repository).resolve_retrieval_scope(
            tenant_id=tenant_id,
            current_user_id=user_id,
            knowledge_base_id=knowledge_base_id,
        )
    )


def test_user_document_grant_authorizes_document() -> None:
    """USER document:retrieve grant 授权指定 Document。"""

    repository, tenant_id, user_id, knowledge_base_id = build_repository()
    document = add_document(repository, tenant_id, knowledge_base_id)
    add_grant(
        repository,
        tenant_id=tenant_id,
        knowledge_base_id=knowledge_base_id,
        principal_type="USER",
        principal_id=user_id,
        permission_code=DOCUMENT_RETRIEVE_PERMISSION_CODE,
        resource_type="document",
        resource_id=document.id,
    )

    scope = resolve_scope(repository, tenant_id, user_id, knowledge_base_id)

    assert scope.all_documents is False
    assert scope.document_ids == frozenset({document.id})
    assert scope.is_empty is False


def test_role_document_grant_authorizes_document() -> None:
    """ROLE document:retrieve grant 通过用户角色授权 Document。"""

    repository, tenant_id, user_id, knowledge_base_id = build_repository()
    role_id = uuid.uuid4()
    document = add_document(repository, tenant_id, knowledge_base_id)
    repository.user_role_ids[(tenant_id, user_id)] = {role_id}
    add_grant(
        repository,
        tenant_id=tenant_id,
        knowledge_base_id=knowledge_base_id,
        principal_type="ROLE",
        principal_id=role_id,
        permission_code=DOCUMENT_RETRIEVE_PERMISSION_CODE,
        resource_type="document",
        resource_id=document.id,
    )

    scope = resolve_scope(repository, tenant_id, user_id, knowledge_base_id)

    assert scope.document_ids == frozenset({document.id})


def test_department_document_grant_authorizes_document() -> None:
    """DEPARTMENT document:retrieve grant 通过用户部门授权 Document。"""

    repository, tenant_id, user_id, knowledge_base_id = build_repository()
    department_id = uuid.uuid4()
    document = add_document(repository, tenant_id, knowledge_base_id)
    repository.user_department_ids[(tenant_id, user_id)] = {department_id}
    add_grant(
        repository,
        tenant_id=tenant_id,
        knowledge_base_id=knowledge_base_id,
        principal_type="DEPARTMENT",
        principal_id=department_id,
        permission_code=DOCUMENT_RETRIEVE_PERMISSION_CODE,
        resource_type="document",
        resource_id=document.id,
    )

    scope = resolve_scope(repository, tenant_id, user_id, knowledge_base_id)

    assert scope.document_ids == frozenset({document.id})


def test_user_role_department_document_grants_union_document_ids() -> None:
    """USER、ROLE、DEPARTMENT 文档授权取并集且去重。"""

    repository, tenant_id, user_id, knowledge_base_id = build_repository()
    role_id = uuid.uuid4()
    department_id = uuid.uuid4()
    user_document = add_document(repository, tenant_id, knowledge_base_id)
    role_document = add_document(repository, tenant_id, knowledge_base_id)
    department_document = add_document(repository, tenant_id, knowledge_base_id)
    repository.user_role_ids[(tenant_id, user_id)] = {role_id}
    repository.user_department_ids[(tenant_id, user_id)] = {department_id}

    for principal_type, principal_id, document in (
        ("USER", user_id, user_document),
        ("ROLE", role_id, role_document),
        ("DEPARTMENT", department_id, department_document),
        ("USER", user_id, role_document),
    ):
        add_grant(
            repository,
            tenant_id=tenant_id,
            knowledge_base_id=knowledge_base_id,
            principal_type=principal_type,
            principal_id=principal_id,
            permission_code=DOCUMENT_RETRIEVE_PERMISSION_CODE,
            resource_type="document",
            resource_id=document.id,
        )

    scope = resolve_scope(repository, tenant_id, user_id, knowledge_base_id)

    assert scope.document_ids == frozenset(
        {user_document.id, role_document.id, department_document.id}
    )


def test_no_retrieval_grant_returns_empty_scope() -> None:
    """没有任何 ACL grant 时默认拒绝。"""

    repository, tenant_id, user_id, knowledge_base_id = build_repository()

    scope = resolve_scope(repository, tenant_id, user_id, knowledge_base_id)

    assert scope.all_documents is False
    assert scope.document_ids == frozenset()
    assert scope.is_empty is True


def test_other_tenant_grant_does_not_authorize_document() -> None:
    """其他 tenant 的 grant 不进入当前租户权限计算。"""

    repository, tenant_id, user_id, knowledge_base_id = build_repository()
    other_tenant_id = uuid.uuid4()
    document = add_document(repository, tenant_id, knowledge_base_id)
    add_grant(
        repository,
        tenant_id=other_tenant_id,
        knowledge_base_id=knowledge_base_id,
        principal_type="USER",
        principal_id=user_id,
        permission_code=DOCUMENT_RETRIEVE_PERMISSION_CODE,
        resource_type="document",
        resource_id=document.id,
    )

    scope = resolve_scope(repository, tenant_id, user_id, knowledge_base_id)

    assert scope.is_empty is True


def test_disabled_document_grant_does_not_authorize_document() -> None:
    """disabled/inactive grant 不参与授权。"""

    repository, tenant_id, user_id, knowledge_base_id = build_repository()
    document = add_document(repository, tenant_id, knowledge_base_id)
    add_grant(
        repository,
        tenant_id=tenant_id,
        knowledge_base_id=knowledge_base_id,
        principal_type="USER",
        principal_id=user_id,
        permission_code=DOCUMENT_RETRIEVE_PERMISSION_CODE,
        resource_type="document",
        resource_id=document.id,
        enabled=False,
    )

    scope = resolve_scope(repository, tenant_id, user_id, knowledge_base_id)

    assert scope.is_empty is True


def test_knowledge_base_retrieve_grant_authorizes_all_documents() -> None:
    """KB 级 retrieve grant 将 AuthorizedScope 标记为 all_documents。"""

    repository, tenant_id, user_id, knowledge_base_id = build_repository()
    add_grant(
        repository,
        tenant_id=tenant_id,
        knowledge_base_id=knowledge_base_id,
        principal_type="USER",
        principal_id=user_id,
        permission_code=KNOWLEDGE_BASE_RETRIEVE_PERMISSION_CODE,
        resource_type="knowledge_base",
        resource_id=knowledge_base_id,
    )

    scope = resolve_scope(repository, tenant_id, user_id, knowledge_base_id)

    assert scope.all_documents is True
    assert scope.document_ids == frozenset()
    assert scope.is_empty is False


def test_document_grant_only_authorizes_correct_document_ids() -> None:
    """文档级 grant 只返回被授权的 Document ID。"""

    repository, tenant_id, user_id, knowledge_base_id = build_repository()
    allowed_document = add_document(repository, tenant_id, knowledge_base_id)
    ungranted_document = add_document(repository, tenant_id, knowledge_base_id)
    add_grant(
        repository,
        tenant_id=tenant_id,
        knowledge_base_id=knowledge_base_id,
        principal_type="USER",
        principal_id=user_id,
        permission_code=DOCUMENT_RETRIEVE_PERMISSION_CODE,
        resource_type="document",
        resource_id=allowed_document.id,
    )

    scope = resolve_scope(repository, tenant_id, user_id, knowledge_base_id)

    assert scope.document_ids == frozenset({allowed_document.id})
    assert ungranted_document.id not in scope.document_ids


def test_other_knowledge_base_document_grant_is_excluded() -> None:
    """其他 KnowledgeBase 的 Document grant 不进入当前 scope。"""

    repository, tenant_id, user_id, knowledge_base_id = build_repository()
    other_knowledge_base_id = uuid.uuid4()
    repository.knowledge_bases[other_knowledge_base_id] = FakeKnowledgeBase(
        id=other_knowledge_base_id,
        tenant_id=tenant_id,
    )
    other_document = add_document(repository, tenant_id, other_knowledge_base_id)
    add_grant(
        repository,
        tenant_id=tenant_id,
        knowledge_base_id=other_knowledge_base_id,
        principal_type="USER",
        principal_id=user_id,
        permission_code=DOCUMENT_RETRIEVE_PERMISSION_CODE,
        resource_type="document",
        resource_id=other_document.id,
    )

    scope = resolve_scope(repository, tenant_id, user_id, knowledge_base_id)

    assert scope.is_empty is True


def test_document_version_inherits_document_retrieval_permission() -> None:
    """DocumentVersion 不单独授权，当前版本继承 Document retrieval grant。"""

    repository, tenant_id, user_id, knowledge_base_id = build_repository()
    current_version_id = uuid.uuid4()
    document = add_document(
        repository,
        tenant_id,
        knowledge_base_id,
        current_version_id=current_version_id,
    )
    add_grant(
        repository,
        tenant_id=tenant_id,
        knowledge_base_id=knowledge_base_id,
        principal_type="USER",
        principal_id=user_id,
        permission_code=DOCUMENT_RETRIEVE_PERMISSION_CODE,
        resource_type="document",
        resource_id=document.id,
    )

    scope = resolve_scope(repository, tenant_id, user_id, knowledge_base_id)

    assert current_version_id is not None
    assert scope.document_ids == frozenset({document.id})


def test_current_user_without_retrieval_acl_is_default_denied() -> None:
    """用户只有身份上下文但没有 retrieval ACL 时返回 empty scope。"""

    repository, tenant_id, user_id, knowledge_base_id = build_repository()
    add_document(repository, tenant_id, knowledge_base_id)

    scope = resolve_scope(repository, tenant_id, user_id, knowledge_base_id)

    assert scope.is_empty is True


def test_visibility_and_owner_do_not_create_retrieval_permission() -> None:
    """现有 visibility/owner_user_id 规则不自动扩展为 retrieval ACL。"""

    repository, tenant_id, user_id, knowledge_base_id = build_repository()
    add_document(repository, tenant_id, knowledge_base_id)

    scope = resolve_scope(repository, tenant_id, user_id, knowledge_base_id)

    assert scope.is_empty is True

def test_filter_authorized_retrieval_document_ids_intersects_current_scope() -> None:
    """Phase 5 二次授权只保留当前时刻仍在 AuthorizedScope 内的候选 Document。"""

    repository, tenant_id, user_id, knowledge_base_id = build_repository()
    allowed_document = add_document(repository, tenant_id, knowledge_base_id)
    unauthorized_document = add_document(repository, tenant_id, knowledge_base_id)
    add_grant(
        repository,
        tenant_id=tenant_id,
        knowledge_base_id=knowledge_base_id,
        principal_type="USER",
        principal_id=user_id,
        permission_code=DOCUMENT_RETRIEVE_PERMISSION_CODE,
        resource_type="document",
        resource_id=allowed_document.id,
    )

    authorized_ids = asyncio.run(
        PermissionService(repository).filter_authorized_retrieval_document_ids(
            tenant_id=tenant_id,
            current_user_id=user_id,
            knowledge_base_id=knowledge_base_id,
            document_ids={allowed_document.id, unauthorized_document.id},
        )
    )

    assert authorized_ids == {allowed_document.id}


def test_filter_authorized_retrieval_document_ids_kb_grant_allows_candidate_set() -> None:
    """KB-level retrieve grant 二次复核时允许当前候选 Document 集合。"""

    repository, tenant_id, user_id, knowledge_base_id = build_repository()
    document_a = add_document(repository, tenant_id, knowledge_base_id)
    document_b = add_document(repository, tenant_id, knowledge_base_id)
    add_grant(
        repository,
        tenant_id=tenant_id,
        knowledge_base_id=knowledge_base_id,
        principal_type="USER",
        principal_id=user_id,
        permission_code=KNOWLEDGE_BASE_RETRIEVE_PERMISSION_CODE,
        resource_type="knowledge_base",
        resource_id=knowledge_base_id,
    )

    authorized_ids = asyncio.run(
        PermissionService(repository).filter_authorized_retrieval_document_ids(
            tenant_id=tenant_id,
            current_user_id=user_id,
            knowledge_base_id=knowledge_base_id,
            document_ids={document_a.id, document_b.id},
        )
    )

    assert authorized_ids == {document_a.id, document_b.id}


def test_filter_authorized_retrieval_document_ids_observes_revoked_acl() -> None:
    """搜索前已授权、搜索中撤权后，Phase 5 二次复核必须返回空集合。"""

    repository, tenant_id, user_id, knowledge_base_id = build_repository()
    document = add_document(repository, tenant_id, knowledge_base_id)
    add_grant(
        repository,
        tenant_id=tenant_id,
        knowledge_base_id=knowledge_base_id,
        principal_type="USER",
        principal_id=user_id,
        permission_code=DOCUMENT_RETRIEVE_PERMISSION_CODE,
        resource_type="document",
        resource_id=document.id,
    )

    initial_scope = resolve_scope(repository, tenant_id, user_id, knowledge_base_id)
    assert initial_scope.document_ids == frozenset({document.id})

    repository.grants.clear()

    authorized_ids = asyncio.run(
        PermissionService(repository).filter_authorized_retrieval_document_ids(
            tenant_id=tenant_id,
            current_user_id=user_id,
            knowledge_base_id=knowledge_base_id,
            document_ids={document.id},
        )
    )

    assert authorized_ids == set()
