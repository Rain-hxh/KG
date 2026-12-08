"""
模块名称：组织架构 Schema 模块

职责：声明部门和用户部门关系的 Pydantic 数据结构。

主要能力：
- 描述部门创建输入和读取输出。
- 描述用户部门关系读取输出。

依赖：Pydantic。

不负责内容：
- 不负责部门创建逻辑。
- 不负责权限或知识库可见性计算。
- 不负责 OGX 调用、RAG、文件上传或数据库迁移。
"""

from pydantic import BaseModel, ConfigDict


class DepartmentBase(BaseModel):
    """部门基础字段结构。"""

    name: str
    parent_id: str | None = None
    path: str = "/"
    sort_order: int = 0


class DepartmentCreate(DepartmentBase):
    """部门创建请求结构。"""

    pass


class DepartmentRead(DepartmentBase):
    """部门读取响应结构。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    tenant_id: str


class UserDepartmentRead(BaseModel):
    """用户部门关系读取响应结构。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    tenant_id: str
    user_id: str
    department_id: str
