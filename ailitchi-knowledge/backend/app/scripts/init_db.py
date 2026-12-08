from __future__ import annotations

import asyncio
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.session import AsyncSessionLocal
from app.modules.auth.repository import UserRepository
from app.modules.auth.service import AuthService
from app.modules.permission.repository import PermissionRepository
from app.modules.permission.service import SUPER_ADMIN, PermissionService
from app.modules.tenant.repository import TenantRepository
from app.modules.tenant.service import TenantService


async def seed_identity_permission_data(
    *,
    session: AsyncSession | None = None,
    tenant_repository: Any | None = None,
    user_repository: Any | None = None,
    permission_repository: Any | None = None,
    tenant_name: str | None = None,
    tenant_slug: str | None = None,
    admin_email: str | None = None,
    admin_password: str | None = None,
    admin_display_name: str | None = None,
) -> dict[str, Any]:
    owns_session = session is None and any(
        repository is None
        for repository in (tenant_repository, user_repository, permission_repository)
    )

    if owns_session:
        async with AsyncSessionLocal() as managed_session:
            result = await seed_identity_permission_data(
                session=managed_session,
                tenant_name=tenant_name,
                tenant_slug=tenant_slug,
                admin_email=admin_email,
                admin_password=admin_password,
                admin_display_name=admin_display_name,
            )
            await managed_session.commit()
            return result

    if session is not None:
        tenant_repository = tenant_repository or TenantRepository(session)
        user_repository = user_repository or UserRepository(session)
        permission_repository = permission_repository or PermissionRepository(session)

    if tenant_repository is None or user_repository is None or permission_repository is None:
        raise ValueError("A session or all repositories must be provided")

    tenant_service = TenantService(tenant_repository)
    auth_service = AuthService(user_repository)
    permission_service = PermissionService(permission_repository)

    tenant = await tenant_service.get_or_create_default_tenant(
        name=tenant_name or settings.default_tenant_name,
        slug=tenant_slug or settings.default_tenant_slug,
    )
    permissions_by_code = await permission_service.ensure_base_permissions()
    roles_by_code = await permission_service.ensure_system_roles(tenant.id, permissions_by_code)
    admin_user = await auth_service.get_or_create_admin_user(
        tenant_id=tenant.id,
        email=admin_email or settings.default_admin_email,
        password=admin_password or settings.default_admin_password,
        display_name=admin_display_name or settings.default_admin_display_name,
    )
    await permission_service.assign_role_to_user(
        tenant_id=tenant.id,
        user_id=admin_user.id,
        role_id=roles_by_code[SUPER_ADMIN].id,
    )

    return {
        "tenant": tenant,
        "admin_user": admin_user,
        "roles": roles_by_code,
        "permissions": permissions_by_code,
    }


async def main() -> None:
    await seed_identity_permission_data()
    print("Database identity and permission seed completed.")


if __name__ == "__main__":
    asyncio.run(main())
