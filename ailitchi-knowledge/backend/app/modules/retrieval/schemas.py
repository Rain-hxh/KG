"""
模块名称：Retrieval API Schema 模块

职责：声明 Retrieval Search API 使用的 Pydantic 请求和响应结构。

主要能力：
- 描述最小检索请求。
- 描述标准化检索结果响应。
- 禁止客户端传入服务端控制的租户、VectorStore、ACL 或 OGX filter 参数。

依赖：Pydantic。

不负责内容：
- 不负责权限判断。
- 不负责 OGX 调用。
- 不负责 RAG、Chat、LLM、数据库迁移或前端。
"""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class RetrievalSearchRequest(BaseModel):
    """Retrieval Search 请求结构。

    knowledge_base_id 是当前租户内知识库 ID；query 是用户检索文本；top_k 限定 OGX 返回数量。
    tenant_id、vector_store_id、filters、ranking_options 等服务端控制字段禁止由客户端传入。
    """

    model_config = ConfigDict(extra="forbid")

    knowledge_base_id: uuid.UUID
    document_ids: list[uuid.UUID] | None = Field(default=None, min_length=1, max_length=50)
    query: str
    top_k: int = Field(default=10, ge=1, le=50)

    @field_validator("query")
    @classmethod
    def query_must_not_be_blank(cls, value: str) -> str:
        """校验 query strip 后不能为空。"""

        normalized_query = value.strip()
        if not normalized_query:
            raise ValueError("query must not be blank")
        return normalized_query


class RetrievalContentRead(BaseModel):
    """Retrieval 命中文本内容响应结构。"""

    type: str
    text: str


class RetrievalSearchResultRead(BaseModel):
    """Retrieval 单条命中响应结构。

    attributes 保留 OGX Search 返回的标量元数据，供后续 metadata projection 和权限校验使用。
    """

    file_id: str
    filename: str
    score: float
    attributes: dict[str, str | int | float | bool | None]
    content: list[RetrievalContentRead]


class RetrievalSearchResponse(BaseModel):
    """Retrieval Search 响应结构。"""

    knowledge_base_id: str
    query: str
    results: list[RetrievalSearchResultRead] = Field(default_factory=list)
