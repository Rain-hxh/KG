"""
模块名称：OGX Adapter 异常模块

职责：定义 Ailitchi 调用 OGX 时的统一异常类型。

主要能力：
- 表达 OGX HTTP 错误响应。
- 表达底层网络不可用、超时等传输异常。

依赖：标准库异常体系。

不负责内容：
- 不负责权限判断。
- 不负责重试调度。
- 不负责 OGX Core 修改、RAG、Agent 或文件解析。
"""

from __future__ import annotations


class OGXAdapterError(RuntimeError):
    """OGX Adapter 基础异常。

    输入为错误消息；输出给上层服务做统一异常处理。
    本异常不携带企业权限语义。
    """


class OGXRequestError(OGXAdapterError):
    """OGX 返回非成功 HTTP 状态时抛出。

    status_code 是 OGX HTTP 状态码，response_body 是 OGX 原始响应体。
    """

    def __init__(self, message: str, *, status_code: int, response_body: dict | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.response_body = response_body or {}


class OGXUnavailableError(OGXAdapterError):
    """OGX 网络不可用、超时或传输层失败时抛出。"""
