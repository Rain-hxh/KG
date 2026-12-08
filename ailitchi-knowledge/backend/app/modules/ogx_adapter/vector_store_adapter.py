"""
模块名称：OGX VectorStore Adapter 模块

职责：封装 OGX VectorStore API 的最小调用能力。

主要能力：
- 创建 OGX VectorStore。
- 查询 OGX VectorStore。
- 删除 OGX VectorStore。
- 将 OGX 原始响应转换为 Ailitchi 内部最小类型。

依赖：OGXClient、OGXVectorStore。

不负责内容：
- 不负责 Ailitchi KnowledgeBase 创建或权限判断。
- 不负责文件上传、Retrieval、RAG、Agent、Audit 或前端。
- 不修改 OGX Core。
"""

from __future__ import annotations

from typing import Any

from app.modules.ogx_adapter.client import OGXClient
from app.modules.ogx_adapter.types import OGXVectorStore


class VectorStoreAdapter:
    """OGX VectorStore API 最小适配器。

    输入为 VectorStore 名称和 metadata；输出为 OGXVectorStore。
    本类只封装 OGX API，不处理企业侧业务事务。
    """

    def __init__(self, client: OGXClient) -> None:
        self.client = client

    def create_vector_store(self, *, name: str, metadata: dict[str, Any]) -> OGXVectorStore:
        """创建 OGX VectorStore。

        name 是 OGX VectorStore 名称；metadata 保存 Ailitchi 映射信息。
        成功返回 OGXVectorStore；失败由 OGXClient 转换为统一异常。
        """

        response = self.client.post(
            "/v1/vector_stores",
            json_body={
                "name": name,
                "metadata": metadata,
            },
        )
        return self._to_vector_store(response)

    def get_vector_store(self, ogx_vector_store_id: str) -> OGXVectorStore:
        """查询 OGX VectorStore。

        ogx_vector_store_id 是 OGX 返回的 VectorStore ID。
        """

        response = self.client.get(f"/v1/vector_stores/{ogx_vector_store_id}")
        return self._to_vector_store(response)

    def delete_vector_store(self, ogx_vector_store_id: str) -> OGXVectorStore:
        """删除 OGX VectorStore。

        V1 仅封装 API；是否异步调度由业务服务决定。
        """

        response = self.client.delete(f"/v1/vector_stores/{ogx_vector_store_id}")
        return self._to_vector_store(response)

    def _to_vector_store(self, response: dict[str, Any]) -> OGXVectorStore:
        """将 OGX VectorStore 响应转换为内部类型。"""

        return OGXVectorStore(
            id=str(response["id"]),
            name=response.get("name"),
            status=response.get("status"),
            deleted=bool(response.get("deleted", False)),
            raw=response,
        )
