"""
模块名称：组织架构路由模块

职责：预留组织架构相关 REST API 的路由边界。

主要能力：
- 提供 /organization 路由分组。

依赖：FastAPI APIRouter。

不负责内容：
- 当前不实现组织管理接口。
- 不负责 RBAC 授权策略。
- 不负责 OGX 调用、RAG、文件上传或数据库迁移。
"""

from fastapi import APIRouter

router = APIRouter(prefix="/organization", tags=["organization"])
