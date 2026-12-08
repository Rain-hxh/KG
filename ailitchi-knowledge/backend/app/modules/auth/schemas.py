"""
模块名称：认证接口 Schema 模块

职责：声明认证与用户身份相关的 Pydantic 数据结构。

主要能力：
- 描述用户读取结构。
- 描述当前用户上下文和 token 响应结构。

依赖：Pydantic。

不负责内容：
- 不负责认证逻辑。
- 不负责 RBAC 权限计算。
- 不负责 OGX 调用、RAG、文件上传或数据库迁移。
"""

from pydantic import BaseModel, ConfigDict, Field, field_validator


class UserBase(BaseModel):
    """用户对外展示的基础字段。

    输入输出用于 API schema 组合；不包含密码哈希。
    """

    email: str
    display_name: str
    is_active: bool = True
    is_superuser: bool = False


class UserRead(UserBase):
    """用户读取响应对象。

    输出用户 ID 与 tenant_id，供 API 返回或当前用户上下文复用。
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    tenant_id: str


def serialize_user(user) -> UserRead:
    """Serialize a user object without exposing password fields."""

    return UserRead(
        id=str(user.id),
        tenant_id=str(user.tenant_id),
        email=user.email,
        display_name=user.display_name,
        is_active=user.is_active,
        is_superuser=user.is_superuser,
    )


class UserCreate(BaseModel):
    """管理员创建内网员工账号的请求结构。"""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=1, max_length=255)
    display_name: str = Field(min_length=1, max_length=255)
    initial_password: str = Field(min_length=12, max_length=128)

    @field_validator("email")
    @classmethod
    def email_must_be_lowercase(cls, value: str) -> str:
        """规范化邮箱，避免同租户大小写绕过重复检查。"""

        normalized = value.strip().lower()
        if not normalized:
            raise ValueError("email must not be blank")
        return normalized

    @field_validator("display_name")
    @classmethod
    def display_name_must_not_be_blank(cls, value: str) -> str:
        """规范化展示名，避免空白字符串进入用户资料。"""

        normalized = value.strip()
        if not normalized:
            raise ValueError("display_name must not be blank")
        return normalized


class CurrentUser(UserRead):
    """当前用户上下文响应结构。

    permissions 预留给 API 层展示权限集合；实际权限判断仍由 RBAC 服务完成。
    """

    permissions: list[str] = Field(default_factory=list)


class LoginRequest(BaseModel):
    """登录请求结构。

    tenant_slug 来源为登录表单输入，用于定位租户边界；email/password 是用户凭据。
    不包含外部系统 ID，也不承载权限信息。
    """

    tenant_slug: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1)


class Token(BaseModel):
    """登录成功后的 token 响应结构。"""

    access_token: str
    token_type: str = "bearer"


class TokenData(BaseModel):
    """token 解码后的基础载荷结构。"""

    subject: str
    tenant_id: str
    token_type: str


class UserResourceDocumentRead(BaseModel):
    """One effectively retrievable document for a user."""

    id: str
    title: str


class UserResourceAccessRead(BaseModel):
    """Effective retrieval access grouped by knowledge base."""

    knowledge_base_id: str
    knowledge_base_name: str
    all_documents: bool
    documents: list[UserResourceDocumentRead] = Field(default_factory=list)
