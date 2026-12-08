"""
模块名称：权限 Schema 模块

职责：声明角色、权限和授权请求的 Pydantic 数据结构。

主要能力：
- 描述角色创建与读取结构。
- 描述权限读取结构。
- 描述角色权限和用户角色绑定请求。

依赖：Pydantic。

不负责内容：
- 不负责 RBAC 授权逻辑。
- 不负责资源 ACL 判断。
- 不负责 OGX 调用、RAG、文件上传或数据库迁移。
"""

from pydantic import BaseModel, ConfigDict


class RoleBase(BaseModel):
    """角色基础字段结构。"""

    code: str
    name: str
    description: str | None = None
    is_system: bool = False


class RoleCreate(RoleBase):
    """角色创建请求结构。"""

    pass


class RoleRead(RoleBase):
    """角色读取响应结构。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    tenant_id: str


class PermissionBase(BaseModel):
    """权限基础字段结构。"""

    code: str
    name: str
    resource: str
    action: str
    description: str | None = None


class PermissionRead(PermissionBase):
    """权限读取响应结构。"""

    model_config = ConfigDict(from_attributes=True)

    id: str


class RolePermissionAssign(BaseModel):
    """角色绑定权限的请求结构。

    permission_ids 是要授予角色的权限 ID 集合；不表达资源 ACL。
    """

    permission_ids: list[str]


class UserRoleAssign(BaseModel):
    """用户绑定角色的请求结构。

    role_ids 是要授予用户的角色 ID 集合；租户边界由业务层提供。
    """

    role_ids: list[str]
