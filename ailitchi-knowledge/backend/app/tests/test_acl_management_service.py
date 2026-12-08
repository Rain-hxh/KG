"""ACL management repository and service tests.

These tests exercise tenant-scoped ACL persistence helpers and Task 3 management
orchestration against an in-memory SQLite database behind a thin async adapter.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.base import Base
from app.modules.auth.models import User
from app.modules.acl.service import ACLForbiddenError, ACLManagementService, ACLResourceNotFoundError
from app.modules.knowledge.models import Document, KnowledgeBase
from app.modules.knowledge.repository import KnowledgeRepository
from app.modules.organization.models import Department
from app.modules.permission.models import Permission, ResourceACLGrant, Role
from app.modules.permission.repository import PermissionRepository
from app.modules.permission.service import PermissionService
from app.modules.tenant.models import Tenant


class AsyncSessionAdapter:
    """Test-only adapter that gives a sync SQLAlchemy Session an async-shaped API."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, instance: object) -> None:
        self._session.add(instance)

    def add_all(self, instances: list[object]) -> None:
        self._session.add_all(instances)

    async def execute(self, statement):
        return self._session.execute(statement)

    async def flush(self) -> None:
        self._session.flush()


@asynccontextmanager
async def session_context() -> AsyncIterator[AsyncSessionAdapter]:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine, expire_on_commit=False) as session:
        yield AsyncSessionAdapter(session)

    engine.dispose()


async def seed_acl_fixture(session: AsyncSessionAdapter) -> dict[str, object]:
    tenant_a = Tenant(name="Tenant A", slug="tenant-a")
    tenant_b = Tenant(name="Tenant B", slug="tenant-b")
    session.add_all([tenant_a, tenant_b])
    await session.flush()

    user_a = User(
        tenant_id=tenant_a.id,
        email="alpha@example.com",
        display_name="Alpha User",
        hashed_password="hashed",
        is_active=True,
    )
    user_a_second = User(
        tenant_id=tenant_a.id,
        email="alpha-second@example.com",
        display_name="Alpha User Second",
        hashed_password="hashed",
        is_active=True,
    )
    user_a_inactive = User(
        tenant_id=tenant_a.id,
        email="inactive@example.com",
        display_name="Inactive User",
        hashed_password="hashed",
        is_active=False,
    )
    user_b = User(
        tenant_id=tenant_b.id,
        email="beta@example.com",
        display_name="Beta User",
        hashed_password="hashed",
        is_active=True,
    )
    search_users = [
        User(
            tenant_id=tenant_a.id,
            email=f"user{index}@example.com",
            display_name=f"Alpha Search {index:02d}",
            hashed_password="hashed",
            is_active=True,
        )
        for index in range(22)
    ]
    search_match = User(
        tenant_id=tenant_a.id,
        email="casefold@example.com",
        display_name="MiXeD Query",
        hashed_password="hashed",
        is_active=True,
    )
    search_inactive = User(
        tenant_id=tenant_a.id,
        email="omitted@example.com",
        display_name="Should Omit",
        hashed_password="hashed",
        is_active=False,
    )
    session.add_all(
        [
            user_a,
            user_a_second,
            user_a_inactive,
            user_b,
            *search_users,
            search_match,
            search_inactive,
        ]
    )

    role_a = Role(tenant_id=tenant_a.id, code="ROLE_A", name="Alpha Role")
    role_a_search = Role(tenant_id=tenant_a.id, code="MiXeD-role", name="Mixed Role")
    role_b = Role(tenant_id=tenant_b.id, code="ROLE_B", name="Beta Role")
    session.add_all([role_a, role_a_search, role_b])

    department_a = Department(tenant_id=tenant_a.id, parent_id=None, name="Alpha Department", path="/")
    department_a_search = Department(
        tenant_id=tenant_a.id,
        parent_id=None,
        name="MiXeD Department",
        path="/mixed/",
    )
    department_a_extra = Department(
        tenant_id=tenant_a.id,
        parent_id=None,
        name="Extra Department",
        path="/extra/",
    )
    department_b = Department(tenant_id=tenant_b.id, parent_id=None, name="Beta Department", path="/")
    session.add_all([department_a, department_a_search, department_a_extra, department_b])

    permission_kb = Permission(
        code="knowledge_base:manage_acl",
        name="Manage ACL",
        resource="knowledge_base",
        action="manage_acl",
    )
    permission_kb_retrieve = Permission(
        code="knowledge_base:retrieve",
        name="Retrieve Knowledge Base",
        resource="knowledge_base",
        action="retrieve",
    )
    permission_doc = Permission(
        code="document:retrieve",
        name="Retrieve Document",
        resource="document",
        action="retrieve",
    )
    session.add_all([permission_kb, permission_kb_retrieve, permission_doc])
    await session.flush()

    kb_a = KnowledgeBase(tenant_id=tenant_a.id, name="KB A", owner_user_id=user_a.id)
    kb_a_other = KnowledgeBase(tenant_id=tenant_a.id, name="KB A Other", owner_user_id=user_a.id)
    kb_b = KnowledgeBase(tenant_id=tenant_b.id, name="KB B")
    session.add_all([kb_a, kb_a_other, kb_b])
    await session.flush()

    document_a = Document(
        tenant_id=tenant_a.id,
        knowledge_base_id=kb_a.id,
        title="Doc A",
        owner_user_id=user_a_second.id,
    )
    document_a_other = Document(
        tenant_id=tenant_a.id,
        knowledge_base_id=kb_a_other.id,
        title="Doc A Other",
    )
    document_b = Document(tenant_id=tenant_b.id, knowledge_base_id=kb_b.id, title="Doc B")
    session.add_all([document_a, document_a_other, document_b])
    await session.flush()

    grant_user = ResourceACLGrant(
        tenant_id=tenant_a.id,
        permission_id=permission_kb.id,
        principal_type="USER",
        user_id=user_a.id,
        resource_type="knowledge_base",
        knowledge_base_id=kb_a.id,
        document_id=None,
        enabled=True,
    )
    grant_role = ResourceACLGrant(
        tenant_id=tenant_a.id,
        permission_id=permission_doc.id,
        principal_type="ROLE",
        role_id=role_a.id,
        resource_type="document",
        knowledge_base_id=kb_a.id,
        document_id=document_a.id,
        enabled=True,
    )
    grant_department = ResourceACLGrant(
        tenant_id=tenant_a.id,
        permission_id=permission_doc.id,
        principal_type="DEPARTMENT",
        department_id=department_a.id,
        resource_type="document",
        knowledge_base_id=kb_a.id,
        document_id=document_a.id,
        enabled=False,
    )
    grant_user_document = ResourceACLGrant(
        tenant_id=tenant_a.id,
        permission_id=permission_doc.id,
        principal_type="USER",
        user_id=user_a.id,
        resource_type="document",
        knowledge_base_id=kb_a.id,
        document_id=document_a.id,
        enabled=True,
    )
    grant_user_document_second = ResourceACLGrant(
        tenant_id=tenant_a.id,
        permission_id=permission_doc.id,
        principal_type="USER",
        user_id=user_a_second.id,
        resource_type="document",
        knowledge_base_id=kb_a.id,
        document_id=document_a.id,
        enabled=True,
    )
    grant_department_active = ResourceACLGrant(
        tenant_id=tenant_a.id,
        permission_id=permission_doc.id,
        principal_type="DEPARTMENT",
        department_id=department_a_search.id,
        resource_type="document",
        knowledge_base_id=kb_a.id,
        document_id=document_a.id,
        enabled=True,
    )
    grant_disabled_user_document = ResourceACLGrant(
        tenant_id=tenant_a.id,
        permission_id=permission_doc.id,
        principal_type="USER",
        user_id=search_match.id,
        resource_type="document",
        knowledge_base_id=kb_a.id,
        document_id=document_a.id,
        enabled=False,
    )
    other_document_grant = ResourceACLGrant(
        tenant_id=tenant_a.id,
        permission_id=permission_doc.id,
        principal_type="ROLE",
        role_id=role_a_search.id,
        resource_type="document",
        knowledge_base_id=kb_a_other.id,
        document_id=document_a_other.id,
        enabled=True,
    )
    cross_tenant_grant = ResourceACLGrant(
        tenant_id=tenant_b.id,
        permission_id=permission_doc.id,
        principal_type="USER",
        user_id=user_b.id,
        resource_type="document",
        knowledge_base_id=kb_b.id,
        document_id=document_b.id,
        enabled=True,
    )
    session.add_all(
        [
            grant_user,
            grant_role,
            grant_department,
            grant_user_document,
            grant_user_document_second,
            grant_department_active,
            grant_disabled_user_document,
            other_document_grant,
            cross_tenant_grant,
        ]
    )
    await session.flush()

    return {
        "tenant_a": tenant_a,
        "tenant_b": tenant_b,
        "user_a": user_a,
        "user_a_inactive": user_a_inactive,
        "user_a_second": user_a_second,
        "user_b": user_b,
        "search_match": search_match,
        "search_users": search_users,
        "role_a": role_a,
        "role_a_search": role_a_search,
        "role_b": role_b,
        "department_a": department_a,
        "department_a_search": department_a_search,
        "department_a_extra": department_a_extra,
        "department_b": department_b,
        "permission_kb": permission_kb,
        "permission_kb_retrieve": permission_kb_retrieve,
        "permission_doc": permission_doc,
        "kb_a": kb_a,
        "kb_a_other": kb_a_other,
        "kb_b": kb_b,
        "document_a": document_a,
        "document_a_other": document_a_other,
        "document_b": document_b,
        "grant_user": grant_user,
        "grant_role": grant_role,
        "grant_department": grant_department,
        "grant_user_document": grant_user_document,
        "grant_user_document_second": grant_user_document_second,
        "grant_department_active": grant_department_active,
        "grant_disabled_user_document": grant_disabled_user_document,
        "other_document_grant": other_document_grant,
        "cross_tenant_grant": cross_tenant_grant,
    }


def test_principal_lookups_are_tenant_scoped_and_require_active_user() -> None:
    async def scenario() -> None:
        async with session_context() as session:
            data = await seed_acl_fixture(session)
            repository = PermissionRepository(session)

            assert (
                await repository.get_active_user_principal(data["tenant_a"].id, data["user_a"].id)
                is not None
            )
            assert (
                await repository.get_active_user_principal(data["tenant_a"].id, data["user_b"].id)
                is None
            )
            assert (
                await repository.get_active_user_principal(
                    data["tenant_a"].id, data["user_a_inactive"].id
                )
                is None
            )
            assert await repository.get_role_principal(data["tenant_a"].id, data["role_b"].id) is None
            assert (
                await repository.get_department_principal(
                    data["tenant_a"].id, data["department_b"].id
                )
                is None
            )

    asyncio.run(scenario())


def test_grant_helpers_are_tenant_and_target_scoped() -> None:
    async def scenario() -> None:
        async with session_context() as session:
            data = await seed_acl_fixture(session)
            repository = PermissionRepository(session)

            grant = await repository.get_resource_acl_grant(
                tenant_id=data["tenant_a"].id,
                permission_id=data["permission_kb"].id,
                principal_type="USER",
                resource_type="knowledge_base",
                knowledge_base_id=data["kb_a"].id,
                document_id=None,
                user_id=data["user_a"].id,
            )
            assert grant is not None
            assert grant.id == data["grant_user"].id

            listed = await repository.list_resource_acl_grants(
                tenant_id=data["tenant_a"].id,
                permission_id=data["permission_doc"].id,
                resource_type="document",
                knowledge_base_id=data["kb_a"].id,
                document_id=data["document_a"].id,
            )
            assert {item.id for item in listed} == {
                data["grant_department"].id,
                data["grant_department_active"].id,
                data["grant_disabled_user_document"].id,
                data["grant_role"].id,
                data["grant_user_document"].id,
                data["grant_user_document_second"].id,
            }

            active_only_listed = await repository.list_resource_acl_grants(
                tenant_id=data["tenant_a"].id,
                permission_id=data["permission_doc"].id,
                resource_type="document",
                knowledge_base_id=data["kb_a"].id,
                document_id=data["document_a"].id,
                enabled=True,
            )
            assert {item.id for item in active_only_listed} == {
                data["grant_role"].id,
                data["grant_user_document"].id,
                data["grant_user_document_second"].id,
                data["grant_department_active"].id,
            }

            by_id = await repository.get_resource_acl_grant_by_id(
                tenant_id=data["tenant_a"].id,
                grant_id=data["grant_role"].id,
            )
            assert by_id is not None
            assert by_id.id == data["grant_role"].id

            assert (
                await repository.get_resource_acl_grant(
                    tenant_id=data["tenant_b"].id,
                    permission_id=data["permission_kb"].id,
                    principal_type="USER",
                    resource_type="knowledge_base",
                    knowledge_base_id=data["kb_a"].id,
                    document_id=None,
                    user_id=data["user_a"].id,
                )
                is None
            )
            assert (
                await repository.get_resource_acl_grant(
                    tenant_id=data["tenant_a"].id,
                    permission_id=data["permission_doc"].id,
                    principal_type="ROLE",
                    resource_type="document",
                    knowledge_base_id=data["kb_a"].id,
                    document_id=data["document_b"].id,
                    role_id=data["role_a"].id,
                )
                is None
            )
            assert (
                await repository.get_resource_acl_grant(
                    tenant_id=data["tenant_a"].id,
                    permission_id=data["permission_kb"].id,
                    principal_type="USER",
                    resource_type="knowledge_base",
                    knowledge_base_id=data["kb_a"].id,
                    document_id=None,
                    user_id=data["user_b"].id,
                )
                is None
            )
            assert (
                await repository.get_resource_acl_grant(
                    tenant_id=data["tenant_a"].id,
                    permission_id=data["permission_kb"].id,
                    principal_type="USER",
                    resource_type="knowledge_base",
                    knowledge_base_id=data["kb_a"].id,
                    document_id=None,
                    user_id=data["user_a"].id,
                    role_id=uuid.uuid4(),
                )
                is None
            )
            assert (
                await repository.list_resource_acl_grants(
                    tenant_id=data["tenant_a"].id,
                    permission_id=data["permission_doc"].id,
                    resource_type="document",
                    knowledge_base_id=data["kb_a"].id,
                    document_id=data["document_b"].id,
                    enabled=True,
                )
                == []
            )
            assert (
                await repository.get_resource_acl_grant(
                    tenant_id=data["tenant_a"].id,
                    permission_id=data["permission_doc"].id,
                    principal_type="ROLE",
                    resource_type="document",
                    knowledge_base_id=data["kb_a"].id,
                    document_id=data["document_a"].id,
                    user_id=data["user_a"].id,
                )
                is None
            )
            assert (
                await repository.get_resource_acl_grant_by_id(
                    tenant_id=data["tenant_b"].id,
                    grant_id=data["grant_role"].id,
                )
                is None
            )

    asyncio.run(scenario())


def test_create_and_enable_helpers_flush_without_commit() -> None:
    async def scenario() -> None:
        async with session_context() as session:
            data = await seed_acl_fixture(session)
            repository = PermissionRepository(session)

            created = await repository.create_resource_acl_grant(
                tenant_id=data["tenant_a"].id,
                permission_id=data["permission_doc"].id,
                principal_type="DEPARTMENT",
                resource_type="document",
                knowledge_base_id=data["kb_a"].id,
                document_id=data["document_a"].id,
                department_id=data["department_a_extra"].id,
                enabled=True,
            )
            assert created.id is not None

            await repository.set_resource_acl_grant_enabled(created, False)
            assert created.enabled is False

            reloaded = await repository.get_resource_acl_grant(
                tenant_id=data["tenant_a"].id,
                permission_id=data["permission_doc"].id,
                principal_type="DEPARTMENT",
                resource_type="document",
                knowledge_base_id=data["kb_a"].id,
                document_id=data["document_a"].id,
                department_id=data["department_a_extra"].id,
            )
            assert reloaded is not None
            assert reloaded.enabled is False

    asyncio.run(scenario())


def test_create_resource_acl_grant_rejects_invalid_principal_one_of_combinations() -> None:
    async def scenario() -> None:
        async with session_context() as session:
            data = await seed_acl_fixture(session)
            repository = PermissionRepository(session)

            try:
                await repository.create_resource_acl_grant(
                    tenant_id=data["tenant_a"].id,
                    permission_id=data["permission_kb"].id,
                    principal_type="USER",
                    resource_type="knowledge_base",
                    knowledge_base_id=data["kb_a"].id,
                    document_id=None,
                    user_id=data["user_a"].id,
                    role_id=data["role_a"].id,
                    enabled=True,
                )
            except IntegrityError:
                pass
            else:
                raise AssertionError("expected IntegrityError for USER grant with extra role_id")

    asyncio.run(scenario())


def test_principal_searches_are_tenant_scoped_case_insensitive_and_capped() -> None:
    async def scenario() -> None:
        async with session_context() as session:
            data = await seed_acl_fixture(session)
            repository = PermissionRepository(session)

            user_results = await repository.search_active_users(data["tenant_a"].id, limit=50)
            assert len(user_results) == 20
            assert all(user.tenant_id == data["tenant_a"].id for user in user_results)
            assert all(user.is_active for user in user_results)
            assert data["user_b"].id not in {user.id for user in user_results}
            assert data["user_a_inactive"].id not in {user.id for user in user_results}

            zero_limit_results = await repository.search_active_users(data["tenant_a"].id, limit=0)
            assert zero_limit_results == []

            user_query_results = await repository.search_active_users(
                data["tenant_a"].id,
                q="mixed",
                limit=20,
            )
            assert [user.id for user in user_query_results] == [data["search_match"].id]

            role_results = await repository.search_roles(data["tenant_a"].id, q="mixed", limit=20)
            assert [role.id for role in role_results] == [data["role_a_search"].id]

            department_results = await repository.search_departments(
                data["tenant_a"].id,
                q="mixed",
                limit=20,
            )
            assert [department.id for department in department_results] == [
                data["department_a_search"].id
            ]

    asyncio.run(scenario())


async def grant_manage_acl_to_user(
    repository: PermissionRepository,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    role_id: uuid.UUID,
    permission_id: uuid.UUID,
) -> None:
    """Grant the seeded manage-ACL permission through normal tenant-scoped RBAC links."""

    await repository.assign_permission_to_role(
        tenant_id=tenant_id,
        role_id=role_id,
        permission_id=permission_id,
    )
    await repository.assign_role_to_user(
        tenant_id=tenant_id,
        user_id=user_id,
        role_id=role_id,
    )


def build_acl_service(session: AsyncSessionAdapter) -> ACLManagementService:
    """Build Task 3 service against the real repositories used by the test database."""

    permission_repository = PermissionRepository(session)
    return ACLManagementService(
        permission_repository=permission_repository,
        permission_service=PermissionService(permission_repository),
        knowledge_repository=KnowledgeRepository(session),
    )


def test_acl_management_authorization_uses_owner_or_manage_acl_only() -> None:
    async def scenario() -> None:
        async with session_context() as session:
            data = await seed_acl_fixture(session)
            repository = PermissionRepository(session)
            service = build_acl_service(session)

            owned = await service.assert_can_manage_kb_acl(
                tenant_id=data["tenant_a"].id,
                current_user_id=data["user_a"].id,
                knowledge_base_id=data["kb_a"].id,
            )
            assert owned.id == data["kb_a"].id

            await grant_manage_acl_to_user(
                repository,
                tenant_id=data["tenant_a"].id,
                user_id=data["search_match"].id,
                role_id=data["role_a_search"].id,
                permission_id=data["permission_kb"].id,
            )
            managed = await service.assert_can_manage_kb_acl(
                tenant_id=data["tenant_a"].id,
                current_user_id=data["search_match"].id,
                knowledge_base_id=data["kb_a"].id,
            )
            assert managed.id == data["kb_a"].id

            # A user may look "superuser-like" to a caller, but Task 3 only receives its ID;
            # without ownership or RBAC manage_acl it must still be forbidden.
            superuser_like_id = data["user_a_second"].id
            with pytest.raises(ACLForbiddenError):
                await service.assert_can_manage_kb_acl(
                    tenant_id=data["tenant_a"].id,
                    current_user_id=superuser_like_id,
                    knowledge_base_id=data["kb_a"].id,
                )

            with pytest.raises(ACLResourceNotFoundError):
                await service.assert_can_manage_kb_acl(
                    tenant_id=data["tenant_a"].id,
                    current_user_id=data["user_a"].id,
                    knowledge_base_id=data["kb_b"].id,
                )

    asyncio.run(scenario())


def test_kb_grants_are_idempotent_reenable_disabled_and_list_active_principals() -> None:
    async def scenario() -> None:
        async with session_context() as session:
            data = await seed_acl_fixture(session)
            repository = PermissionRepository(session)
            service = build_acl_service(session)

            user_grant = await service.grant_kb_retrieve(
                tenant_id=data["tenant_a"].id,
                current_user_id=data["user_a"].id,
                knowledge_base_id=data["kb_a"].id,
                principal_type="USER",
                principal_id=data["user_a_second"].id,
            )
            duplicate_user_grant = await service.grant_kb_retrieve(
                tenant_id=data["tenant_a"].id,
                current_user_id=data["user_a"].id,
                knowledge_base_id=data["kb_a"].id,
                principal_type="USER",
                principal_id=data["user_a_second"].id,
            )
            assert duplicate_user_grant.id == user_grant.id
            assert duplicate_user_grant.enabled is True

            disabled_role_grant = await repository.create_resource_acl_grant(
                tenant_id=data["tenant_a"].id,
                permission_id=data["permission_kb_retrieve"].id,
                principal_type="ROLE",
                resource_type="knowledge_base",
                knowledge_base_id=data["kb_a"].id,
                document_id=None,
                role_id=data["role_a"].id,
                enabled=False,
            )
            role_grant = await service.grant_kb_retrieve(
                tenant_id=data["tenant_a"].id,
                current_user_id=data["user_a"].id,
                knowledge_base_id=data["kb_a"].id,
                principal_type="ROLE",
                principal_id=data["role_a"].id,
            )
            assert role_grant.id == disabled_role_grant.id
            assert role_grant.enabled is True

            department_grant = await service.grant_kb_retrieve(
                tenant_id=data["tenant_a"].id,
                current_user_id=data["user_a"].id,
                knowledge_base_id=data["kb_a"].id,
                principal_type="DEPARTMENT",
                principal_id=data["department_a_extra"].id,
            )
            assert department_grant.enabled is True

            disabled_unlisted_grant = await repository.create_resource_acl_grant(
                tenant_id=data["tenant_a"].id,
                permission_id=data["permission_kb_retrieve"].id,
                principal_type="ROLE",
                resource_type="knowledge_base",
                knowledge_base_id=data["kb_a"].id,
                document_id=None,
                role_id=data["role_a_search"].id,
                enabled=False,
            )

            listed = await service.list_kb_grants(
                tenant_id=data["tenant_a"].id,
                current_user_id=data["user_a"].id,
                knowledge_base_id=data["kb_a"].id,
            )
            assert {grant.id for grant in listed} == {
                user_grant.id,
                role_grant.id,
                department_grant.id,
            }
            assert {grant.principal_type for grant in listed} == {"USER", "ROLE", "DEPARTMENT"}
            assert all(grant.enabled for grant in listed)
            assert disabled_unlisted_grant.id not in {grant.id for grant in listed}

            with pytest.raises(ACLResourceNotFoundError):
                await service.grant_kb_retrieve(
                    tenant_id=data["tenant_a"].id,
                    current_user_id=data["user_a"].id,
                    knowledge_base_id=data["kb_a"].id,
                    principal_type="USER",
                    principal_id=data["user_b"].id,
                )
            with pytest.raises(ACLResourceNotFoundError):
                await service.grant_kb_retrieve(
                    tenant_id=data["tenant_a"].id,
                    current_user_id=data["user_a"].id,
                    knowledge_base_id=data["kb_a"].id,
                    principal_type="USER",
                    principal_id=data["user_a_inactive"].id,
                )

    asyncio.run(scenario())


def test_kb_revoke_is_idempotent_and_rejects_wrong_resource_or_tenant() -> None:
    async def scenario() -> None:
        async with session_context() as session:
            data = await seed_acl_fixture(session)
            service = build_acl_service(session)

            grant = await service.grant_kb_retrieve(
                tenant_id=data["tenant_a"].id,
                current_user_id=data["user_a"].id,
                knowledge_base_id=data["kb_a"].id,
                principal_type="USER",
                principal_id=data["user_a_second"].id,
            )
            revoked = await service.revoke_kb_grant(
                tenant_id=data["tenant_a"].id,
                current_user_id=data["user_a"].id,
                knowledge_base_id=data["kb_a"].id,
                grant_id=grant.id,
            )
            assert revoked.id == grant.id
            assert revoked.enabled is False

            revoked_again = await service.revoke_kb_grant(
                tenant_id=data["tenant_a"].id,
                current_user_id=data["user_a"].id,
                knowledge_base_id=data["kb_a"].id,
                grant_id=grant.id,
            )
            assert revoked_again.id == grant.id
            assert revoked_again.enabled is False

            with pytest.raises(ACLResourceNotFoundError):
                await service.revoke_kb_grant(
                    tenant_id=data["tenant_a"].id,
                    current_user_id=data["user_a"].id,
                    knowledge_base_id=data["kb_a_other"].id,
                    grant_id=grant.id,
                )
            with pytest.raises(ACLResourceNotFoundError):
                await service.revoke_kb_grant(
                    tenant_id=data["tenant_a"].id,
                    current_user_id=data["user_a"].id,
                    knowledge_base_id=data["kb_a"].id,
                    grant_id=data["grant_role"].id,
                )
            with pytest.raises(ACLResourceNotFoundError):
                await service.revoke_kb_grant(
                    tenant_id=data["tenant_a"].id,
                    current_user_id=data["user_a"].id,
                    knowledge_base_id=data["kb_a"].id,
                    grant_id=data["cross_tenant_grant"].id,
                )
            with pytest.raises(ACLResourceNotFoundError):
                await service.revoke_kb_grant(
                    tenant_id=data["tenant_a"].id,
                    current_user_id=data["user_a"].id,
                    knowledge_base_id=data["kb_a"].id,
                    grant_id=data["grant_user"].id,
                )

    asyncio.run(scenario())


def test_document_grants_use_parent_kb_authorization_and_exact_document_target() -> None:
    async def scenario() -> None:
        async with session_context() as session:
            data = await seed_acl_fixture(session)
            repository = PermissionRepository(session)
            service = build_acl_service(session)

            # Document ownership alone is intentionally insufficient.
            with pytest.raises(ACLForbiddenError):
                await service.list_document_grants(
                    tenant_id=data["tenant_a"].id,
                    current_user_id=data["user_a_second"].id,
                    document_id=data["document_a"].id,
                )

            existing = await service.grant_document_retrieve(
                tenant_id=data["tenant_a"].id,
                current_user_id=data["user_a"].id,
                document_id=data["document_a"].id,
                principal_type="USER",
                principal_id=data["user_a_second"].id,
            )
            assert existing.id == data["grant_user_document_second"].id

            reenabled = await service.grant_document_retrieve(
                tenant_id=data["tenant_a"].id,
                current_user_id=data["user_a"].id,
                document_id=data["document_a"].id,
                principal_type="USER",
                principal_id=data["search_match"].id,
            )
            assert reenabled.id == data["grant_disabled_user_document"].id
            assert reenabled.enabled is True

            created = await service.grant_document_retrieve(
                tenant_id=data["tenant_a"].id,
                current_user_id=data["user_a"].id,
                document_id=data["document_a"].id,
                principal_type="DEPARTMENT",
                principal_id=data["department_a_extra"].id,
            )
            assert created.knowledge_base_id == data["kb_a"].id
            assert created.document_id == data["document_a"].id

            listed = await service.list_document_grants(
                tenant_id=data["tenant_a"].id,
                current_user_id=data["user_a"].id,
                document_id=data["document_a"].id,
            )
            assert all(grant.enabled for grant in listed)
            assert data["grant_department"].id not in {grant.id for grant in listed}
            assert data["other_document_grant"].id not in {grant.id for grant in listed}

            revoked = await service.revoke_document_grant(
                tenant_id=data["tenant_a"].id,
                current_user_id=data["user_a"].id,
                document_id=data["document_a"].id,
                grant_id=created.id,
            )
            assert revoked.enabled is False
            revoked_again = await service.revoke_document_grant(
                tenant_id=data["tenant_a"].id,
                current_user_id=data["user_a"].id,
                document_id=data["document_a"].id,
                grant_id=created.id,
            )
            assert revoked_again.id == created.id
            assert revoked_again.enabled is False

            await grant_manage_acl_to_user(
                repository,
                tenant_id=data["tenant_a"].id,
                user_id=data["search_match"].id,
                role_id=data["role_a_search"].id,
                permission_id=data["permission_kb"].id,
            )
            managed = await service.list_document_grants(
                tenant_id=data["tenant_a"].id,
                current_user_id=data["search_match"].id,
                document_id=data["document_a"].id,
            )
            assert managed

            with pytest.raises(ACLResourceNotFoundError):
                await service.list_document_grants(
                    tenant_id=data["tenant_a"].id,
                    current_user_id=data["user_a"].id,
                    document_id=data["document_b"].id,
                )
            with pytest.raises(ACLResourceNotFoundError):
                await service.revoke_document_grant(
                    tenant_id=data["tenant_a"].id,
                    current_user_id=data["user_a"].id,
                    document_id=data["document_a"].id,
                    grant_id=data["other_document_grant"].id,
                )

    asyncio.run(scenario())


def test_principal_search_authorizes_before_directory_query() -> None:
    async def scenario() -> None:
        async with session_context() as session:
            data = await seed_acl_fixture(session)
            events: list[str] = []

            class RecordingPermissionRepository(PermissionRepository):
                async def search_active_users(self, tenant_id, q=None, limit=20):
                    events.append("search_users")
                    return await super().search_active_users(tenant_id, q=q, limit=limit)

            class RecordingPermissionService(PermissionService):
                async def user_has_permission(self, tenant_id, user_id, code):
                    events.append("authorize")
                    return await super().user_has_permission(tenant_id, user_id, code)

            permission_repository = RecordingPermissionRepository(session)
            permission_service = RecordingPermissionService(permission_repository)
            service = ACLManagementService(
                permission_repository=permission_repository,
                permission_service=permission_service,
                knowledge_repository=KnowledgeRepository(session),
            )

            await grant_manage_acl_to_user(
                permission_repository,
                tenant_id=data["tenant_a"].id,
                user_id=data["search_match"].id,
                role_id=data["role_a_search"].id,
                permission_id=data["permission_kb"].id,
            )
            results = await service.search_users(
                tenant_id=data["tenant_a"].id,
                current_user_id=data["search_match"].id,
                knowledge_base_id=data["kb_a"].id,
                q="mixed",
                limit=20,
            )
            assert [user.id for user in results] == [data["search_match"].id]
            assert events == ["authorize", "search_users"]

            events.clear()
            with pytest.raises(ACLForbiddenError):
                await service.search_users(
                    tenant_id=data["tenant_a"].id,
                    current_user_id=data["user_a_second"].id,
                    knowledge_base_id=data["kb_a"].id,
                    q="mixed",
                    limit=20,
                )
            assert events == ["authorize"]

            # Owner path skips RBAC lookup but still authorizes before directory search.
            events.clear()
            roles = await service.search_roles(
                tenant_id=data["tenant_a"].id,
                current_user_id=data["user_a"].id,
                knowledge_base_id=data["kb_a"].id,
                q="mixed",
                limit=20,
            )
            assert [role.id for role in roles] == [data["role_a_search"].id]
            departments = await service.search_departments(
                tenant_id=data["tenant_a"].id,
                current_user_id=data["user_a"].id,
                knowledge_base_id=data["kb_a"].id,
                q="mixed",
                limit=20,
            )
            assert [department.id for department in departments] == [
                data["department_a_search"].id
            ]

    asyncio.run(scenario())
