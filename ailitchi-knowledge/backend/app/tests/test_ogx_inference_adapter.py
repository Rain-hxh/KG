"""
模块名称：OGX Inference Adapter 测试模块

职责：验证 Ailitchi 到 OGX Chat Completions 非流式与流式 adapter 边界。
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

import pytest

from app.modules.ogx_adapter.client import OGXClient
from app.modules.ogx_adapter.exceptions import OGXRequestError, OGXUnavailableError
from app.modules.ogx_adapter.inference_adapter import OGXInferenceAdapter


@dataclass
class FakeHTTPResponse:
    status_code: int
    body: dict

    def json(self) -> dict:
        return self.body


class FakeTransport:
    """测试用 HTTP transport，记录非流式与流式 OGX 请求边界。"""

    def __init__(
        self,
        response: FakeHTTPResponse | Exception,
        *,
        stream_lines: list[str] | None = None,
    ) -> None:
        self.response = response
        self.stream_lines = stream_lines or []
        self.calls: list[dict] = []

    def request(self, *, method: str, url: str, headers: dict, timeout: float, json_body=None, files=None):
        """记录普通 HTTP 请求并返回预设响应。"""

        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": headers,
                "timeout": timeout,
                "json_body": json_body,
                "files": files,
            }
        )
        if isinstance(self.response, Exception):
            raise self.response
        return self.response

    def stream_request(
        self,
        *,
        method: str,
        url: str,
        headers: dict,
        timeout: float,
        json_body=None,
    ) -> Iterator[str]:
        """记录 streaming HTTP 请求并逐行返回预设 SSE 文本。"""

        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": headers,
                "timeout": timeout,
                "json_body": json_body,
                "files": None,
            }
        )
        if isinstance(self.response, Exception):
            raise self.response
        yield from self.stream_lines


def test_complete_posts_chat_completions_with_configured_payload() -> None:
    transport = FakeTransport(
        FakeHTTPResponse(
            200,
            {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "final answer",
                        }
                    }
                ]
            },
        )
    )
    client = OGXClient(base_url="http://ogx.local", timeout_seconds=7.0, transport=transport)
    adapter = OGXInferenceAdapter(
        client,
        model="ollama/qwen3:32b",
        temperature=0.2,
        max_output_tokens=512,
    )

    result = adapter.complete(
        messages=[
            {"role": "system", "content": "Answer briefly."},
            {"role": "user", "content": "Hello"},
        ]
    )

    assert result.content == "final answer"
    assert transport.calls == [
        {
            "method": "POST",
            "url": "http://ogx.local/v1/chat/completions",
            "headers": {"Accept": "application/json"},
            "timeout": 7.0,
            "json_body": {
                "model": "ollama/qwen3:32b",
                "messages": [
                    {"role": "system", "content": "Answer briefly."},
                    {"role": "user", "content": "Hello"},
                ],
                "temperature": 0.2,
                "max_tokens": 512,
            },
            "files": None,
        }
    ]


def test_complete_uses_rag_settings_when_values_are_not_overridden(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.modules.ogx_adapter.inference_adapter.settings.rag_model", "ollama/qwen2.5:32b")
    monkeypatch.setattr("app.modules.ogx_adapter.inference_adapter.settings.rag_temperature", 0.1)
    monkeypatch.setattr("app.modules.ogx_adapter.inference_adapter.settings.rag_max_output_tokens", 256)
    transport = FakeTransport(
        FakeHTTPResponse(
            200,
            {"choices": [{"message": {"role": "assistant", "content": "configured"}}]},
        )
    )
    adapter = OGXInferenceAdapter(OGXClient(base_url="http://ogx.local", transport=transport))

    result = adapter.complete(messages=[{"role": "user", "content": "Use settings"}])

    assert result.content == "configured"
    assert transport.calls[0]["json_body"] == {
        "model": "ollama/qwen2.5:32b",
        "messages": [{"role": "user", "content": "Use settings"}],
        "temperature": 0.1,
        "max_tokens": 256,
    }


def test_complete_drops_thinking_and_reasoning_from_final_content() -> None:
    transport = FakeTransport(
        FakeHTTPResponse(
            200,
            {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "visible answer",
                            "thinking": "hidden chain",
                            "reasoning": "hidden reasoning",
                        }
                    }
                ]
            },
        )
    )
    adapter = OGXInferenceAdapter(OGXClient(base_url="http://ogx.local", transport=transport))

    result = adapter.complete(messages=[{"role": "user", "content": "Question"}])

    assert result.content == "visible answer"
    assert "hidden" not in result.content


def test_complete_converts_ogx_5xx_with_existing_exception() -> None:
    transport = FakeTransport(FakeHTTPResponse(503, {"error": {"message": "provider down"}}))
    adapter = OGXInferenceAdapter(OGXClient(base_url="http://ogx.local", transport=transport))

    with pytest.raises(OGXRequestError) as exc:
        adapter.complete(messages=[{"role": "user", "content": "Hello"}])

    assert exc.value.status_code == 503
    assert "provider down" in str(exc.value)


def test_complete_converts_timeout_with_existing_exception() -> None:
    transport = FakeTransport(TimeoutError("timed out"))
    adapter = OGXInferenceAdapter(OGXClient(base_url="http://ogx.local", transport=transport))

    with pytest.raises(OGXUnavailableError):
        adapter.complete(messages=[{"role": "user", "content": "Hello"}])


@pytest.mark.parametrize(
    "response_body",
    [
        {"choices": []},
        {"choices": [{"message": {"role": "assistant"}}]},
        {"choices": [{"message": {"role": "assistant", "content": None}}]},
        {"choices": [{"message": {"role": "assistant", "content": ["not", "text"]}}]},
    ],
)
def test_complete_rejects_invalid_or_missing_message_content(response_body: dict) -> None:
    transport = FakeTransport(FakeHTTPResponse(200, response_body))
    adapter = OGXInferenceAdapter(OGXClient(base_url="http://ogx.local", transport=transport))

    with pytest.raises(OGXRequestError) as exc:
        adapter.complete(messages=[{"role": "user", "content": "Hello"}])

    assert exc.value.status_code == 200
    assert "assistant message content" in str(exc.value)


def test_stream_complete_posts_streaming_payload_and_yields_content_deltas() -> None:
    """验证 stream=true 被传递给 OGX，且只向上层返回可见 content 增量。"""

    transport = FakeTransport(
        FakeHTTPResponse(200, {}),
        stream_lines=[
            'data: {"choices":[{"delta":{"role":"assistant"}}]}',
            'data: {"choices":[{"delta":{"content":"hello"}}]}',
            'data: {"choices":[{"delta":{"content":" world"}}]}',
            "data: [DONE]",
        ],
    )
    client = OGXClient(base_url="http://ogx.local", timeout_seconds=7.0, transport=transport)
    adapter = OGXInferenceAdapter(
        client,
        model="ollama/qwen3:32b",
        temperature=0.2,
        max_output_tokens=512,
    )

    deltas = list(adapter.stream_complete(messages=[{"role": "user", "content": "Hello"}]))

    assert deltas == ["hello", " world"]
    assert transport.calls == [
        {
            "method": "POST",
            "url": "http://ogx.local/v1/chat/completions",
            "headers": {"Accept": "application/json"},
            "timeout": 7.0,
            "json_body": {
                "model": "ollama/qwen3:32b",
                "messages": [{"role": "user", "content": "Hello"}],
                "temperature": 0.2,
                "max_tokens": 512,
                "stream": True,
            },
            "files": None,
        }
    ]


def test_stream_complete_rejects_invalid_stream_chunk() -> None:
    """验证 OGX streaming chunk 协议错误仍进入现有 OGXRequestError 边界。"""

    transport = FakeTransport(FakeHTTPResponse(200, {}), stream_lines=["data: not-json"])
    adapter = OGXInferenceAdapter(OGXClient(base_url="http://ogx.local", transport=transport))

    with pytest.raises(OGXRequestError) as exc:
        list(adapter.stream_complete(messages=[{"role": "user", "content": "Hello"}]))

    assert exc.value.status_code == 200
    assert "streaming response" in str(exc.value)
