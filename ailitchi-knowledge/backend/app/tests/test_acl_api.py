"""KnowledgeBase, Document, and principal-selector ACL API tests for Phase 5A Tasks 4-6.

These tests keep the HTTP boundary thin: authentication and tenant identity come
from the existing current-user dependency, ACL authorization/lifecycle stays inside
ACLManagementService, and responses expose enriched principal details only.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any, Iterator

from fastapi.testclient import TestClient

from app.modules.acl.router import (
    get_acl_management_service,
    get_acl_permission_repository,
)
from app.db.session import get_db_session
from app.main import app
from app.modules.acl.service import ACLForbiddenError, ACLResourceNotFoundError
from app.modules.knowledge.router import CurrentUser, get_current_user


class FakeSession:
    """Minimal request transaction used to verify ACL write commit/rollback wiring."""

    def __init__(self) -> None:
        self.commit_calls = 0
        self.rollback_calls = 0

    async def commit(self) -> None:
        self.commit_calls += 1

    async def rollback(self) -> None:
        self.rollback_calls += 1


class FakePrincipalRepository:
    """Tenant-scoped principal directory used only for response enrichment tests."""

    def __init__(self) -> None:
        self.users: dict[tuple[uuid.UUID, uuid.UUID], Any] = {}
        self.roles: dict[tuple[uuid.UUID, uuid.UUID], Any] = {}
        self.departments: dict[tuple[uuid.UUID, uuid.UUID], Any] = {}

    async def get_active_user_principal(self, tenant_id: uuid.UUID, user_id: uuid.UUID):
        return self.users.get((tenant_id, user_id))

    async def get_role_principal(self, tenant_id: uuid.UUID, role_id: uuid.UUID):
        return self.roles.get((tenant_id, role_id))

    async def get_department_principal(self, tenant_id: uuid.UUID, department_id: uuid.UUID):
        return self.departments.get((tenant_id, department_id))


class FakeACLManagementService:
    """Programmable Task 3 service replacement for Task 4-6 route tests."""

    def __init__(self) -> None:
        self.grants: dict[uuid.UUID, Any] = {}
        self.by_target: dict[tuple[uuid.UUID, str, uuid.UUID], uuid.UUID] = {}
        self.forbidden = False
        self.missing_kbs: set[uuid.UUID] = set()
        self.missing_documents: set[uuid.UUID] = set()
        self.missing_principals: set[uuid.UUID] = set()
        self.document_grants: dict[uuid.UUID, Any] = {}
        self.document_by_target: dict[tuple[uuid.UUID, str, uuid.UUID], uuid.UUID] = {}
        self.selector_users: list[Any] = []
        self.selector_roles: list[Any] = []
        self.selector_departments: list[Any] = []
        self.calls: list[tuple[str, Any]] = []

    def seed_grant(
        self,
        *,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        principal_type: str,
        principal_id: uuid.UUID,
        enabled: bool = True,
    ) -> Any:
        grant_id = uuid.uuid4()
        grant = build_grant(
            grant_id=grant_id,
            tenant_id=tenant_id,
            knowledge_base_id=knowledge_base_id,
            principal_type=principal_type,
            principal_id=principal_id,
            enabled=enabled,
        )
        self.grants[grant_id] = grant
        self.by_target[(knowledge_base_id, principal_type, principal_id)] = grant_id
        return grant

    def _authorize(self, knowledge_base_id: uuid.UUID) -> None:
        if knowledge_base_id in self.missing_kbs:
            raise ACLResourceNotFoundError("knowledge base not found")
        if self.forbidden:
            raise ACLForbiddenError("forbidden")

    async def list_kb_grants(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
    ) -> list[Any]:
        self.calls.append(("list", tenant_id, current_user_id, knowledge_base_id))
        self._authorize(knowledge_base_id)
        return [
            grant
            for grant in self.grants.values()
            if grant.tenant_id == tenant_id
            and grant.knowledge_base_id == knowledge_base_id
            and grant.resource_type == "knowledge_base"
            and grant.enabled
        ]

    async def grant_kb_retrieve(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        principal_type: str,
        principal_id: uuid.UUID,
    ) -> Any:
        self.calls.append(
            ("grant", tenant_id, current_user_id, knowledge_base_id, principal_type, principal_id)
        )
        self._authorize(knowledge_base_id)
        if principal_id in self.missing_principals:
            raise ACLResourceNotFoundError("principal not found")

        key = (knowledge_base_id, principal_type, principal_id)
        grant_id = self.by_target.get(key)
        if grant_id is not None:
            grant = self.grants[grant_id]
            grant.enabled = True
            return grant
        return self.seed_grant(
            tenant_id=tenant_id,
            knowledge_base_id=knowledge_base_id,
            principal_type=principal_type,
            principal_id=principal_id,
            enabled=True,
        )

    async def revoke_kb_grant(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        grant_id: uuid.UUID,
    ) -> Any:
        self.calls.append(("revoke", tenant_id, current_user_id, knowledge_base_id, grant_id))
        self._authorize(knowledge_base_id)
        grant = self.grants.get(grant_id)
        if (
            grant is None
            or grant.tenant_id != tenant_id
            or grant.knowledge_base_id != knowledge_base_id
            or grant.resource_type != "knowledge_base"
        ):
            raise ACLResourceNotFoundError("grant not found")
        grant.enabled = False
        return grant


    def seed_document_grant(
        self,
        *,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        document_id: uuid.UUID,
        principal_type: str,
        principal_id: uuid.UUID,
        enabled: bool = True,
    ) -> Any:
        grant_id = uuid.uuid4()
        grant = build_document_grant(
            grant_id=grant_id,
            tenant_id=tenant_id,
            knowledge_base_id=knowledge_base_id,
            document_id=document_id,
            principal_type=principal_type,
            principal_id=principal_id,
            enabled=enabled,
        )
        self.document_grants[grant_id] = grant
        self.document_by_target[(document_id, principal_type, principal_id)] = grant_id
        return grant

    def _authorize_document(self, document_id: uuid.UUID) -> None:
        if document_id in self.missing_documents:
            raise ACLResourceNotFoundError("document not found")
        if self.forbidden:
            raise ACLForbiddenError("forbidden")

    async def list_document_grants(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        document_id: uuid.UUID,
    ) -> list[Any]:
        self.calls.append(("list_document", tenant_id, current_user_id, document_id))
        self._authorize_document(document_id)
        return [
            grant
            for grant in self.document_grants.values()
            if grant.tenant_id == tenant_id
            and grant.document_id == document_id
            and grant.resource_type == "document"
            and grant.enabled
        ]

    async def grant_document_retrieve(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        document_id: uuid.UUID,
        principal_type: str,
        principal_id: uuid.UUID,
    ) -> Any:
        self.calls.append(
            ("grant_document", tenant_id, current_user_id, document_id, principal_type, principal_id)
        )
        self._authorize_document(document_id)
        if principal_id in self.missing_principals:
            raise ACLResourceNotFoundError("principal not found")

        key = (document_id, principal_type, principal_id)
        grant_id = self.document_by_target.get(key)
        if grant_id is not None:
            grant = self.document_grants[grant_id]
            grant.enabled = True
            return grant

        return self.seed_document_grant(
            tenant_id=tenant_id,
            knowledge_base_id=uuid.uuid4(),
            document_id=document_id,
            principal_type=principal_type,
            principal_id=principal_id,
            enabled=True,
        )

    async def revoke_document_grant(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        document_id: uuid.UUID,
        grant_id: uuid.UUID,
    ) -> Any:
        self.calls.append(("revoke_document", tenant_id, current_user_id, document_id, grant_id))
        self._authorize_document(document_id)
        grant = self.document_grants.get(grant_id)
        if (
            grant is None
            or grant.tenant_id != tenant_id
            or grant.document_id != document_id
            or grant.resource_type != "document"
        ):
            raise ACLResourceNotFoundError("grant not found")
        grant.enabled = False
        return grant


    async def search_users(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        q: str | None = None,
        limit: int = 20,
    ) -> list[Any]:
        self.calls.append(
            ("search_users", tenant_id, current_user_id, knowledge_base_id, q, limit)
        )
        self._authorize(knowledge_base_id)
        users = [
            user
            for user in self.selector_users
            if user.tenant_id == tenant_id and user.is_active
        ]
        if q:
            folded = q.casefold()
            users = [
                user
                for user in users
                if folded in user.display_name.casefold() or folded in user.email.casefold()
            ]
        return users[:limit]

    async def search_roles(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        q: str | None = None,
        limit: int = 20,
    ) -> list[Any]:
        self.calls.append(
            ("search_roles", tenant_id, current_user_id, knowledge_base_id, q, limit)
        )
        self._authorize(knowledge_base_id)
        roles = [role for role in self.selector_roles if role.tenant_id == tenant_id]
        if q:
            folded = q.casefold()
            roles = [
                role
                for role in roles
                if folded in role.name.casefold() or folded in role.code.casefold()
            ]
        return roles[:limit]

    async def search_departments(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        q: str | None = None,
        limit: int = 20,
    ) -> list[Any]:
        self.calls.append(
            ("search_departments", tenant_id, current_user_id, knowledge_base_id, q, limit)
        )
        self._authorize(knowledge_base_id)
        departments = [
            department
            for department in self.selector_departments
            if department.tenant_id == tenant_id
        ]
        if q:
            folded = q.casefold()
            departments = [
                department
                for department in departments
                if folded in department.name.casefold()
            ]
        return departments[:limit]


def build_grant(
    *,
    grant_id: uuid.UUID,
    tenant_id: uuid.UUID,
    knowledge_base_id: uuid.UUID,
    principal_type: str,
    principal_id: uuid.UUID,
    enabled: bool,
) -> Any:
    """Build only the ResourceACLGrant fields consumed by the Task 4 router."""

    return SimpleNamespace(
        id=grant_id,
        tenant_id=tenant_id,
        permission_id=uuid.uuid4(),
        principal_type=principal_type,
        user_id=principal_id if principal_type == "USER" else None,
        role_id=principal_id if principal_type == "ROLE" else None,
        department_id=principal_id if principal_type == "DEPARTMENT" else None,
        resource_type="knowledge_base",
        knowledge_base_id=knowledge_base_id,
        document_id=None,
        enabled=enabled,
    )


def build_document_grant(
    *,
    grant_id: uuid.UUID,
    tenant_id: uuid.UUID,
    knowledge_base_id: uuid.UUID,
    document_id: uuid.UUID,
    principal_type: str,
    principal_id: uuid.UUID,
    enabled: bool,
) -> Any:
    """Build only the Document ResourceACLGrant fields consumed by the Task 5 router."""

    return SimpleNamespace(
        id=grant_id,
        tenant_id=tenant_id,
        permission_id=uuid.uuid4(),
        principal_type=principal_type,
        user_id=principal_id if principal_type == "USER" else None,
        role_id=principal_id if principal_type == "ROLE" else None,
        department_id=principal_id if principal_type == "DEPARTMENT" else None,
        resource_type="document",
        knowledge_base_id=knowledge_base_id,
        document_id=document_id,
        enabled=enabled,
    )


@contextmanager
def acl_api_context() -> Iterator[
    tuple[TestClient, FakeACLManagementService, FakePrincipalRepository, FakeSession, CurrentUser]
]:
    tenant_id = uuid.uuid4()
    current_user = CurrentUser(id=uuid.uuid4(), tenant_id=tenant_id)
    service = FakeACLManagementService()
    principals = FakePrincipalRepository()
    session = FakeSession()

    user_id = uuid.uuid4()
    role_id = uuid.uuid4()
    department_id = uuid.uuid4()
    principals.users[(tenant_id, user_id)] = SimpleNamespace(
        id=user_id,
        display_name="Alice Example",
        email="alice@example.com",
    )
    principals.roles[(tenant_id, role_id)] = SimpleNamespace(id=role_id, name="Researcher")
    principals.departments[(tenant_id, department_id)] = SimpleNamespace(
        id=department_id,
        name="Research",
    )

    app.dependency_overrides[get_current_user] = lambda: current_user
    app.dependency_overrides[get_acl_management_service] = lambda: service
    app.dependency_overrides[get_acl_permission_repository] = lambda: principals

    async def fake_session_dependency():
        yield session

    app.dependency_overrides[get_db_session] = fake_session_dependency
    try:
        yield TestClient(app), service, principals, session, current_user
    finally:
        app.dependency_overrides.clear()


def test_acl_endpoints_require_bearer_authentication() -> None:
    """Without the current-user override, the existing HTTPBearer dependency returns 401."""

    service = FakeACLManagementService()
    principals = FakePrincipalRepository()
    session = FakeSession()

    app.dependency_overrides[get_acl_management_service] = lambda: service
    app.dependency_overrides[get_acl_permission_repository] = lambda: principals

    async def fake_session_dependency():
        yield session

    app.dependency_overrides[get_db_session] = fake_session_dependency
    try:
        response = TestClient(app).get(f"/api/v1/knowledge-bases/{uuid.uuid4()}/grants")
        assert response.status_code == 401
    finally:
        app.dependency_overrides.clear()


def test_owner_get_grants_returns_enriched_active_user_role_and_department() -> None:
    with acl_api_context() as (client, service, principals, _session, current_user):
        kb_id = uuid.uuid4()
        user = next(value for (tenant, _), value in principals.users.items() if tenant == current_user.tenant_id)
        role = next(value for (tenant, _), value in principals.roles.items() if tenant == current_user.tenant_id)
        department = next(
            value for (tenant, _), value in principals.departments.items() if tenant == current_user.tenant_id
        )
        service.seed_grant(
            tenant_id=current_user.tenant_id,
            knowledge_base_id=kb_id,
            principal_type="USER",
            principal_id=user.id,
        )
        service.seed_grant(
            tenant_id=current_user.tenant_id,
            knowledge_base_id=kb_id,
            principal_type="ROLE",
            principal_id=role.id,
        )
        service.seed_grant(
            tenant_id=current_user.tenant_id,
            knowledge_base_id=kb_id,
            principal_type="DEPARTMENT",
            principal_id=department.id,
        )
        service.seed_grant(
            tenant_id=current_user.tenant_id,
            knowledge_base_id=kb_id,
            principal_type="ROLE",
            principal_id=uuid.uuid4(),
            enabled=False,
        )

        response = client.get(f"/api/v1/knowledge-bases/{kb_id}/grants")

        assert response.status_code == 200
        body = response.json()
        assert len(body) == 3
        by_type = {item["principal_type"]: item for item in body}
        assert by_type["USER"]["principal_id"] == str(user.id)
        assert by_type["USER"]["principal_name"] == "Alice Example"
        assert by_type["USER"]["principal_detail"] == "alice@example.com"
        assert by_type["ROLE"]["principal_id"] == str(role.id)
        assert by_type["ROLE"]["principal_name"] == "Researcher"
        assert by_type["ROLE"]["principal_detail"] is None
        assert by_type["DEPARTMENT"]["principal_id"] == str(department.id)
        assert by_type["DEPARTMENT"]["principal_name"] == "Research"
        assert by_type["DEPARTMENT"]["principal_detail"] is None
        assert all(item["resource_type"] == "knowledge_base" for item in body)
        assert all(item["permission_code"] == "knowledge_base:retrieve" for item in body)
        assert all(item["enabled"] is True for item in body)
        assert all("tenant_id" not in item and "permission_id" not in item for item in body)


def test_post_user_role_department_is_idempotent_and_reenables_same_grant() -> None:
    with acl_api_context() as (client, service, principals, session, current_user):
        kb_id = uuid.uuid4()
        user_id = next(pid for (tenant, pid) in principals.users if tenant == current_user.tenant_id)
        role_id = next(pid for (tenant, pid) in principals.roles if tenant == current_user.tenant_id)
        department_id = next(
            pid for (tenant, pid) in principals.departments if tenant == current_user.tenant_id
        )

        for principal_type, principal_id in (
            ("USER", user_id),
            ("ROLE", role_id),
            ("DEPARTMENT", department_id),
        ):
            response = client.post(
                f"/api/v1/knowledge-bases/{kb_id}/grants",
                json={"principal_type": principal_type, "principal_id": str(principal_id)},
            )
            assert response.status_code == 200
            first_id = response.json()["id"]

            duplicate = client.post(
                f"/api/v1/knowledge-bases/{kb_id}/grants",
                json={"principal_type": principal_type, "principal_id": str(principal_id)},
            )
            assert duplicate.status_code == 200
            assert duplicate.json()["id"] == first_id

        disabled = service.seed_grant(
            tenant_id=current_user.tenant_id,
            knowledge_base_id=kb_id,
            principal_type="USER",
            principal_id=uuid.uuid4(),
            enabled=False,
        )
        disabled_user = SimpleNamespace(
            id=disabled.user_id,
            display_name="Reenabled User",
            email="reenabled@example.com",
        )
        principals.users[(current_user.tenant_id, disabled.user_id)] = disabled_user

        reenabled = client.post(
            f"/api/v1/knowledge-bases/{kb_id}/grants",
            json={"principal_type": "USER", "principal_id": str(disabled.user_id)},
        )
        assert reenabled.status_code == 200
        assert reenabled.json()["id"] == str(disabled.id)
        assert reenabled.json()["enabled"] is True
        assert session.commit_calls == 7
        assert session.rollback_calls == 0


def test_forbidden_and_cross_tenant_resources_map_to_403_and_404() -> None:
    with acl_api_context() as (client, service, _principals, session, _current_user):
        kb_id = uuid.uuid4()
        service.forbidden = True
        forbidden = client.post(
            f"/api/v1/knowledge-bases/{kb_id}/grants",
            json={"principal_type": "USER", "principal_id": str(uuid.uuid4())},
        )
        assert forbidden.status_code == 403

        service.forbidden = False
        service.missing_kbs.add(kb_id)
        missing_kb = client.get(f"/api/v1/knowledge-bases/{kb_id}/grants")
        assert missing_kb.status_code == 404

        service.missing_kbs.clear()
        missing_principal_id = uuid.uuid4()
        service.missing_principals.add(missing_principal_id)
        missing_principal = client.post(
            f"/api/v1/knowledge-bases/{kb_id}/grants",
            json={"principal_type": "USER", "principal_id": str(missing_principal_id)},
        )
        assert missing_principal.status_code == 404
        assert session.rollback_calls == 2


def test_delete_is_idempotent_and_wrong_kb_grant_returns_404() -> None:
    with acl_api_context() as (client, service, principals, session, current_user):
        kb_id = uuid.uuid4()
        other_kb_id = uuid.uuid4()
        user_id = next(pid for (tenant, pid) in principals.users if tenant == current_user.tenant_id)
        grant = service.seed_grant(
            tenant_id=current_user.tenant_id,
            knowledge_base_id=kb_id,
            principal_type="USER",
            principal_id=user_id,
        )

        first = client.delete(f"/api/v1/knowledge-bases/{kb_id}/grants/{grant.id}")
        assert first.status_code == 204
        assert first.content == b""

        second = client.delete(f"/api/v1/knowledge-bases/{kb_id}/grants/{grant.id}")
        assert second.status_code == 204

        wrong_kb = client.delete(
            f"/api/v1/knowledge-bases/{other_kb_id}/grants/{grant.id}"
        )
        assert wrong_kb.status_code == 404
        assert session.commit_calls == 2
        assert session.rollback_calls == 1


def test_acl_grant_create_forbids_server_controlled_or_extra_fields() -> None:
    with acl_api_context() as (client, _service, principals, _session, current_user):
        kb_id = uuid.uuid4()
        user_id = next(pid for (tenant, pid) in principals.users if tenant == current_user.tenant_id)
        payload = {
            "principal_type": "USER",
            "principal_id": str(user_id),
            "tenant_id": str(current_user.tenant_id),
            "enabled": False,
            "permission_id": str(uuid.uuid4()),
            "resource_type": "document",
        }

        response = client.post(f"/api/v1/knowledge-bases/{kb_id}/grants", json=payload)

        assert response.status_code == 422


def test_openapi_acl_request_surface_and_bearer_security() -> None:
    schema = app.openapi()
    create_schema = schema["components"]["schemas"]["ACLGrantCreate"]
    assert set(create_schema["properties"]) == {"principal_type", "principal_id"}
    assert set(create_schema.get("required", [])) == {"principal_type", "principal_id"}
    assert create_schema["additionalProperties"] is False

    paths = schema["paths"]
    operations = (
        paths["/api/v1/knowledge-bases/{kb_id}/grants"]["get"],
        paths["/api/v1/knowledge-bases/{kb_id}/grants"]["post"],
        paths["/api/v1/knowledge-bases/{kb_id}/grants/{grant_id}"]["delete"],
    )
    assert all(operation.get("security") for operation in operations)



def test_document_acl_endpoints_require_bearer_authentication() -> None:
    service = FakeACLManagementService()
    principals = FakePrincipalRepository()
    session = FakeSession()

    app.dependency_overrides[get_acl_management_service] = lambda: service
    app.dependency_overrides[get_acl_permission_repository] = lambda: principals

    async def fake_session_dependency():
        yield session

    app.dependency_overrides[get_db_session] = fake_session_dependency
    try:
        response = TestClient(app).get(f"/api/v1/documents/{uuid.uuid4()}/grants")
        assert response.status_code == 401
    finally:
        app.dependency_overrides.clear()


def test_document_get_grants_returns_enriched_active_user_role_and_department() -> None:
    with acl_api_context() as (client, service, principals, _session, current_user):
        knowledge_base_id = uuid.uuid4()
        document_id = uuid.uuid4()
        user = next(
            value
            for (tenant, _), value in principals.users.items()
            if tenant == current_user.tenant_id
        )
        role = next(
            value
            for (tenant, _), value in principals.roles.items()
            if tenant == current_user.tenant_id
        )
        department = next(
            value
            for (tenant, _), value in principals.departments.items()
            if tenant == current_user.tenant_id
        )

        for principal_type, principal_id in (
            ("USER", user.id),
            ("ROLE", role.id),
            ("DEPARTMENT", department.id),
        ):
            service.seed_document_grant(
                tenant_id=current_user.tenant_id,
                knowledge_base_id=knowledge_base_id,
                document_id=document_id,
                principal_type=principal_type,
                principal_id=principal_id,
            )
        service.seed_document_grant(
            tenant_id=current_user.tenant_id,
            knowledge_base_id=knowledge_base_id,
            document_id=document_id,
            principal_type="ROLE",
            principal_id=uuid.uuid4(),
            enabled=False,
        )

        response = client.get(f"/api/v1/documents/{document_id}/grants")

        assert response.status_code == 200
        body = response.json()
        assert len(body) == 3
        by_type = {item["principal_type"]: item for item in body}
        assert by_type["USER"]["principal_id"] == str(user.id)
        assert by_type["USER"]["principal_name"] == "Alice Example"
        assert by_type["USER"]["principal_detail"] == "alice@example.com"
        assert by_type["ROLE"]["principal_name"] == "Researcher"
        assert by_type["ROLE"]["principal_detail"] is None
        assert by_type["DEPARTMENT"]["principal_name"] == "Research"
        assert by_type["DEPARTMENT"]["principal_detail"] is None
        assert all(item["resource_type"] == "document" for item in body)
        assert all(item["permission_code"] == "document:retrieve" for item in body)
        assert all(item["enabled"] is True for item in body)
        assert service.calls[-1] == (
            "list_document",
            current_user.tenant_id,
            current_user.id,
            document_id,
        )


def test_document_post_user_role_department_is_idempotent_and_reenables_same_grant() -> None:
    with acl_api_context() as (client, service, principals, session, current_user):
        knowledge_base_id = uuid.uuid4()
        document_id = uuid.uuid4()
        user_id = next(
            pid for (tenant, pid) in principals.users if tenant == current_user.tenant_id
        )
        role_id = next(
            pid for (tenant, pid) in principals.roles if tenant == current_user.tenant_id
        )
        department_id = next(
            pid for (tenant, pid) in principals.departments if tenant == current_user.tenant_id
        )

        for principal_type, principal_id in (
            ("USER", user_id),
            ("ROLE", role_id),
            ("DEPARTMENT", department_id),
        ):
            response = client.post(
                f"/api/v1/documents/{document_id}/grants",
                json={"principal_type": principal_type, "principal_id": str(principal_id)},
            )
            assert response.status_code == 200
            assert response.json()["resource_type"] == "document"
            assert response.json()["permission_code"] == "document:retrieve"
            first_id = response.json()["id"]

            duplicate = client.post(
                f"/api/v1/documents/{document_id}/grants",
                json={"principal_type": principal_type, "principal_id": str(principal_id)},
            )
            assert duplicate.status_code == 200
            assert duplicate.json()["id"] == first_id

        disabled = service.seed_document_grant(
            tenant_id=current_user.tenant_id,
            knowledge_base_id=knowledge_base_id,
            document_id=document_id,
            principal_type="USER",
            principal_id=uuid.uuid4(),
            enabled=False,
        )
        principals.users[(current_user.tenant_id, disabled.user_id)] = SimpleNamespace(
            id=disabled.user_id,
            display_name="Reenabled Document User",
            email="document@example.com",
        )

        reenabled = client.post(
            f"/api/v1/documents/{document_id}/grants",
            json={"principal_type": "USER", "principal_id": str(disabled.user_id)},
        )
        assert reenabled.status_code == 200
        assert reenabled.json()["id"] == str(disabled.id)
        assert reenabled.json()["enabled"] is True
        assert session.commit_calls == 7
        assert session.rollback_calls == 0


def test_document_acl_maps_forbidden_missing_document_and_missing_principal() -> None:
    with acl_api_context() as (client, service, _principals, session, _current_user):
        document_id = uuid.uuid4()

        # The service owns parent-KB authorization. A document owner without parent-KB
        # owner/manage_acl reaches the router as ACLForbiddenError and must remain 403.
        service.forbidden = True
        forbidden = client.get(f"/api/v1/documents/{document_id}/grants")
        assert forbidden.status_code == 403

        service.forbidden = False
        service.missing_documents.add(document_id)
        missing_document = client.get(f"/api/v1/documents/{document_id}/grants")
        assert missing_document.status_code == 404

        service.missing_documents.clear()
        missing_principal_id = uuid.uuid4()
        service.missing_principals.add(missing_principal_id)
        missing_principal = client.post(
            f"/api/v1/documents/{document_id}/grants",
            json={"principal_type": "USER", "principal_id": str(missing_principal_id)},
        )
        assert missing_principal.status_code == 404
        assert session.rollback_calls == 1


def test_document_delete_is_idempotent_and_wrong_document_grant_returns_404() -> None:
    with acl_api_context() as (client, service, principals, session, current_user):
        knowledge_base_id = uuid.uuid4()
        document_id = uuid.uuid4()
        other_document_id = uuid.uuid4()
        user_id = next(
            pid for (tenant, pid) in principals.users if tenant == current_user.tenant_id
        )
        grant = service.seed_document_grant(
            tenant_id=current_user.tenant_id,
            knowledge_base_id=knowledge_base_id,
            document_id=document_id,
            principal_type="USER",
            principal_id=user_id,
        )

        first = client.delete(f"/api/v1/documents/{document_id}/grants/{grant.id}")
        assert first.status_code == 204
        assert first.content == b""

        second = client.delete(f"/api/v1/documents/{document_id}/grants/{grant.id}")
        assert second.status_code == 204

        wrong_document = client.delete(
            f"/api/v1/documents/{other_document_id}/grants/{grant.id}"
        )
        assert wrong_document.status_code == 404

        kb_grant = service.seed_grant(
            tenant_id=current_user.tenant_id,
            knowledge_base_id=knowledge_base_id,
            principal_type="USER",
            principal_id=user_id,
        )
        wrong_resource = client.delete(
            f"/api/v1/documents/{document_id}/grants/{kb_grant.id}"
        )
        assert wrong_resource.status_code == 404
        assert session.commit_calls == 2
        assert session.rollback_calls == 2



def test_document_post_rejects_client_supplied_knowledge_base_id() -> None:
    with acl_api_context() as (client, service, principals, _session, current_user):
        document_id = uuid.uuid4()
        user_id = next(
            pid for (tenant, pid) in principals.users if tenant == current_user.tenant_id
        )

        response = client.post(
            f"/api/v1/documents/{document_id}/grants",
            json={
                "principal_type": "USER",
                "principal_id": str(user_id),
                "knowledge_base_id": str(uuid.uuid4()),
            },
        )

        assert response.status_code == 422
        assert not any(call[0] == "grant_document" for call in service.calls)


def test_openapi_document_acl_routes_use_shared_schema_and_bearer_security() -> None:
    schema = app.openapi()
    paths = schema["paths"]
    operations = (
        paths["/api/v1/documents/{document_id}/grants"]["get"],
        paths["/api/v1/documents/{document_id}/grants"]["post"],
        paths["/api/v1/documents/{document_id}/grants/{grant_id}"]["delete"],
    )
    assert all(operation.get("security") for operation in operations)

    post_operation = operations[1]
    request_schema = post_operation["requestBody"]["content"]["application/json"]["schema"]
    assert request_schema["$ref"].endswith("/ACLGrantCreate")


def test_acl_principal_selector_requires_bearer_authentication() -> None:
    service = FakeACLManagementService()
    principals = FakePrincipalRepository()
    session = FakeSession()

    app.dependency_overrides[get_acl_management_service] = lambda: service
    app.dependency_overrides[get_acl_permission_repository] = lambda: principals

    async def fake_session_dependency():
        yield session

    app.dependency_overrides[get_db_session] = fake_session_dependency
    try:
        response = TestClient(app).get(
            f"/api/v1/knowledge-bases/{uuid.uuid4()}/acl-principals/users"
        )
        assert response.status_code == 401
    finally:
        app.dependency_overrides.clear()


def test_user_principal_selector_is_tenant_scoped_active_searchable_and_capped_at_20() -> None:
    with acl_api_context() as (client, service, _principals, _session, current_user):
        kb_id = uuid.uuid4()
        other_tenant_id = uuid.uuid4()
        for index in range(25):
            service.selector_users.append(
                SimpleNamespace(
                    id=uuid.uuid4(),
                    tenant_id=current_user.tenant_id,
                    display_name=f"User {index:02d}",
                    email=f"user{index:02d}@example.com",
                    is_active=True,
                )
            )
        zhang = SimpleNamespace(
            id=uuid.uuid4(),
            tenant_id=current_user.tenant_id,
            display_name="Zhang Research",
            email="zhang@example.com",
            is_active=True,
        )
        inactive = SimpleNamespace(
            id=uuid.uuid4(),
            tenant_id=current_user.tenant_id,
            display_name="Inactive Zhang",
            email="inactive-zhang@example.com",
            is_active=False,
        )
        cross_tenant = SimpleNamespace(
            id=uuid.uuid4(),
            tenant_id=other_tenant_id,
            display_name="Cross Tenant Zhang",
            email="cross-zhang@example.com",
            is_active=True,
        )
        service.selector_users.extend([zhang, inactive, cross_tenant])

        unfiltered = client.get(f"/api/v1/knowledge-bases/{kb_id}/acl-principals/users")
        assert unfiltered.status_code == 200
        assert len(unfiltered.json()) == 20
        assert all(set(item) == {"id", "display_name", "email"} for item in unfiltered.json())
        assert all(item["id"] not in {str(inactive.id), str(cross_tenant.id)} for item in unfiltered.json())

        searched = client.get(
            f"/api/v1/knowledge-bases/{kb_id}/acl-principals/users",
            params={"q": "zHaNg"},
        )
        assert searched.status_code == 200
        assert searched.json() == [
            {
                "id": str(zhang.id),
                "display_name": "Zhang Research",
                "email": "zhang@example.com",
            }
        ]
        assert service.calls[-1] == (
            "search_users",
            current_user.tenant_id,
            current_user.id,
            kb_id,
            "zHaNg",
            20,
        )


def test_role_and_department_principal_selectors_return_named_current_tenant_results() -> None:
    with acl_api_context() as (client, service, _principals, _session, current_user):
        kb_id = uuid.uuid4()
        other_tenant_id = uuid.uuid4()
        role = SimpleNamespace(
            id=uuid.uuid4(),
            tenant_id=current_user.tenant_id,
            code="RESEARCHER",
            name="Research Team",
        )
        department = SimpleNamespace(
            id=uuid.uuid4(),
            tenant_id=current_user.tenant_id,
            name="Technology Research",
        )
        service.selector_roles.extend(
            [
                role,
                SimpleNamespace(
                    id=uuid.uuid4(),
                    tenant_id=other_tenant_id,
                    code="RESEARCHER",
                    name="Cross Tenant Research",
                ),
            ]
        )
        service.selector_departments.extend(
            [
                department,
                SimpleNamespace(
                    id=uuid.uuid4(),
                    tenant_id=other_tenant_id,
                    name="Cross Tenant Technology Research",
                ),
            ]
        )

        roles = client.get(
            f"/api/v1/knowledge-bases/{kb_id}/acl-principals/roles",
            params={"q": "research"},
        )
        departments = client.get(
            f"/api/v1/knowledge-bases/{kb_id}/acl-principals/departments",
            params={"q": "TECHNOLOGY"},
        )

        assert roles.status_code == 200
        assert roles.json() == [{"id": str(role.id), "name": "Research Team"}]
        assert departments.status_code == 200
        assert departments.json() == [
            {"id": str(department.id), "name": "Technology Research"}
        ]
        assert service.calls[-2][-1] == 20
        assert service.calls[-1][-1] == 20


def test_acl_principal_selectors_map_forbidden_and_cross_tenant_kb_to_403_and_404() -> None:
    with acl_api_context() as (client, service, _principals, _session, _current_user):
        kb_id = uuid.uuid4()
        service.forbidden = True
        forbidden = client.get(
            f"/api/v1/knowledge-bases/{kb_id}/acl-principals/users"
        )
        assert forbidden.status_code == 403

        service.forbidden = False
        service.missing_kbs.add(kb_id)
        missing = client.get(
            f"/api/v1/knowledge-bases/{kb_id}/acl-principals/roles"
        )
        assert missing.status_code == 404


def test_acl_principal_selector_query_contract_caps_q_and_does_not_expose_limit() -> None:
    with acl_api_context() as (client, service, _principals, _session, current_user):
        kb_id = uuid.uuid4()
        service.selector_users.extend(
            [
                SimpleNamespace(
                    id=uuid.uuid4(),
                    tenant_id=current_user.tenant_id,
                    display_name=f"Selectable {index}",
                    email=f"selectable{index}@example.com",
                    is_active=True,
                )
                for index in range(3)
            ]
        )

        too_long = client.get(
            f"/api/v1/knowledge-bases/{kb_id}/acl-principals/users",
            params={"q": "x" * 101},
        )
        assert too_long.status_code == 422
        assert not any(call[0] == "search_users" for call in service.calls)

        ignored_limit = client.get(
            f"/api/v1/knowledge-bases/{kb_id}/acl-principals/users",
            params={"limit": "1"},
        )
        assert ignored_limit.status_code == 200
        assert len(ignored_limit.json()) == 3
        assert service.calls[-1][-1] == 20

        schema = app.openapi()
        paths = schema["paths"]
        selector_paths = (
            f"/api/v1/knowledge-bases/{{kb_id}}/acl-principals/users",
            f"/api/v1/knowledge-bases/{{kb_id}}/acl-principals/roles",
            f"/api/v1/knowledge-bases/{{kb_id}}/acl-principals/departments",
        )
        for path in selector_paths:
            operation = paths[path]["get"]
            assert operation.get("security")
            query_parameters = {
                item["name"]: item
                for item in operation.get("parameters", [])
                if item["in"] == "query"
            }
            assert set(query_parameters) == {"q"}
            q_schema = query_parameters["q"]["schema"]
            string_schema = next(
                option for option in q_schema["anyOf"] if option.get("type") == "string"
            )
            assert string_schema["maxLength"] == 100
