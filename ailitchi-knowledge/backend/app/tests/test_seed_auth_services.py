import asyncio
import uuid
from dataclasses import dataclass, field

from app.modules.auth.service import AuthService
from app.modules.permission.service import TENANT_ADMIN, PermissionService
from app.scripts.init_db import seed_identity_permission_data

MANAGE_ACL = "knowledge_base:manage_acl"


@dataclass
class FakeTenant:
    id: uuid.UUID
    name: str
    slug: str
    status: str = "active"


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
    name: str
    description: str | None = None
    is_system: bool = False
    permission_codes: set[str] = field(default_factory=set)


@dataclass
class FakePermission:
    id: uuid.UUID
    code: str
    name: str
    resource: str
    action: str
    description: str | None = None


class FakeTenantRepository:
    def __init__(self) -> None:
        self.tenants_by_slug: dict[str, FakeTenant] = {}

    async def get_by_slug(self, slug: str) -> FakeTenant | None:
        return self.tenants_by_slug.get(slug)

    async def create(self, name: str, slug: str, status: str = "active") -> FakeTenant:
        tenant = FakeTenant(id=uuid.uuid4(), name=name, slug=slug, status=status)
        self.tenants_by_slug[slug] = tenant
        return tenant


class FakeUserRepository:
    def __init__(self) -> None:
        self.users_by_key: dict[tuple[uuid.UUID, str], FakeUser] = {}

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


class FakePermissionRepository:
    def __init__(self) -> None:
        self.permissions_by_code: dict[str, FakePermission] = {}
        self.roles_by_key: dict[tuple[uuid.UUID, str], FakeRole] = {}
        self.role_permission_links: set[tuple[uuid.UUID, uuid.UUID]] = set()
        self.role_permission_assignment_events: list[tuple[uuid.UUID, uuid.UUID]] = []

    async def get_permission_by_code(self, code: str) -> FakePermission | None:
        return self.permissions_by_code.get(code)

    async def create_permission(
        self,
        code: str,
        name: str,
        resource: str,
        action: str,
        description: str | None = None,
    ) -> FakePermission:
        permission = FakePermission(
            id=uuid.uuid4(),
            code=code,
            name=name,
            resource=resource,
            action=action,
            description=description,
        )
        self.permissions_by_code[code] = permission
        return permission

    async def get_role_by_code(self, tenant_id: uuid.UUID, code: str) -> FakeRole | None:
        return self.roles_by_key.get((tenant_id, code))

    async def create_role(
        self,
        tenant_id: uuid.UUID,
        code: str,
        name: str,
        description: str | None = None,
        is_system: bool = False,
    ) -> FakeRole:
        role = FakeRole(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            code=code,
            name=name,
            description=description,
            is_system=is_system,
        )
        self.roles_by_key[(tenant_id, code)] = role
        return role

    async def assign_permission_to_role(
        self,
        tenant_id: uuid.UUID,
        role_id: uuid.UUID,
        permission_id: uuid.UUID,
    ) -> None:
        role = next(role for role in self.roles_by_key.values() if role.id == role_id)
        permission = next(
            permission for permission in self.permissions_by_code.values() if permission.id == permission_id
        )
        role.permission_codes.add(permission.code)
        self.role_permission_links.add((role_id, permission_id))
        self.role_permission_assignment_events.append((role_id, permission_id))

    async def user_has_permission(self, tenant_id: uuid.UUID, user_id: uuid.UUID, code: str) -> bool:
        return False

    async def assign_role_to_user(
        self,
        tenant_id: uuid.UUID,
        user_id: uuid.UUID,
        role_id: uuid.UUID,
    ) -> None:
        return None


async def run_seed_once() -> tuple[FakeTenantRepository, FakeUserRepository, FakePermissionRepository]:
    tenant_repository = FakeTenantRepository()
    user_repository = FakeUserRepository()
    permission_repository = FakePermissionRepository()

    await seed_identity_permission_data(
        tenant_repository=tenant_repository,
        user_repository=user_repository,
        permission_repository=permission_repository,
        tenant_name="Default Tenant",
        tenant_slug="default",
        admin_email="admin@example.com",
        admin_password="Admin@123456",
        admin_display_name="Default Admin",
    )
    await seed_identity_permission_data(
        tenant_repository=tenant_repository,
        user_repository=user_repository,
        permission_repository=permission_repository,
        tenant_name="Default Tenant",
        tenant_slug="default",
        admin_email="admin@example.com",
        admin_password="Admin@123456",
        admin_display_name="Default Admin",
    )
    return tenant_repository, user_repository, permission_repository


def test_seed_creates_default_admin_and_is_idempotent() -> None:
    tenant_repository, user_repository, permission_repository = asyncio.run(run_seed_once())

    assert len(tenant_repository.tenants_by_slug) == 1
    assert len(user_repository.users_by_key) == 1
    assert len(permission_repository.roles_by_key) == 4
    assert len(permission_repository.permissions_by_code) >= 10
    assert MANAGE_ACL in permission_repository.permissions_by_code

    tenant = tenant_repository.tenants_by_slug["default"]
    admin = user_repository.users_by_key[(tenant.id, "admin@example.com")]
    assert admin.is_superuser is True
    assert admin.tenant_id == tenant.id

    tenant_admin_role = permission_repository.roles_by_key[(tenant.id, TENANT_ADMIN)]
    user_role = permission_repository.roles_by_key[(tenant.id, "USER")]
    assert MANAGE_ACL in tenant_admin_role.permission_codes
    assert MANAGE_ACL not in user_role.permission_codes
    assert sum(1 for code in tenant_admin_role.permission_codes if code == MANAGE_ACL) == 1
    assert sum(
        1
        for role_id, permission_id in permission_repository.role_permission_links
        if role_id == tenant_admin_role.id
        and permission_id == permission_repository.permissions_by_code[MANAGE_ACL].id
    ) == 1
    assert permission_repository.role_permission_assignment_events.count(
        (tenant_admin_role.id, permission_repository.permissions_by_code[MANAGE_ACL].id)
    ) == 2


def test_auth_service_authenticates_only_within_tenant() -> None:
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    user = FakeUser(
        id=uuid.uuid4(),
        tenant_id=tenant_a,
        email="admin@example.com",
        display_name="Admin",
        hashed_password=AuthService.hash_password("Admin@123456"),
    )
    repository = FakeUserRepository()
    repository.users_by_key[(tenant_a, user.email)] = user
    service = AuthService(repository)

    assert asyncio.run(service.authenticate_user(tenant_a, "admin@example.com", "Admin@123456")) == user
    assert asyncio.run(service.authenticate_user(tenant_b, "admin@example.com", "Admin@123456")) is None


def test_permission_service_keeps_permission_checks_tenant_scoped() -> None:
    calls = []

    class RecordingPermissionRepository(FakePermissionRepository):
        async def user_has_permission(self, tenant_id: uuid.UUID, user_id: uuid.UUID, code: str) -> bool:
            calls.append((tenant_id, user_id, code))
            return True

    tenant_id = uuid.uuid4()
    user_id = uuid.uuid4()
    service = PermissionService(RecordingPermissionRepository())

    assert asyncio.run(service.user_has_permission(tenant_id, user_id, "user:read")) is True
    assert calls == [(tenant_id, user_id, "user:read")]
