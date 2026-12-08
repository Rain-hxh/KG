from __future__ import annotations

import json
from dataclasses import dataclass

import pytest

from app.modules.ogx_adapter.client import OGXClient
from app.modules.ogx_adapter.client import UrllibHTTPTransport
from app.modules.ogx_adapter.exceptions import OGXRequestError, OGXUnavailableError
from app.modules.ogx_adapter.file_adapter import FileAdapter
from app.modules.ogx_adapter.vector_store_file_adapter import VectorStoreFileAdapter


@dataclass
class FakeHTTPResponse:
    status_code: int
    body: dict

    def json(self) -> dict:
        return self.body


class FakeTransport:
    def __init__(self, response: FakeHTTPResponse | Exception) -> None:
        self.response = response
        self.calls: list[dict] = []

    def request(self, *, method: str, url: str, headers: dict, timeout: float, json_body=None, files=None):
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


def test_client_get_request_success() -> None:
    transport = FakeTransport(FakeHTTPResponse(200, {"id": "file_123", "status": "processed"}))
    client = OGXClient(
        base_url="http://ogx.local",
        api_key="secret",
        timeout_seconds=3.0,
        transport=transport,
    )

    response = client.get("/v1/files/file_123")

    assert response == {"id": "file_123", "status": "processed"}
    assert transport.calls == [
        {
            "method": "GET",
            "url": "http://ogx.local/v1/files/file_123",
            "headers": {
                "Accept": "application/json",
                "Authorization": "Bearer secret",
            },
            "timeout": 3.0,
            "json_body": None,
            "files": None,
        }
    ]


def test_client_converts_ogx_error_response() -> None:
    transport = FakeTransport(FakeHTTPResponse(500, {"error": {"message": "boom"}}))
    client = OGXClient(base_url="http://ogx.local", transport=transport)

    with pytest.raises(OGXRequestError) as exc:
        client.post("/v1/files", json_body={"purpose": "assistants"})

    assert exc.value.status_code == 500
    assert "boom" in str(exc.value)


def test_client_converts_transport_error() -> None:
    transport = FakeTransport(TimeoutError("network timeout"))
    client = OGXClient(base_url="http://ogx.local", transport=transport)

    with pytest.raises(OGXUnavailableError):
        client.get("/v1/files/file_123")


def test_file_adapter_upload_converts_parameters() -> None:
    transport = FakeTransport(FakeHTTPResponse(200, {"id": "file_123", "status": "uploaded"}))
    client = OGXClient(base_url="http://ogx.local", transport=transport)
    adapter = FileAdapter(client)

    uploaded = adapter.upload(
        file_bytes=b"hello",
        filename="hello.txt",
        metadata={"tenant_id": "tenant_1"},
    )

    assert uploaded.id == "file_123"
    assert uploaded.status == "uploaded"
    assert transport.calls[0]["method"] == "POST"
    assert transport.calls[0]["url"] == "http://ogx.local/v1/files"
    assert transport.calls[0]["files"]["file"]["filename"] == "hello.txt"
    assert transport.calls[0]["files"]["file"]["content"] == b"hello"
    assert transport.calls[0]["json_body"] == {
        "purpose": "user_data",
        "metadata": {"tenant_id": "tenant_1"},
    }


def test_file_adapter_get_status() -> None:
    transport = FakeTransport(FakeHTTPResponse(200, {"id": "file_123", "status": "processed"}))
    client = OGXClient(base_url="http://ogx.local", transport=transport)
    adapter = FileAdapter(client)

    status = adapter.get_status("file_123")

    assert status.id == "file_123"
    assert status.status == "processed"
    assert json.dumps(status.raw) == '{"id": "file_123", "status": "processed"}'


def test_file_adapter_get_file_status_standardizes_file_fields() -> None:
    transport = FakeTransport(
        FakeHTTPResponse(
            200,
            {
                "id": "file_123",
                "filename": "guide.txt",
                "purpose": "user_data",
                "status": "completed",
            },
        )
    )
    client = OGXClient(base_url="http://ogx.local", transport=transport)
    adapter = FileAdapter(client)

    status = adapter.get_file_status("file_123")

    assert status.id == "file_123"
    assert status.filename == "guide.txt"
    assert status.purpose == "user_data"
    assert status.status == "completed"
    assert transport.calls[0]["method"] == "GET"
    assert transport.calls[0]["url"] == "http://ogx.local/v1/files/file_123"


def test_vector_store_file_attach_uses_ten_minute_default_timeout() -> None:
    transport = FakeTransport(
        FakeHTTPResponse(
            200,
            {
                "id": "vsf_123",
                "vector_store_id": "vs_123",
                "file_id": "file_123",
                "status": "indexed",
            },
        )
    )
    client = OGXClient(base_url="http://ogx.local", transport=transport)
    adapter = VectorStoreFileAdapter(client)

    adapter.attach_file_to_vector_store(vector_store_id="vs_123", file_id="file_123")

    assert transport.calls[0]["timeout"] == 600.0


def test_urllib_transport_encodes_file_upload_as_multipart(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = {}

    class FakeUrlopenResponse:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return None

        def read(self) -> bytes:
            return b'{"id":"file_123"}'

    def fake_urlopen(http_request, timeout):
        captured["headers"] = dict(http_request.header_items())
        captured["data"] = http_request.data
        captured["timeout"] = timeout
        return FakeUrlopenResponse()

    monkeypatch.setattr("app.modules.ogx_adapter.client.request.urlopen", fake_urlopen)

    response = UrllibHTTPTransport().request(
        method="POST",
        url="http://ogx.local/v1/files",
        headers={"Accept": "application/json"},
        timeout=5.0,
        json_body={"purpose": "user_data", "metadata": {"tenant_id": "tenant_1"}},
        files={"file": {"filename": "hello.txt", "content": b"hello"}},
    )

    assert response.json() == {"id": "file_123"}
    assert captured["timeout"] == 5.0
    assert captured["headers"]["Content-type"].startswith("multipart/form-data; boundary=")
    assert b'name="purpose"' in captured["data"]
    assert b'name="metadata"' in captured["data"]
    assert b'filename="hello.txt"' in captured["data"]
    assert b"hello" in captured["data"]
