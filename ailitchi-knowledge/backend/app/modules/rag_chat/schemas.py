"""
模块名称：RAG Chat API Schema 模块

职责：声明 RAG Chat HTTP API 的请求和响应结构。

主要能力：
- 限定客户端 messages 只能包含 user/assistant。
- 拒绝 tenant_id/current_user_id 等未知或敏感输入字段。
- 支持 stream=false 默认非流式，以及 stream=true SSE 流式开关。
- 表达非流式 answer/citations/finish_reason 响应。

依赖：Pydantic、RAG Chat Citation。

不负责内容：
- 不承载权限范围、ACL 内部 ID、OGX file id 或 vector_store_id。
- 不实现 Prompt、Retrieval、推理或 HTTP 错误映射。
"""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


ChatMessageRole = Literal["user", "assistant"]
ChatFinishReason = Literal["stop", "no_context"]


class ChatMessage(BaseModel):
    """客户端输入的历史或当前问题消息。"""

    model_config = ConfigDict(extra="forbid")

    role: ChatMessageRole
    content: str = Field(min_length=1)

    @field_validator("content")
    @classmethod
    def content_must_not_be_blank(cls, value: str) -> str:
        """校验消息内容 strip 后不能为空。"""

        normalized = value.strip()
        if not normalized:
            raise ValueError("content must not be blank")
        return normalized


class ChatCompletionsRequest(BaseModel):
    """Chat Completions 请求结构。

    knowledge_base_id 来自客户端选择的知识库；tenant_id/current_user_id 只能来自认证上下文，
    因此 schema 拒绝任何额外字段。stream 默认为 false，保留原有非流式默认行为。
    """

    model_config = ConfigDict(extra="forbid")

    knowledge_base_id: uuid.UUID
    document_ids: list[uuid.UUID] | None = Field(default=None, min_length=1, max_length=50)
    messages: list[ChatMessage] = Field(min_length=1)
    stream: bool = False
    thinking: bool = False

    @model_validator(mode="after")
    def last_message_must_be_user(self) -> "ChatCompletionsRequest":
        """确保最后一条消息是当前 user question。"""

        if self.messages[-1].role != "user":
            raise ValueError("last message must be user")
        return self

    @property
    def question(self) -> str:
        """返回最后一条 user message content，作为 retrieval query。"""

        return self.messages[-1].content

    @property
    def history(self) -> list[dict[str, str]]:
        """返回最后一条之前的 user/assistant 历史消息。"""

        return [
            {"role": message.role, "content": message.content}
            for message in self.messages[:-1]
        ]


class ChatCitationRead(BaseModel):
    """RAG Chat citation 响应结构。"""

    id: int
    document_id: str
    version_id: str
    document_name: str
    page_number: int | None
    excerpt: str


class ChatCompletionsResponse(BaseModel):
    """非流式 RAG Chat 响应结构。"""

    answer: str
    citations: list[ChatCitationRead]
    finish_reason: ChatFinishReason
