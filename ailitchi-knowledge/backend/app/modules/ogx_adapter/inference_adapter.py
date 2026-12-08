"""
模块名称：OGX Inference Adapter 模块

职责：封装 Ailitchi 经 OGX Chat Completions API 的非流式与流式推理调用。

主要能力：
- 调用 OGX ``POST /v1/chat/completions``。
- 将模型参数和 messages 转换为 OGX 请求体。
- 将 OGX assistant message 标准化为只含最终 content 的结果。
- 从 OGX Chat Completions SSE chunk 中提取增量 content。
- 将无效 OGX 响应转换为现有 Adapter 异常体系。

依赖：OGXClient、Settings、OGXInferenceResult。

不负责内容：
- 不负责 JWT、Tenant、User、ACL、KnowledgeBase、Retrieval 或 Prompt。
- 不负责 Context Builder、Citation、对外 SSE response 或前端。
- 不直接调用 Ollama，不修改 OGX Core、OCR、Embedding 或 FAISS。
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from app.core.config import settings
from app.modules.ogx_adapter.client import OGXClient
from app.modules.ogx_adapter.exceptions import OGXRequestError


@dataclass(frozen=True)
class OGXInferenceResult:
    """OGX Chat Completions 推理结果。

    content 只保存 OGX assistant message 的最终可见文本；thinking/reasoning 等
    provider 内部字段不会进入该标准化结果。
    """

    content: str


class OGXInferenceAdapter:
    """OGX Chat Completions 推理适配器。

    输入为 OpenAI-compatible messages 和可配置推理参数；输出为标准化
    OGXInferenceResult 或文本增量。本类只处理 OGX HTTP 协议映射和响应转换，不包含业务逻辑。
    """

    def __init__(
        self,
        client: OGXClient | None = None,
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
    ) -> None:
        # client 未注入时使用项目 Settings 体系创建，不引入第二套 HTTP Client 或 env loader。
        self.client = client or OGXClient(timeout_seconds=settings.rag_request_timeout_seconds)
        # model 是 OGX model id，通常形如 ollama/<model-name>，来源于配置或调用方覆盖。
        self.model = model or settings.rag_model
        self.temperature = (
            temperature if temperature is not None else settings.rag_temperature
        )
        self.max_output_tokens = (
            max_output_tokens
            if max_output_tokens is not None
            else settings.rag_max_output_tokens
        )

    def complete(
        self,
        *,
        messages: list[dict[str, str]],
        thinking: bool = False,
    ) -> OGXInferenceResult:
        """调用 OGX Chat Completions 并返回最终 assistant content。

        messages 是上层已经构造好的 OpenAI-compatible 对话消息；本方法不注入系统
        prompt、不读取知识库、不做权限判断。OGX HTTP、超时和传输错误由 OGXClient
        统一转换；缺失最终 content 的协议错误转换为 OGXRequestError。
        """

        request_body = self._build_chat_request_body(
            messages=messages,
            stream=False,
            thinking=thinking,
        )
        response = self.client.post("/v1/chat/completions", json_body=request_body)
        return self._to_inference_result(response)

    def stream_complete(
        self,
        *,
        messages: list[dict[str, str]],
        thinking: bool = False,
    ) -> Iterator[str]:
        """调用 OGX Chat Completions streaming 并返回 assistant content 增量。

        messages 是上层已经构造好的 OpenAI-compatible 对话消息；stream=true 是
        OGX Chat Completions 协议字段，不承载 Ailitchi 业务配置。状态流转：
        OGX SSE line -> data JSON -> choices[0].delta.content -> 文本增量。
        """

        request_body = self._build_chat_request_body(
            messages=messages,
            stream=True,
            thinking=thinking,
        )
        for line in self.client.post_stream("/v1/chat/completions", json_body=request_body):
            delta = self._to_stream_delta(line)
            if delta:
                yield delta

    def _build_chat_request_body(
        self,
        *,
        messages: list[dict[str, str]],
        stream: bool,
        thinking: bool = False,
    ) -> dict[str, Any]:
        """构造 OGX Chat Completions 请求体。

        model 是外部 OGX 模型 ID，来源于项目 Settings 或构造参数覆盖；messages
        已由 PromptBuilder 在业务层生成。本方法不附加 ACL、Tenant 或检索字段。
        """

        # request_body 是 OGX Chat Completions 请求协议；不包含任何 Ailitchi 业务字段。
        request_body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_output_tokens,
            "reasoning_effort": "high" if thinking else "none",
        }
        if stream:
            request_body["stream"] = True
        return request_body

    def _to_inference_result(self, response: dict[str, Any]) -> OGXInferenceResult:
        """从 OGX 响应提取第一个 assistant message 的最终 content。

        状态流转：OGX 原始响应 -> choices[0].message.content -> OGXInferenceResult。
        只读取 content 字段，显式忽略 thinking/reasoning/reasoning_content 等内部字段。
        """

        choices = response.get("choices")
        if not isinstance(choices, list) or not choices:
            raise self._invalid_response_error()

        first_choice = choices[0]
        if not isinstance(first_choice, dict):
            raise self._invalid_response_error()

        message = first_choice.get("message")
        if not isinstance(message, dict):
            raise self._invalid_response_error()

        content = message.get("content")
        if not isinstance(content, str):
            raise self._invalid_response_error()

        return OGXInferenceResult(content=content)

    def _to_stream_delta(self, line: str) -> str:
        """从单行 OGX SSE 文本提取 content 增量。

        状态流转：空行/非 data 行被忽略；``data: [DONE]`` 表示上游结束；
        普通 data JSON 必须符合 Chat Completions streaming chunk 结构。
        """

        if not line or not line.startswith("data:"):
            return ""

        payload = line.removeprefix("data:").strip()
        if payload == "[DONE]":
            return ""

        try:
            chunk = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise self._invalid_stream_response_error("invalid JSON") from exc

        choices = chunk.get("choices")
        if not isinstance(choices, list) or not choices:
            raise self._invalid_stream_response_error("missing choices")

        first_choice = choices[0]
        if not isinstance(first_choice, dict):
            raise self._invalid_stream_response_error("invalid choice")

        delta = first_choice.get("delta")
        if not isinstance(delta, dict):
            raise self._invalid_stream_response_error("missing delta")

        content = delta.get("content")
        if content is None:
            return ""
        if not isinstance(content, str):
            raise self._invalid_stream_response_error("invalid delta content")
        return content

    def _invalid_response_error(self) -> OGXRequestError:
        """构造 OGX Chat Completions 响应协议错误。"""

        return OGXRequestError(
            "OGX response missing assistant message content",
            status_code=200,
            response_body={},
        )

    def _invalid_stream_response_error(self, reason: str) -> OGXRequestError:
        """构造 OGX Chat Completions streaming 响应协议错误。"""

        return OGXRequestError(
            f"OGX streaming response {reason}",
            status_code=200,
            response_body={},
        )
