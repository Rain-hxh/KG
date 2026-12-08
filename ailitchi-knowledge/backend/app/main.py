"""
模块名称：FastAPI 应用入口模块

职责：创建 Ailitchi Knowledge 后端应用并注册路由。

主要能力：
- 初始化 FastAPI app。
- 注册 Auth REST API。
- 注册 Knowledge REST API。
- 注册 Retrieval REST API。
- 注册 RAG Chat REST API。
- 提供 /health 健康检查。

依赖：FastAPI、核心配置、Auth router、Knowledge router、Retrieval router、RAG Chat router。

不负责内容：
- 不负责数据库迁移。
- 不负责 OGX 调用、RAG、文件上传或 Agent。
- 不负责前端页面渲染。
"""

from fastapi import FastAPI

from app.core.config import settings
from app.modules.acl.router import router as acl_router
from app.modules.auth.router import router as auth_router
from app.modules.auth.user_router import router as user_router
from app.modules.knowledge.router import router as knowledge_router
from app.modules.rag_chat.router import router as rag_chat_router
from app.modules.retrieval.router import router as retrieval_router


app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    description="Ailitchi Knowledge enterprise AI knowledge platform backend.",
)

app.include_router(auth_router)
app.include_router(user_router)
app.include_router(acl_router)
app.include_router(knowledge_router)
app.include_router(retrieval_router)
app.include_router(rag_chat_router)


@app.get("/health", tags=["system"])
async def health_check() -> dict[str, str]:
    """返回服务健康状态。

    输出固定健康检查结构；不检查数据库或外部依赖连通性。
    """

    return {
        "status": "ok",
        "service": "ailitchi-backend",
    }
