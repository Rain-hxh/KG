"""
模块名称：租户路由模块

职责：预留租户相关 REST API 的路由边界。

主要能力：
- 提供 /tenants 路由分组。

依赖：FastAPI APIRouter。

不负责内容：
- 当前不实现租户管理接口。
- 不负责用户、权限或部门管理。
- 不负责 OGX 调用、RAG、文件上传或数据库迁移。
"""

from fastapi import APIRouter

router = APIRouter(prefix="/tenants", tags=["tenants"])
