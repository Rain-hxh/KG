"""
模块名称：租户 Schema 模块

职责：声明租户 API 和初始化场景使用的 Pydantic 数据结构。

主要能力：
- 描述租户创建输入。
- 描述租户读取输出。

依赖：Pydantic。

不负责内容：
- 不负责租户创建逻辑。
- 不负责 tenant 隔离判断。
- 不负责 OGX 调用、RAG、文件上传或数据库迁移。
"""

from pydantic import BaseModel, ConfigDict


class TenantBase(BaseModel):
    """租户基础字段结构。"""

    name: str
    slug: str
    status: str = "active"


class TenantCreate(TenantBase):
    """租户创建请求结构。"""

    pass


class TenantRead(TenantBase):
    """租户读取响应结构。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
