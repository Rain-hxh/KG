"""
模块名称：认证路由模块

职责：将认证相关能力暴露为 REST API。

主要能力：
- 提供 /auth 路由分组。
- 提供最小登录接口并返回 access token。
- 提供 /auth/me 当前用户资料接口。

依赖：FastAPI APIRouter、数据库会话、TenantRepository、AuthService。

不负责内容：
- 不负责 RBAC 权限判断。
- 不负责 OGX 调用、RAG、文件上传或数据库迁移。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.modules.auth.repository import UserRepository
from app.modules.auth.schemas import LoginRequest, Token, UserRead, serialize_user
from app.modules.auth.service import AuthService
from app.modules.knowledge.router import CurrentUser, get_current_user
from app.modules.tenant.repository import TenantRepository


router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


async def get_tenant_repository(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TenantRepository:
    """构造租户仓储依赖。

    session 来源为请求作用域数据库会话；返回 TenantRepository，供 Router 查询租户边界。
    """

    return TenantRepository(session)


async def get_auth_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthService:
    """构造认证服务依赖。

    session 来源为请求作用域数据库会话；AuthService 内部使用 UserRepository。
    """

    return AuthService(UserRepository(session))


def raise_invalid_credentials() -> None:
    """返回统一认证失败响应。

    所有登录失败状态都映射为同一 401，避免泄露租户或用户是否存在。
    """

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid credentials",
    )


@router.post("/login", response_model=Token)
async def login(
    payload: LoginRequest,
    tenant_repository: Annotated[TenantRepository, Depends(get_tenant_repository)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
) -> Token:
    """用户登录 API。

    payload 包含租户 slug、邮箱和密码；先解析 active 租户，再委托 AuthService 验证用户。
    成功返回 bearer access token；任何认证失败状态统一返回 401。
    """

    # tenant_slug 来自登录请求体，用于限定用户认证的租户边界。
    tenant = await tenant_repository.get_by_slug(payload.tenant_slug)
    # 状态流转：租户缺失或非 active 时立即进入统一认证失败状态。
    if tenant is None or tenant.status != "active":
        raise_invalid_credentials()

    user = await auth_service.authenticate_user(
        tenant_id=tenant.id,
        email=payload.email,
        password=payload.password,
    )
    # 状态流转：用户缺失、停用或密码错误均由 AuthService 收敛为 None。
    if user is None:
        raise_invalid_credentials()

    access_token = auth_service.create_user_access_token(user)
    return Token(access_token=access_token)


@router.get("/me", response_model=UserRead)
async def get_me(
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> UserRead:
    """返回当前登录用户资料，不接受客户端指定 user/tenant。"""

    user = await UserRepository(session).get(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
    )
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid user")
    return serialize_user(user)
