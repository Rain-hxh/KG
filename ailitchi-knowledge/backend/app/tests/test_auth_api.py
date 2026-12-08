"""
模块名称：认证 API 测试模块

职责：验证最小登录接口的认证结果与失败语义。

主要能力：
- 使用 FastAPI TestClient 调用真实路由。
- 使用内存仓储隔离数据库，只验证 Router -> Service 边界。
- 校验登录成功 token 与认证失败状态码。

不负责内容：
- 不测试 /auth/me。
- 不测试 Knowledge、OGX、Expert、Retrieval 模块。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.security import decode_access_token
from app.main import app
from app.modules.auth.service import AuthService


@dataclass
class FakeTenant:
    """测试用租户对象。

    id 来源为测试内显式生成的 UUID，用于模拟数据库 tenants.id。
    status 用于覆盖 active / inactive 两种登录状态判断。
    """

    id: uuid.UUID
    slug: str
    status: str = "active"


@dataclass
class FakeUser:
    """测试用用户对象。

    id 来源为测试内显式生成的 UUID，用于模拟数据库 users.id。
    hashed_password 必须由 AuthService.hash_password 生成，避免重复实现密码算法。
    """

    id: uuid.UUID
    tenant_id: uuid.UUID
    email: str
    hashed_password: str
    is_active: bool = True


class FakeTenantRepository:
    """测试用租户仓储。

    输入 slug，输出内存中的 FakeTenant；保持与 TenantRepository.get_by_slug 相同的边界。
    """

    def __init__(self) -> None:
        """初始化内存租户索引。"""

        self.tenants_by_slug: dict[str, FakeTenant] = {}

    async def get_by_slug(self, slug: str) -> FakeTenant | None:
        """按 slug 返回租户或 None。"""

        return self.tenants_by_slug.get(slug)


class FakeUserRepository:
    """测试用用户仓储。

    输入 tenant_id/email，输出内存中的 FakeUser；保持与 UserRepository.get_by_email 相同的边界。
    """

    def __init__(self) -> None:
        """初始化内存用户索引。"""

        self.users_by_key: dict[tuple[uuid.UUID, str], FakeUser] = {}

    async def get_by_email(self, tenant_id: uuid.UUID, email: str) -> FakeUser | None:
        """按租户与邮箱返回用户或 None。"""

        return self.users_by_key.get((tenant_id, email.lower()))


@pytest.fixture
def auth_api_context() -> tuple[TestClient, FakeTenantRepository, FakeUserRepository]:
    """构造登录接口测试上下文。

    FastAPI dependency_overrides 在测试结束后清理，避免影响 Knowledge API 测试。
    """

    from app.modules.auth import router as auth_router

    get_tenant_repository = getattr(auth_router, "get_tenant_repository", None)
    get_auth_service = getattr(auth_router, "get_auth_service", None)
    assert callable(get_tenant_repository), "auth router must expose get_tenant_repository"
    assert callable(get_auth_service), "auth router must expose get_auth_service"

    tenant_repository = FakeTenantRepository()
    user_repository = FakeUserRepository()
    auth_service = AuthService(user_repository)  # 认证算法与 JWT 生成来自生产 AuthService。

    app.dependency_overrides[get_tenant_repository] = lambda: tenant_repository
    app.dependency_overrides[get_auth_service] = lambda: auth_service

    try:
        yield TestClient(app), tenant_repository, user_repository
    finally:
        app.dependency_overrides.clear()


def add_active_admin(
    tenant_repository: FakeTenantRepository,
    user_repository: FakeUserRepository,
) -> tuple[FakeTenant, FakeUser]:
    """向测试仓储写入默认租户与管理员。"""

    tenant = FakeTenant(id=uuid.uuid4(), slug="default", status="active")
    user = FakeUser(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        email="admin@example.com",
        hashed_password=AuthService.hash_password("Admin@123456"),
        is_active=True,
    )
    tenant_repository.tenants_by_slug[tenant.slug] = tenant
    user_repository.users_by_key[(tenant.id, user.email)] = user
    return tenant, user


def login_payload(**overrides: Any) -> dict[str, str]:
    """返回最小登录请求体，并允许测试覆盖单个字段。"""

    payload = {
        "tenant_slug": "default",
        "email": "admin@example.com",
        "password": "Admin@123456",
    }
    payload.update(overrides)
    return payload


def test_login_with_correct_credentials_returns_access_token(
    auth_api_context: tuple[TestClient, FakeTenantRepository, FakeUserRepository],
) -> None:
    """正确账号密码登录成功并返回包含用户和租户 ID 的 JWT。"""

    client, tenant_repository, user_repository = auth_api_context
    tenant, user = add_active_admin(tenant_repository, user_repository)

    response = client.post("/api/v1/auth/login", json=login_payload())

    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    token_payload = decode_access_token(body["access_token"])
    assert token_payload.subject == str(user.id)
    assert token_payload.tenant_id == str(tenant.id)
    assert token_payload.token_type == "access"


def test_login_with_wrong_password_returns_401(
    auth_api_context: tuple[TestClient, FakeTenantRepository, FakeUserRepository],
) -> None:
    """错误密码返回统一 401。"""

    client, tenant_repository, user_repository = auth_api_context
    add_active_admin(tenant_repository, user_repository)

    response = client.post("/api/v1/auth/login", json=login_payload(password="wrong"))

    assert response.status_code == 401


@pytest.mark.parametrize(
    "payload",
    [
        login_payload(tenant_slug="missing"),
        login_payload(email="missing@example.com"),
    ],
)
def test_login_with_missing_tenant_or_user_returns_401(
    auth_api_context: tuple[TestClient, FakeTenantRepository, FakeUserRepository],
    payload: dict[str, str],
) -> None:
    """不存在 tenant 或用户均返回统一 401。"""

    client, tenant_repository, user_repository = auth_api_context
    add_active_admin(tenant_repository, user_repository)

    response = client.post("/api/v1/auth/login", json=payload)

    assert response.status_code == 401
