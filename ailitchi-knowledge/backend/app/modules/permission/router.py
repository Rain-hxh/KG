"""
模块名称：权限路由模块

职责：预留权限管理相关 REST API 的路由边界。

主要能力：
- 提供 /permissions 路由分组。

依赖：FastAPI APIRouter。

不负责内容：
- 当前不实现权限管理接口。
- 不负责知识库 ACL 判断。
- 不负责 OGX 调用、RAG、文件上传或数据库迁移。
"""

from fastapi import APIRouter

router = APIRouter(prefix="/permissions", tags=["permissions"])
