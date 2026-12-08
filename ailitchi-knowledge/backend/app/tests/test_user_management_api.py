"""
模块名称：内网用户管理 API 测试模块

职责：验证管理员创建员工账号、用户列表和 /auth/me 的安全边界。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.core.security import verify_password
from app.db.session import get_db_session
from app.main import app
from app.modules.auth import router as auth_router
from app.modules.auth.service import (
    AuthService,
    UserManagementService,
)
from app.modules.auth.user_router import get_user_management_service
from app.modules.knowledge.router import CurrentUser, get_current_user, get_permission_service
from app.modules.permission.service import USER, PermissionService


@dataclass
class FakeUser:
    id: uuid.UUID
    tenant_id: uuid.UUID
    email: str
    display_name: str
    hashed_password: str
    is_active: bool = True
    is_superuser: bool = False


@dataclass
class FakeRole:
    id: uuid.UUID
    tenant_id: uuid.UUID
    code: str


@dataclass
class FakeTenant:
    id: uuid.UUID
    slug: str
    status: str = "active"


class FakeSession:
    def __init__(self) -> None:
        self.committed = False
        self.rolled_back = False

    async def commit(self) -> None:
        self.committed = True

    async def rollback(self) -> None:
        self.rolled_back = True


@dataclass
class FakeUserRepository:
    users_by_key: dict[tuple[uuid.UUID, str], FakeUser] = field(default_factory=dict)

    async def get(self, tenant_id: uuid.UUID, user_id: uuid.UUID) -> FakeUser | None:
        for user in self.users_by_key.values():
            if user.tenant_id == tenant_id and user.id == user_id:
                return user
        return None

    async def get_by_email(self, tenant_id: uuid.UUID, email: str) -> FakeUser | None:
        return self.users_by_key.get((tenant_id, email.lower()))

    async def create(
        self,
        tenant_id: uuid.UUID,
        email: str,
        display_name: str,
        hashed_password: str,
        is_active: bool = True,
        is_superuser: bool = False,
    ) -> FakeUser:
        user = FakeUser(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            email=email.lower(),
            display_name=display_name,
            hashed_password=hashed_password,
            is_active=is_active,
            is_superuser=is_superuser,
        )
        self.users_by_key[(tenant_id, user.email)] = user
        return user

    async def list_by_tenant(self, tenant_id: uuid.UUID, q: str | None = None) -> list[FakeUser]:
        users = [user for user in self.users_by_key.values() if user.tenant_id == tenant_id]
        if q:
            pattern = q.lower()
            users = [
                user
                for user in users
                if pattern in user.email.lower() or pattern in user.display_name.lower()
            ]
        return users


class IntegrityErrorUserRepository(FakeUserRepository):
    async def create(
        self,
        tenant_id: uuid.UUID,
        email: str,
        display_name: str,
        hashed_password: str,
        is_active: bool = True,
        is_superuser: bool = False,
    ) -> FakeUser:
        raise IntegrityError("insert users", {}, Exception("duplicate email"))


class FakePermissionRepository:
    def __init__(self, tenant_id: uuid.UUID, *, fail_assign: bool = False) -> None:
        self.user_role = FakeRole(id=uuid.uuid4(), tenant_id=tenant_id, code=USER)
        self.assigned_roles: list[tuple[uuid.UUID, uuid.UUID, uuid.UUID]] = []
        self.fail_assign = fail_assign

    async def get_role_by_code(self, tenant_id: uuid.UUID, code: str) -> FakeRole | None:
        if tenant_id == self.user_role.tenant_id and code == self.user_role.code:
            return self.user_role
        return None

    async def assign_role_to_user(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        role_id: uuid.UUID,
    ) -> None:
        if self.fail_assign:
            raise RuntimeError("role binding failed")
        self.assigned_roles.append((tenant_id, user_id, role_id))


class FakeRBACPermissionService:
    def __init__(self, allowed: bool) -> None:
        self.allowed = allowed

    async def user_has_permission(self, tenant_id: uuid.UUID, user_id: uuid.UUID, code: str) -> bool:
        return self.allowed


class FakeTenantRepository:
    def __init__(self, tenant: FakeTenant) -> None:
        self.tenant = tenant

    async def get_by_slug(self, slug: str) -> FakeTenant | None:
        if slug == self.tenant.slug:
            return self.tenant
        return None


def user_payload(**overrides: Any) -> dict[str, Any]:
    payload = {
        "email": "Employee@Example.COM",
        "display_name": "Employee One",
        "initial_password": "Employee@1234",
    }
    payload.update(overrides)
    return payload


@pytest.fixture
def tenant_context() -> tuple[uuid.UUID, CurrentUser]:
    tenant_id = uuid.UUID("00000000-0000-0000-0000-000000000001")
    admin_user = CurrentUser(
        id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
        tenant_id=tenant_id,
    )
    return tenant_id, admin_user


def build_user_management_service(
    *,
    tenant_id: uuid.UUID,
    user_repository: FakeUserRepository | None = None,
    permission_repository: FakePermissionRepository | None = None,
) -> tuple[UserManagementService, FakeUserRepository, FakePermissionRepository]:
    users = user_repository or FakeUserRepository()
    permissions = permission_repository or FakePermissionRepository(tenant_id)
    permission_service = PermissionService(permissions)
    return (
        UserManagementService(
            user_repository=users,
            permission_repository=permissions,
            auth_service=AuthService(users),
            permission_service=permission_service,
        ),
        users,
        permissions,
    )


def test_admin_creates_employee_with_hashed_password_and_user_role(
    tenant_context: tuple[uuid.UUID, CurrentUser],
) -> None:
    tenant_id, admin_user = tenant_context
    service, users, permissions = build_user_management_service(tenant_id=tenant_id)
    fake_session = FakeSession()
    app.dependency_overrides[get_current_user] = lambda: admin_user
    app.dependency_overrides[get_permission_service] = lambda: FakeRBACPermissionService(True)
    app.dependency_overrides[get_user_management_service] = lambda: service
    app.dependency_overrides[get_db_session] = lambda: fake_session

    try:
        response = TestClient(app).post("/api/v1/users", json=user_payload())
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 201
    body = response.json()
    assert body["email"] == "employee@example.com"
    assert body["is_active"] is True
    assert body["is_superuser"] is False
    assert "hashed_password" not in body
    assert "initial_password" not in body

    created = users.users_by_key[(tenant_id, "employee@example.com")]
    assert created.hashed_password != "Employee@1234"
    assert verify_password("Employee@1234", created.hashed_password)
    assert created.is_superuser is False
    assert permissions.assigned_roles == [(tenant_id, created.id, permissions.user_role.id)]
    assert fake_session.committed is True
    assert fake_session.rolled_back is False


def test_new_employee_can_login_with_original_login_endpoint(
    tenant_context: tuple[uuid.UUID, CurrentUser],
) -> None:
    tenant_id, _admin_user = tenant_context
    tenant = FakeTenant(id=tenant_id, slug="default")
    service, users, _permissions = build_user_management_service(tenant_id=tenant_id)

    import asyncio

    asyncio.run(
        service.create_employee_user(
            tenant_id=tenant_id,
            email="employee@example.com",
            display_name="Employee One",
            initial_password="Employee@1234",
        )
    )

    app.dependency_overrides[auth_router.get_tenant_repository] = lambda: FakeTenantRepository(tenant)
    app.dependency_overrides[auth_router.get_auth_service] = lambda: AuthService(users)
    try:
        response = TestClient(app).post(
            "/api/v1/auth/login",
            json={
                "tenant_slug": "default",
                "email": "employee@example.com",
                "password": "Employee@1234",
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["token_type"] == "bearer"


def test_create_user_without_user_create_permission_returns_403(
    tenant_context: tuple[uuid.UUID, CurrentUser],
) -> None:
    tenant_id, admin_user = tenant_context
    service, _users, _permissions = build_user_management_service(tenant_id=tenant_id)
    app.dependency_overrides[get_current_user] = lambda: admin_user
    app.dependency_overrides[get_permission_service] = lambda: FakeRBACPermissionService(False)
    app.dependency_overrides[get_user_management_service] = lambda: service

    try:
        response = TestClient(app).post("/api/v1/users", json=user_payload())
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403


@pytest.mark.parametrize("field", ["tenant_id", "is_superuser", "hashed_password"])
def test_create_user_rejects_forbidden_extra_fields(
    tenant_context: tuple[uuid.UUID, CurrentUser],
    field: str,
) -> None:
    tenant_id, admin_user = tenant_context
    service, _users, _permissions = build_user_management_service(tenant_id=tenant_id)
    app.dependency_overrides[get_current_user] = lambda: admin_user
    app.dependency_overrides[get_permission_service] = lambda: FakeRBACPermissionService(True)
    app.dependency_overrides[get_user_management_service] = lambda: service

    try:
        response = TestClient(app).post(
            "/api/v1/users",
            json=user_payload(**{field: "forbidden"}),
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 422


def test_duplicate_email_returns_409(
    tenant_context: tuple[uuid.UUID, CurrentUser],
) -> None:
    tenant_id, admin_user = tenant_context
    users = FakeUserRepository()
    users.users_by_key[(tenant_id, "employee@example.com")] = FakeUser(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        email="employee@example.com",
        display_name="Existing Employee",
        hashed_password=AuthService.hash_password("Employee@1234"),
    )
    service, _users, _permissions = build_user_management_service(
        tenant_id=tenant_id,
        user_repository=users,
    )
    fake_session = FakeSession()
    app.dependency_overrides[get_current_user] = lambda: admin_user
    app.dependency_overrides[get_permission_service] = lambda: FakeRBACPermissionService(True)
    app.dependency_overrides[get_user_management_service] = lambda: service
    app.dependency_overrides[get_db_session] = lambda: fake_session

    try:
        response = TestClient(app).post("/api/v1/users", json=user_payload())
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 409
    assert fake_session.rolled_back is True


def test_create_user_integrity_error_returns_409(
    tenant_context: tuple[uuid.UUID, CurrentUser],
) -> None:
    tenant_id, admin_user = tenant_context
    service, _users, _permissions = build_user_management_service(
        tenant_id=tenant_id,
        user_repository=IntegrityErrorUserRepository(),
    )
    fake_session = FakeSession()
    app.dependency_overrides[get_current_user] = lambda: admin_user
    app.dependency_overrides[get_permission_service] = lambda: FakeRBACPermissionService(True)
    app.dependency_overrides[get_user_management_service] = lambda: service
    app.dependency_overrides[get_db_session] = lambda: fake_session

    try:
        response = TestClient(app).post("/api/v1/users", json=user_payload())
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 409
    assert response.json()["detail"] == "User email already exists"
    assert fake_session.committed is False
    assert fake_session.rolled_back is True


def test_role_binding_failure_rolls_back_transaction(
    tenant_context: tuple[uuid.UUID, CurrentUser],
) -> None:
    tenant_id, admin_user = tenant_context
    permissions = FakePermissionRepository(tenant_id, fail_assign=True)
    service, _users, _permissions = build_user_management_service(
        tenant_id=tenant_id,
        permission_repository=permissions,
    )
    fake_session = FakeSession()
    app.dependency_overrides[get_current_user] = lambda: admin_user
    app.dependency_overrides[get_permission_service] = lambda: FakeRBACPermissionService(True)
    app.dependency_overrides[get_user_management_service] = lambda: service
    app.dependency_overrides[get_db_session] = lambda: fake_session

    with pytest.raises(RuntimeError, match="role binding failed"):
        try:
            TestClient(app).post("/api/v1/users", json=user_payload())
        finally:
            app.dependency_overrides.clear()

    assert fake_session.committed is False
    assert fake_session.rolled_back is True


def test_user_list_is_limited_to_current_tenant(
    tenant_context: tuple[uuid.UUID, CurrentUser],
) -> None:
    tenant_id, admin_user = tenant_context
    other_tenant_id = uuid.UUID("00000000-0000-0000-0000-000000000099")
    users = FakeUserRepository()
    users.users_by_key[(tenant_id, "alpha@example.com")] = FakeUser(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        email="alpha@example.com",
        display_name="Alpha User",
        hashed_password="hash",
    )
    users.users_by_key[(other_tenant_id, "beta@example.com")] = FakeUser(
        id=uuid.uuid4(),
        tenant_id=other_tenant_id,
        email="beta@example.com",
        display_name="Beta User",
        hashed_password="hash",
    )
    service, _users, _permissions = build_user_management_service(
        tenant_id=tenant_id,
        user_repository=users,
    )
    app.dependency_overrides[get_current_user] = lambda: admin_user
    app.dependency_overrides[get_permission_service] = lambda: FakeRBACPermissionService(True)
    app.dependency_overrides[get_user_management_service] = lambda: service

    try:
        response = TestClient(app).get("/api/v1/users")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert [user["email"] for user in body] == ["alpha@example.com"]
    assert "hashed_password" not in body[0]


def test_auth_me_returns_only_current_user(
    tenant_context: tuple[uuid.UUID, CurrentUser],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, current_user = tenant_context
    other_user = FakeUser(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        email="other@example.com",
        display_name="Other User",
        hashed_password="hash",
    )
    me = FakeUser(
        id=current_user.id,
        tenant_id=tenant_id,
        email="me@example.com",
        display_name="Current User",
        hashed_password="hash",
        is_superuser=True,
    )
    users = FakeUserRepository(
        users_by_key={
            (tenant_id, other_user.email): other_user,
            (tenant_id, me.email): me,
        }
    )

    class FakeUserRepositoryFactory:
        def __init__(self, _session: object) -> None:
            self.repository = users

        async def get(self, tenant_id: uuid.UUID, user_id: uuid.UUID) -> FakeUser | None:
            return await self.repository.get(tenant_id, user_id)

    monkeypatch.setattr(auth_router, "UserRepository", FakeUserRepositoryFactory)
    app.dependency_overrides[get_current_user] = lambda: current_user
    app.dependency_overrides[get_db_session] = lambda: object()

    try:
        response = TestClient(app).get("/api/v1/auth/me")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(current_user.id)
    assert body["tenant_id"] == str(tenant_id)
    assert body["email"] == "me@example.com"
    assert body["is_superuser"] is True
    assert "hashed_password" not in body
