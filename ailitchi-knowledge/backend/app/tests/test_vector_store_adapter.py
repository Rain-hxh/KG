from __future__ import annotations

from dataclasses import dataclass

from app.modules.ogx_adapter.client import OGXClient
from app.modules.ogx_adapter.vector_store_adapter import VectorStoreAdapter


@dataclass
class FakeHTTPResponse:
    status_code: int
    body: dict

    def json(self) -> dict:
        return self.body


class FakeTransport:
    def __init__(self, response: FakeHTTPResponse) -> None:
        self.response = response
        self.calls: list[dict] = []

    def request(self, *, method: str, url: str, headers: dict, timeout: float, json_body=None, files=None):
        self.calls.append(
            {
                "method": method,
                "url": url,
                "json_body": json_body,
                "files": files,
            }
        )
        return self.response


def test_create_vector_store_posts_name_and_metadata() -> None:
    transport = FakeTransport(
        FakeHTTPResponse(200, {"id": "vs_123", "name": "Engineering KB", "status": "ready"})
    )
    adapter = VectorStoreAdapter(OGXClient(base_url="http://ogx.local", transport=transport))

    vector_store = adapter.create_vector_store(
        name="Engineering KB",
        metadata={"tenant_id": "tenant_1", "ailitchi_kb_name": "Engineering KB"},
    )

    assert vector_store.id == "vs_123"
    assert vector_store.name == "Engineering KB"
    assert vector_store.status == "ready"
    assert transport.calls == [
        {
            "method": "POST",
            "url": "http://ogx.local/v1/vector_stores",
            "json_body": {
                "name": "Engineering KB",
                "metadata": {"tenant_id": "tenant_1", "ailitchi_kb_name": "Engineering KB"},
            },
            "files": None,
        }
    ]


def test_get_vector_store_uses_vector_store_id() -> None:
    transport = FakeTransport(FakeHTTPResponse(200, {"id": "vs_123", "status": "ready"}))
    adapter = VectorStoreAdapter(OGXClient(base_url="http://ogx.local", transport=transport))

    vector_store = adapter.get_vector_store("vs_123")

    assert vector_store.id == "vs_123"
    assert vector_store.status == "ready"
    assert transport.calls[0]["method"] == "GET"
    assert transport.calls[0]["url"] == "http://ogx.local/v1/vector_stores/vs_123"


def test_delete_vector_store_uses_delete_method() -> None:
    transport = FakeTransport(FakeHTTPResponse(200, {"id": "vs_123", "deleted": True}))
    adapter = VectorStoreAdapter(OGXClient(base_url="http://ogx.local", transport=transport))

    vector_store = adapter.delete_vector_store("vs_123")

    assert vector_store.id == "vs_123"
    assert vector_store.deleted is True
    assert transport.calls[0]["method"] == "DELETE"
    assert transport.calls[0]["url"] == "http://ogx.local/v1/vector_stores/vs_123"
