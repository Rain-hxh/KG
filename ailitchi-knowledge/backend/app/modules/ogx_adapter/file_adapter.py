"""
模块名称：OGX File Adapter 模块

职责：封装 OGX Files API 的最小调用能力。

主要能力：
- 上传文件字节到 OGX Files API。
- 查询 OGX File 信息和处理状态。
- 将 OGX 原始响应转换为 Ailitchi 内部最小类型。

依赖：OGXClient、OGXFileInfo。

不负责内容：
- 不负责 Ailitchi Document 或 DocumentVersion 创建。
- 不负责用户权限、租户隔离或 ACL 判断。
- 不负责文件解析、Embedding、Vector Store、RAG、Agent 或 Audit。
"""

from __future__ import annotations

from typing import Any

from app.modules.ogx_adapter.client import OGXClient
from app.modules.ogx_adapter.types import OGXFileInfo


class FileAdapter:
    """OGX Files API 最小适配器。

    输入为文件内容和文件元数据；输出为 OGXFileInfo。
    本类只封装 OGX 文件接口，不处理企业侧文档生命周期。
    """

    def __init__(self, client: OGXClient) -> None:
        self.client = client

    def upload(
        self,
        *,
        file_bytes: bytes,
        filename: str,
        purpose: str = "user_data",
        metadata: dict[str, Any] | None = None,
    ) -> OGXFileInfo:
        """上传文件到 OGX Files API。

        file_bytes 是文件内容，filename 是原始文件名，purpose 表示 OGX 文件用途。
        默认 user_data 是当前 OGX Files API 支持的通用文件用途。
        metadata 保存 Ailitchi 传给 OGX 的映射信息；成功返回 OGXFileInfo。
        """

        response = self.client.post(
            "/v1/files",
            json_body={
                "purpose": purpose,
                "metadata": metadata or {},
            },
            files={
                "file": {
                    "filename": filename,
                    "content": file_bytes,
                }
            },
        )
        return self._to_file_status(response)

    def get_file(self, ogx_file_id: str) -> OGXFileInfo:
        """查询 OGX File 信息。

        ogx_file_id 是 OGX 返回的文件 ID；返回标准化 OGXFileInfo。
        OGX 调用失败时由 OGXClient 抛出统一异常。
        """

        response = self.client.get(f"/v1/files/{ogx_file_id}")
        return self._to_file_status(response)

    def get_file_status(self, ogx_file_id: str) -> OGXFileInfo:
        """查询 OGX File 状态。

        ogx_file_id 是 OGX 返回的文件 ID；返回 id、status、filename、purpose。
        """

        return self.get_file(ogx_file_id)

    def get_status(self, ogx_file_id: str) -> OGXFileInfo:
        """查询 OGX File 状态。

        兼容 Sprint 3-MVP 的旧方法名；新代码优先使用 get_file_status。
        """

        return self.get_file_status(ogx_file_id)

    def _to_file_status(self, response: dict[str, Any]) -> OGXFileInfo:
        """将 OGX File 响应转换为内部标准类型。"""

        return OGXFileInfo(
            id=str(response["id"]),
            filename=response.get("filename"),
            purpose=response.get("purpose"),
            status=str(response.get("status", "unknown")),
            raw=response,
        )
