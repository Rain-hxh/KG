"""
模块名称：数据库会话模块

职责：创建异步数据库引擎和 FastAPI 数据库会话依赖。

主要能力：
- 根据 settings.database_url 创建 AsyncEngine。
- 提供 AsyncSessionLocal 工厂。
- 为 FastAPI 路由提供 get_db_session 依赖。

依赖：SQLAlchemy AsyncSession、核心配置 settings。

不负责内容：
- 不负责执行 migration。
- 不负责提交业务事务策略。
- 不负责 OGX 调用、RAG、文件上传或权限判断。
"""

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings


engine = create_async_engine(settings.database_url, pool_pre_ping=True)
AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """提供一次请求作用域的异步数据库会话。

    返回 AsyncSession 生成器；调用方负责在业务成功后提交事务。
    """

    async with AsyncSessionLocal() as session:
        yield session
