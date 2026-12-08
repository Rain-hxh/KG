"""
模块名称：Retrieval REST API 路由模块

职责：将最小 Retrieval Search 服务暴露为 FastAPI REST 接口。

主要能力：
- 提供 POST /api/v1/retrieval/search。
- 复用现有 Bearer JWT 当前用户依赖。
- 注入 KnowledgeService、PermissionService、FilterCompiler、RetrievalAdapter 和 DefensiveValidator。
- 将业务层资源不存在和不可检索状态映射为稳定 HTTP 响应。

依赖：FastAPI、Knowledge router dependencies、OGXClient、RetrievalAdapter、RetrievalService。

不负责内容：
- 不实现 RAG Chat、LLM、数据库迁移或前端。
- 不直接构造 OGX HTTP 请求。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.modules.knowledge.repository import KnowledgeRepository
from app.modules.knowledge.router import (
    CurrentUser,
    get_current_user,
    get_knowledge_service,
    get_permission_service,
)
from app.modules.knowledge.service import KnowledgeService
from app.modules.ogx_adapter.client import OGXClient
from app.modules.ogx_adapter.exceptions import OGXAdapterError
from app.modules.ogx_adapter.retrieval_adapter import RetrievalAdapter
from app.modules.permission.service import PermissionService
from app.modules.retrieval.filter_compiler import FilterCompiler
from app.modules.retrieval.schemas import RetrievalSearchRequest, RetrievalSearchResponse
from app.modules.retrieval.service import KnowledgeBaseNotSearchableError, RetrievalService
from app.modules.retrieval.validator import DefensiveValidator


router = APIRouter(prefix="/api/v1/retrieval", tags=["retrieval"])


async def get_retrieval_adapter() -> RetrievalAdapter:
    """构造 RetrievalAdapter 依赖。

    OGXClient 使用项目现有 settings，OGX base_url/api_key 均来自配置。
    """

    return RetrievalAdapter(OGXClient())


async def get_filter_compiler() -> FilterCompiler:
    """构造 FilterCompiler 依赖。"""

    return FilterCompiler()


async def get_defensive_validator(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    permission_service: Annotated[PermissionService, Depends(get_permission_service)],
) -> DefensiveValidator:
    """构造 DefensiveValidator 依赖。

    session 是当前请求数据库会话；validator 只做只读 DB 状态和 ACL 二次校验。
    """

    return DefensiveValidator(
        knowledge_repository=KnowledgeRepository(session),
        permission_service=permission_service,
    )


async def get_retrieval_service(
    knowledge_service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    permission_service: Annotated[PermissionService, Depends(get_permission_service)],
    filter_compiler: Annotated[FilterCompiler, Depends(get_filter_compiler)],
    retrieval_adapter: Annotated[RetrievalAdapter, Depends(get_retrieval_adapter)],
    defensive_validator: Annotated[DefensiveValidator, Depends(get_defensive_validator)],
) -> RetrievalService:
    """构造 RetrievalService 依赖。"""

    return RetrievalService(
        knowledge_service=knowledge_service,
        permission_service=permission_service,
        filter_compiler=filter_compiler,
        retrieval_adapter=retrieval_adapter,
        defensive_validator=defensive_validator,
    )


@router.post("/search", response_model=RetrievalSearchResponse)
async def search_retrieval(
    payload: RetrievalSearchRequest,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[RetrievalService, Depends(get_retrieval_service)],
) -> RetrievalSearchResponse:
    """执行当前租户内知识库检索 API。

    payload 不接受 tenant_id 或 vector_store_id；租户与用户只来自 Bearer JWT。
    """

    try:
        return await service.search(
            tenant_id=current_user.tenant_id,
            current_user_id=current_user.id,
            knowledge_base_id=payload.knowledge_base_id,
            document_ids=payload.document_ids,
            query=payload.query,
            top_k=payload.top_k,
        )
    except ValueError as exc:
        if isinstance(exc, KnowledgeBaseNotSearchableError):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Knowledge base is not searchable yet",
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Resource not found",
        ) from exc
    except OGXAdapterError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="OGX search failed",
        ) from exc
