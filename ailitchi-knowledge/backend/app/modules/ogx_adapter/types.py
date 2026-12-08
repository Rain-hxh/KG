"""
模块名称：OGX Adapter 类型模块

职责：定义 OGX 最小闭环需要的传输和响应类型。

主要能力：
- 表达 HTTP transport 协议。
- 表达 OGX streaming HTTP transport 协议。
- 表达 OGX File 标准响应。
- 表达 OGX VectorStore 响应。
- 表达 OGX VectorStoreFile 响应。
- 表达 OGX VectorStore Search 标准响应。

依赖：dataclasses、typing Protocol。

不负责内容：
- 不负责业务权限。
- 不负责完整 OGX 数据模型。
- 不负责 RAG、Agent、Embedding 或数据库迁移。
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Protocol


class HTTPResponse(Protocol):
    """OGX HTTP 响应协议。

    status_code 是 HTTP 状态码；json() 返回响应体字典。
    """

    status_code: int

    def json(self) -> dict[str, Any]:
        """返回 JSON 响应体。"""


class HTTPTransport(Protocol):
    """OGX HTTP 传输协议。

    request 接收 method、url、headers、timeout 以及可选 JSON/files。
    返回 HTTPResponse；底层网络异常向上抛出。
    """

    def request(
        self,
        *,
        method: str,
        url: str,
        headers: dict[str, str],
        timeout: float,
        json_body: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
    ) -> HTTPResponse:
        """执行一次 HTTP 请求。"""

    def stream_request(
        self,
        *,
        method: str,
        url: str,
        headers: dict[str, str],
        timeout: float,
        json_body: dict[str, Any] | None = None,
    ) -> Iterator[str]:
        """执行一次 streaming HTTP 请求并逐行返回 UTF-8 文本。"""


@dataclass(frozen=True)
class OGXFileInfo:
    """OGX File 标准响应。

    id 是 OGX File ID，filename/purpose/status 来自 OGX 返回。
    raw 保存原始响应，供后续接入兼容更多字段。
    """

    id: str
    filename: str | None = None
    purpose: str | None = None
    status: str = "unknown"
    raw: dict[str, Any] | None = None


# 向后兼容 Sprint 3-MVP 中 get_status 使用的类型名。
OGXFileStatus = OGXFileInfo


@dataclass(frozen=True)
class OGXVectorStore:
    """OGX VectorStore 响应。

    id 是 OGX VectorStore ID，name/status/deleted 来自 OGX 原始响应。
    raw 保存完整响应，便于未来扩展映射。
    """

    id: str
    name: str | None = None
    status: str | None = None
    deleted: bool = False
    raw: dict[str, Any] | None = None


@dataclass(frozen=True)
class OGXVectorStoreFile:
    """OGX VectorStoreFile 响应。

    OGX v1.2.2 中 VectorStoreFile ``id`` 与原始 File ``id`` 相同；file_id 字段
    保留为显式业务语义，兼容历史/替代实现。last_error_code/message 标准化
    OGX ``last_error``，避免业务层依赖原始 JSON 结构。
    """

    id: str
    vector_store_id: str | None = None
    file_id: str | None = None
    status: str | None = None
    last_error_code: str | None = None
    last_error_message: str | None = None
    raw: dict[str, Any] | None = None


@dataclass(frozen=True)
class RetrievalContent:
    """OGX Retrieval 命中文本内容。

    type 是 OGX content item 类型；text 是可用于业务层展示或后续 RAG 的文本。
    不保留 embedding 等 OGX 原始内部字段，避免将原始响应直接泄漏给业务层。
    """

    type: str
    text: str


@dataclass(frozen=True)
class RetrievalSearchResult:
    """OGX VectorStore Search 标准化命中结果。

    file_id/filename/score 来自 OGX search data item；attributes 保留 OGX 返回的命中元数据。
    content 保存标准化文本片段，供后续 Permission-aware Retrieval 业务层消费。
    """

    file_id: str
    filename: str
    score: float
    attributes: dict[str, str | int | float | bool | None]
    content: tuple[RetrievalContent, ...]
