"""
模块名称：OGX HTTP Client 模块

职责：封装 Ailitchi 到 OGX 的最小 HTTP 调用能力。

主要能力：
- 统一 OGX base_url、timeout 和 headers。
- 提供基础 GET/POST/DELETE 请求。
- 提供 Chat Completions 等 OGX SSE 响应的逐行读取入口。
- 将 OGX HTTP 错误和传输错误转换为统一异常。

依赖：标准库 urllib，OGX Adapter exceptions/types。

不负责内容：
- 不负责企业权限判断。
- 不负责完整 Adapter 编排。
- 不负责 OGX Core 修改、RAG、Agent、Embedding 或文件解析。
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any
from urllib import error, request

from app.core.config import settings
from app.modules.ogx_adapter.exceptions import OGXRequestError, OGXUnavailableError
from app.modules.ogx_adapter.types import HTTPResponse, HTTPTransport


class UrllibHTTPResponse:
    """标准库 urllib 响应包装。

    输入为 HTTP 状态码和响应字节；输出符合 HTTPResponse 协议。
    """

    def __init__(self, *, status_code: int, body: bytes) -> None:
        self.status_code = status_code
        self._body = body

    def json(self) -> dict[str, Any]:
        """解析响应体 JSON；空响应体返回空字典。"""

        if not self._body:
            return {}
        return json.loads(self._body.decode("utf-8"))


class UrllibHTTPTransport:
    """基于 urllib 的最小 HTTP transport。

    该实现用于真实 OGX 调用；测试可注入 fake transport 避免网络访问。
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
        """执行 HTTP 请求。

        json_body 会被编码为 application/json。
        files MVP 阶段以 JSON 方式传输元信息和内容，不实现 multipart 编码。
        """

        data = None
        request_headers = dict(headers)
        if files is not None:
            data, content_type = self._encode_multipart(json_body or {}, files)
            request_headers["Content-Type"] = content_type
        elif json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            request_headers["Content-Type"] = "application/json"

        http_request = request.Request(
            url,
            data=data,
            headers=request_headers,
            method=method,
        )
        try:
            with request.urlopen(http_request, timeout=timeout) as response:
                return UrllibHTTPResponse(
                    status_code=response.status,
                    body=response.read(),
                )
        except error.HTTPError as exc:
            return UrllibHTTPResponse(status_code=exc.code, body=exc.read())

    def stream_request(
        self,
        *,
        method: str,
        url: str,
        headers: dict[str, str],
        timeout: float,
        json_body: dict[str, Any] | None = None,
    ) -> Iterator[str]:
        """执行 streaming HTTP 请求并逐行返回服务端 SSE 文本。

        OGX streaming 响应来自外部系统，调用方必须继续按协议解析和校验每行内容。
        """

        data = None
        request_headers = dict(headers)
        request_headers["Accept"] = "text/event-stream"
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            request_headers["Content-Type"] = "application/json"

        http_request = request.Request(
            url,
            data=data,
            headers=request_headers,
            method=method,
        )
        try:
            with request.urlopen(http_request, timeout=timeout) as response:
                if response.status < 200 or response.status >= 300:
                    body = response.read()
                    raise self._stream_http_error(response.status, body)
                for raw_line in response:
                    yield raw_line.decode("utf-8").rstrip("\r\n")
        except error.HTTPError as exc:
            raise self._stream_http_error(exc.code, exc.read()) from exc

    def _stream_http_error(self, status_code: int, body: bytes) -> error.HTTPError:
        """构造包含 OGX 错误响应体的 HTTPError，交由 OGXClient 转换。"""

        return error.HTTPError("", status_code, body.decode("utf-8"), {}, None)

    def _encode_multipart(
        self,
        fields: dict[str, Any],
        files: dict[str, Any],
    ) -> tuple[bytes, str]:
        """编码 multipart/form-data 请求体。

        fields 是普通表单字段；files 是 FileAdapter 传入的最小文件结构。
        返回请求体字节和 Content-Type。
        """

        boundary = f"----ailitchi-ogx-{uuid.uuid4().hex}"
        body = bytearray()

        for name, value in fields.items():
            body.extend(f"--{boundary}\r\n".encode("utf-8"))
            body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
            if isinstance(value, (dict, list)):
                value = json.dumps(value)
            body.extend(str(value).encode("utf-8"))
            body.extend(b"\r\n")

        for name, file_payload in files.items():
            filename = str(file_payload["filename"])
            content = file_payload["content"]
            body.extend(f"--{boundary}\r\n".encode("utf-8"))
            body.extend(
                (
                    f'Content-Disposition: form-data; name="{name}"; '
                    f'filename="{filename}"\r\n'
                ).encode("utf-8")
            )
            body.extend(b"Content-Type: application/octet-stream\r\n\r\n")
            body.extend(content)
            body.extend(b"\r\n")

        body.extend(f"--{boundary}--\r\n".encode("utf-8"))
        return bytes(body), f"multipart/form-data; boundary={boundary}"


class OGXClient:
    """OGX 最小 HTTP client。

    输入为 base_url、api_key、timeout 和可选 transport；输出 JSON 字典响应。
    本类只处理 HTTP 协议和异常转换，不包含业务对象生命周期。
    """

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout_seconds: float = 600.0,
        transport: HTTPTransport | None = None,
    ) -> None:
        self.base_url = (base_url or settings.ogx_base_url).rstrip("/")
        self.api_key = api_key if api_key is not None else settings.ogx_api_key
        self.timeout_seconds = timeout_seconds
        self.transport = transport or UrllibHTTPTransport()

    def get(self, path: str) -> dict[str, Any]:
        """执行 OGX GET 请求。

        path 是 OGX API 路径；返回响应 JSON。
        OGX 非 2xx 响应抛出 OGXRequestError，网络异常抛出 OGXUnavailableError。
        """

        return self._request("GET", path)

    def post(
        self,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """执行 OGX POST 请求。

        json_body 是请求 JSON；files 是 MVP 阶段给 FileAdapter 使用的文件参数结构。
        """

        return self._request("POST", path, json_body=json_body, files=files)

    def post_stream(
        self,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
    ) -> Iterator[str]:
        """执行 OGX POST streaming 请求。

        path 是 OGX API 路径；返回值是来自 OGX 的逐行 SSE 文本。外部系统 ID
        与模型 ID 均由上层 adapter 放入 json_body，本层只负责 HTTP 传输。
        """

        try:
            yield from self.transport.stream_request(
                method="POST",
                url=self._build_url(path),
                headers=self._headers(),
                timeout=self.timeout_seconds,
                json_body=json_body,
            )
        except error.HTTPError as exc:
            response_body = self._decode_error_body(self._http_error_body(exc))
            message = self._extract_error_message(response_body)
            raise OGXRequestError(
                message,
                status_code=exc.code,
                response_body=response_body,
            ) from exc
        except OSError as exc:
            raise OGXUnavailableError(f"OGX request failed: {exc}") from exc

    def delete(self, path: str) -> dict[str, Any]:
        """执行 OGX DELETE 请求。

        path 是 OGX API 路径；返回响应 JSON。
        """

        return self._request("DELETE", path)

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """执行请求并统一转换异常。"""

        try:
            response = self.transport.request(
                method=method,
                url=self._build_url(path),
                headers=self._headers(),
                timeout=self.timeout_seconds,
                json_body=json_body,
                files=files,
            )
        except OSError as exc:
            raise OGXUnavailableError(f"OGX request failed: {exc}") from exc

        response_body = response.json()
        if response.status_code < 200 or response.status_code >= 300:
            message = self._extract_error_message(response_body)
            raise OGXRequestError(
                message,
                status_code=response.status_code,
                response_body=response_body,
            )
        return response_body

    def _build_url(self, path: str) -> str:
        """拼接 OGX base_url 和 API path。"""

        if not path.startswith("/"):
            path = f"/{path}"
        return f"{self.base_url}{path}"

    def _headers(self) -> dict[str, str]:
        """构造 OGX 请求头。

        OGX_API_KEY 存在时加入 Bearer token；不存在时只发送 JSON Accept 头。
        """

        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _extract_error_message(self, response_body: dict[str, Any]) -> str:
        """从 OGX 错误响应中提取可读错误消息。"""

        error_body = response_body.get("error")
        if isinstance(error_body, dict) and error_body.get("message"):
            return str(error_body["message"])
        if response_body.get("message"):
            return str(response_body["message"])
        return "OGX request failed"

    def _http_error_body(self, exc: error.HTTPError) -> object:
        """安全读取 urllib HTTPError 的响应体。

        streaming transport 可能从真实 urllib 响应或内部构造的 HTTPError 抛出错误。
        """

        try:
            body = exc.read()
        except Exception:
            body = None
        if body:
            return body
        return exc.reason

    def _decode_error_body(self, body: object) -> dict[str, Any]:
        """将 streaming HTTP 错误体转换为 dict，保持异常体系一致。"""

        if isinstance(body, bytes):
            body = body.decode("utf-8")
        if isinstance(body, str) and body:
            try:
                decoded = json.loads(body)
            except json.JSONDecodeError:
                return {"message": body}
            if isinstance(decoded, dict):
                return decoded
        return {}
