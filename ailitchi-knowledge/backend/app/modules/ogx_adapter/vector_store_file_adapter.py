"""
模块名称：OGX VectorStore File Adapter

模块职责：
负责 Ailitchi Knowledge 与 OGX VectorStore File API 的交互。

主要能力：
- 将 OGX File 绑定到 VectorStore。
- 查询 VectorStoreFile 绑定状态。
- 删除 VectorStoreFile 绑定关系。

不负责：
- 文件上传。
- 文档权限管理。
- KnowledgeBase 或 DocumentVersion 业务状态流转。
- RAG 检索、Agent 或 Audit。

依赖：
- OGXClient
- OGXVectorStoreFile
"""

from __future__ import annotations

from typing import Any

from app.modules.ogx_adapter.client import OGXClient
from app.modules.ogx_adapter.types import OGXVectorStoreFile


class VectorStoreFileAdapter:
    """OGX VectorStoreFile API 最小适配器。

    输入为 OGX VectorStore ID、File ID、metadata 和 attributes；输出为 OGXVectorStoreFile。
    本类只封装 OGX API，不处理企业侧权限、事务或文档状态。
    """

    def __init__(self, client: OGXClient) -> None:
        self.client = client

    def attach_file_to_vector_store(
        self,
        *,
        vector_store_id: str,
        file_id: str,
        metadata: dict[str, Any] | None = None,
        attributes: dict[str, str | int | float | bool] | None = None,
        chunking_strategy: dict[str, Any] | None = None,
    ) -> OGXVectorStoreFile:
        """创建 VectorStore File 绑定关系。

        参数：
        - vector_store_id: OGX VectorStore ID。
        - file_id: OGX File ID。
        - metadata: Ailitchi 到 OGX 的最小映射信息。
        - attributes: 写入 OGX VectorStoreFile 的可检索属性投影。
        - chunking_strategy: DocumentVersion 保存的 OGX chunking 策略。

        返回：
        OGXVectorStoreFile 绑定信息。

        异常：
        OGX 调用失败时由 OGXClient 抛出 OGXAdapterError 子类。
        """

        # metadata 是历史兼容字段；attributes 是 OGX v1.2.2 Search 可返回和过滤的索引投影。
        json_body: dict[str, Any] = {
            "file_id": file_id,
            "metadata": metadata or {},
        }
        if attributes is not None:
            json_body["attributes"] = attributes
        if chunking_strategy and chunking_strategy.get("type"):
            json_body["chunking_strategy"] = chunking_strategy

        response = self.client.post(
            f"/v1/vector_stores/{vector_store_id}/files",
            json_body=json_body,
        )
        return self._to_vector_store_file(response, vector_store_id=vector_store_id, file_id=file_id)

    def get_vector_store_file(
        self,
        *,
        vector_store_id: str,
        vector_store_file_id: str,
    ) -> OGXVectorStoreFile:
        """查询 VectorStore File 绑定关系。

        参数：
        - vector_store_id: OGX VectorStore ID。
        - vector_store_file_id: OGX VectorStoreFile ID。

        返回：
        OGXVectorStoreFile 状态信息。
        """

        response = self.client.get(
            f"/v1/vector_stores/{vector_store_id}/files/{vector_store_file_id}"
        )
        return self._to_vector_store_file(response, vector_store_id=vector_store_id)


    def get_vector_store_file_by_file_id(
        self,
        *,
        vector_store_id: str,
        file_id: str,
    ) -> OGXVectorStoreFile:
        """按 OGX File ID 查询 VectorStoreFile。

        OGX v1.2.2 的 VectorStoreFile 主键就是原始 File ID，因此该接口可用于
        Ailitchi 在 attach transport timeout 后进行 O(1) reconciliation。
        """

        response = self.client.get(f"/v1/vector_stores/{vector_store_id}/files/{file_id}")
        return self._to_vector_store_file(
            response,
            vector_store_id=vector_store_id,
            file_id=file_id,
        )

    def get_vector_store_file_status(
        self,
        *,
        vector_store_id: str,
        vector_store_file_id: str,
    ) -> OGXVectorStoreFile:
        """查询 VectorStore File 状态。

        参数：
        - vector_store_id: OGX VectorStore ID。
        - vector_store_file_id: OGX VectorStoreFile ID。

        返回：
        包含 id、vector_store_id、file_id、status 的 OGXVectorStoreFile。

        异常：
        OGX 调用失败时由 OGXClient 抛出 OGXAdapterError 子类。
        """

        return self.get_vector_store_file(
            vector_store_id=vector_store_id,
            vector_store_file_id=vector_store_file_id,
        )

    def remove_file_from_vector_store(
        self,
        *,
        vector_store_id: str,
        vector_store_file_id: str,
    ) -> OGXVectorStoreFile:
        """删除 VectorStore File 绑定关系。

        参数：
        - vector_store_id: OGX VectorStore ID。
        - vector_store_file_id: OGX VectorStoreFile ID。

        返回：
        OGXVectorStoreFile 删除或状态信息。
        """

        response = self.client.delete(
            f"/v1/vector_stores/{vector_store_id}/files/{vector_store_file_id}"
        )
        return self._to_vector_store_file(response, vector_store_id=vector_store_id)

    def _to_vector_store_file(
        self,
        response: dict[str, Any],
        *,
        vector_store_id: str | None = None,
        file_id: str | None = None,
    ) -> OGXVectorStoreFile:
        """将 OGX VectorStoreFile 响应转换为内部类型。"""

        last_error = response.get("last_error")
        last_error_code = None
        last_error_message = None
        if isinstance(last_error, dict):
            if last_error.get("code") is not None:
                last_error_code = str(last_error["code"])
            if last_error.get("message") is not None:
                last_error_message = str(last_error["message"])

        return OGXVectorStoreFile(
            id=str(response["id"]),
            vector_store_id=response.get("vector_store_id") or vector_store_id,
            file_id=response.get("file_id") or file_id or str(response["id"]),
            status=response.get("status"),
            last_error_code=last_error_code,
            last_error_message=last_error_message,
            raw=response,
        )
