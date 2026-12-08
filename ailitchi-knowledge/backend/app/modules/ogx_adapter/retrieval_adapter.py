"""
模块名称：OGX Retrieval Adapter 模块

职责：封装 OGX VectorStore Search API 的最小调用能力。

主要能力：
- 调用 OGX VectorStore Search 接口。
- 将 Ailitchi 检索参数转换为 OGX 请求体。
- 将 OGX search response 标准化为 RetrievalSearchResult。

依赖：OGXClient、RetrievalContent、RetrievalSearchResult。

不负责内容：
- 不负责 ACL、RBAC、ABAC 或租户权限判断。
- 不负责 Retrieval API、RAG Chat、LLM、Reranker 或前端。
- 不负责数据库模型、迁移或 Knowledge 业务状态流转。
- 不修改 OGX Core。
"""

from __future__ import annotations

from typing import Any

from app.modules.ogx_adapter.client import OGXClient
from app.modules.ogx_adapter.types import RetrievalContent, RetrievalSearchResult


class RetrievalAdapter:
    """OGX VectorStore Search 最小适配器。

    输入为 VectorStore ID 和检索参数；输出为标准化 RetrievalSearchResult 列表。
    本类只封装 OGX Search 通信，不解释 ACL filter，也不处理业务权限。
    """

    def __init__(self, client: OGXClient) -> None:
        self.client = client

    async def search(
        self,
        vector_store_id: str,
        query: str | list[str],
        *,
        filters: dict[str, Any] | None = None,
        max_num_results: int = 10,
        ranking_options: dict[str, Any] | None = None,
        rewrite_query: bool = False,
        search_mode: str = "vector",
    ) -> list[RetrievalSearchResult]:
        """搜索 OGX VectorStore 并返回标准化命中结果。

        vector_store_id 是 OGX VectorStore 外部系统 ID；query 是必填检索文本或文本列表。
        filters/ranking_options 为 None 时不传给 OGX；max_num_results 支持 1 到 50。
        OGX HTTP 或网络错误由 OGXClient 统一抛出 OGXAdapterError 子类。
        """

        if not vector_store_id:
            raise ValueError("vector_store_id is required")
        if not query:
            raise ValueError("query is required")
        if max_num_results < 1 or max_num_results > 50:
            raise ValueError("max_num_results must be between 1 and 50")

        request_body: dict[str, Any] = {
            "query": query,
            "max_num_results": max_num_results,
            "rewrite_query": rewrite_query,
            "search_mode": search_mode,
        }
        if filters is not None:
            request_body["filters"] = filters
        if ranking_options is not None:
            request_body["ranking_options"] = ranking_options

        response = self.client.post(
            f"/v1/vector_stores/{vector_store_id}/search",
            json_body=request_body,
        )
        return self._to_search_results(response)

    def _to_search_results(self, response: dict[str, Any]) -> list[RetrievalSearchResult]:
        """将 OGX search response 转换为内部标准类型列表。"""

        data = response.get("data", [])
        if not isinstance(data, list):
            return []
        return [self._to_search_result(item) for item in data if isinstance(item, dict)]

    def _to_search_result(self, item: dict[str, Any]) -> RetrievalSearchResult:
        """将单个 OGX search data item 转换为 RetrievalSearchResult。"""

        return RetrievalSearchResult(
            file_id=str(item.get("file_id", "")),
            filename=str(item.get("filename", "")),
            score=float(item.get("score", 0.0)),
            attributes=self._to_attributes(item.get("attributes")),
            content=self._to_content(item.get("content")),
        )

    def _to_attributes(self, attributes: object) -> dict[str, str | int | float | bool | None]:
        """标准化 OGX attributes。

        attributes 是 OGX 命中元数据；只保留 JSON 标量，避免把嵌套原始响应泄漏给业务层。
        """

        if not isinstance(attributes, dict):
            return {}

        normalized: dict[str, str | int | float | bool | None] = {}
        for key, value in attributes.items():
            if value is None or isinstance(value, (str, int, float, bool)):
                normalized[str(key)] = value
        return normalized

    def _to_content(self, content: object) -> tuple[RetrievalContent, ...]:
        """标准化 OGX content 数组，只保留 type 与 text。"""

        if not isinstance(content, list):
            return ()

        normalized: list[RetrievalContent] = []
        for item in content:
            if not isinstance(item, dict):
                continue
            normalized.append(
                RetrievalContent(
                    type=str(item.get("type", "")),
                    text=str(item.get("text", "")),
                )
            )
        return tuple(normalized)
