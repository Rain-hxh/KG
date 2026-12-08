"""Knowledge API tests.

These tests cover router behavior, authorization wiring, tenant isolation, and
the API transaction boundary for write endpoints.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import make_transient_to_detached
from sqlalchemy.orm.attributes import set_committed_value

from app.main import app
from app.modules.knowledge.models import Document, DocumentVersion, KnowledgeBase
from app.modules.knowledge.router import (
    CurrentUser,
    get_current_user,
    get_knowledge_service,
    get_permission_service,
    persist_knowledge_write,
    serialize_document_version,
)


class FakePermissionService:
    def __init__(self, allowed: bool = True) -> None:
        self.allowed = allowed
        self.calls: list[tuple[uuid.UUID, uuid.UUID, str]] = []

    async def user_has_permission(self, tenant_id: uuid.UUID, user_id: uuid.UUID, code: str) -> bool:
        self.calls.append((tenant_id, user_id, code))
        return self.allowed


class FakeKnowledgeService:
    """In-memory KnowledgeService replacement for API route tests."""

    def __init__(self) -> None:
        """Initialize in-memory resource stores."""

        self.knowledge_bases: dict[uuid.UUID, KnowledgeBase] = {}
        self.documents: dict[uuid.UUID, Document] = {}
        self.versions: dict[uuid.UUID, DocumentVersion] = {}
        self.calls: list[tuple[str, Any]] = []
        self.upload_outcome_unknown = False

    async def create_knowledge_base(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        name: str,
        description: str | None = None,
        visibility: str = "private",
        metadata: dict[str, Any] | None = None,
    ) -> KnowledgeBase:
        knowledge_base = build_knowledge_base(
            tenant_id=tenant_id,
            owner_user_id=current_user_id,
            name=name,
            description=description,
            visibility=visibility,
            metadata=metadata or {},
        )
        self.knowledge_bases[knowledge_base.id] = knowledge_base
        self.calls.append(("create_knowledge_base", tenant_id))
        return knowledge_base

    async def list_knowledge_bases(
        self,
        tenant_id: uuid.UUID,
        visibility: str | None = None,
        status: str | None = None,
    ) -> list[KnowledgeBase]:
        self.calls.append(("list_knowledge_bases", tenant_id))
        return [
            knowledge_base
            for knowledge_base in self.knowledge_bases.values()
            if knowledge_base.tenant_id == tenant_id
            and (visibility is None or knowledge_base.visibility == visibility)
            and (status is None or knowledge_base.status == status)
        ]

    async def get_knowledge_base(
        self,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
    ) -> KnowledgeBase:
        knowledge_base = self.knowledge_bases.get(knowledge_base_id)
        if knowledge_base is None or knowledge_base.tenant_id != tenant_id:
            raise ValueError("missing")
        return knowledge_base

    async def update_knowledge_base(self, tenant_id: uuid.UUID, current_user_id: uuid.UUID, knowledge_base_id: uuid.UUID, **kwargs: Any) -> KnowledgeBase:
        knowledge_base = await self.get_knowledge_base(tenant_id, knowledge_base_id)
        for field, value in kwargs.items():
            if value is not None:
                if field == "metadata":
                    knowledge_base.metadata_json = value
                else:
                    setattr(knowledge_base, field, value)
        knowledge_base.updated_by = current_user_id
        return knowledge_base

    async def soft_delete_knowledge_base(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
    ) -> KnowledgeBase:
        knowledge_base = await self.get_knowledge_base(tenant_id, knowledge_base_id)
        knowledge_base.status = "deleted"
        knowledge_base.deleted_at = datetime.now(UTC)
        knowledge_base.updated_by = current_user_id
        return knowledge_base

    async def create_document(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        title: str,
        description: str | None = None,
        source_type: str = "upload",
        visibility: str = "private",
        metadata: dict[str, Any] | None = None,
    ) -> Document:
        if knowledge_base_id not in self.knowledge_bases:
            raise ValueError("missing")
        document = build_document(
            tenant_id=tenant_id,
            knowledge_base_id=knowledge_base_id,
            owner_user_id=current_user_id,
            title=title,
            description=description,
            source_type=source_type,
            visibility=visibility,
            metadata=metadata or {},
        )
        self.documents[document.id] = document
        return document

    async def list_documents(
        self,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID | None = None,
    ) -> list[Document]:
        return [
            document
            for document in self.documents.values()
            if document.tenant_id == tenant_id
            and (knowledge_base_id is None or document.knowledge_base_id == knowledge_base_id)
        ]

    async def get_document(self, tenant_id: uuid.UUID, document_id: uuid.UUID) -> Document:
        document = self.documents.get(document_id)
        if document is None or document.tenant_id != tenant_id:
            raise ValueError("missing")
        return document

    async def update_document(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        document_id: uuid.UUID,
        **kwargs: Any,
    ) -> Document:
        document = await self.get_document(tenant_id, document_id)
        for field, value in kwargs.items():
            if value is not None:
                if field == "metadata":
                    document.metadata_json = value
                else:
                    setattr(document, field, value)
        document.updated_by = current_user_id
        return document

    async def soft_delete_document(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        document_id: uuid.UUID,
    ) -> Document:
        document = await self.get_document(tenant_id, document_id)
        document.status = "deleted"
        document.deleted_at = datetime.now(UTC)
        document.updated_by = current_user_id
        return document

    async def create_document_version(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        document_id: uuid.UUID,
        filename: str,
        **kwargs: Any,
    ) -> DocumentVersion:
        document = await self.get_document(tenant_id, document_id)
        version = build_version(
            tenant_id=tenant_id,
            knowledge_base_id=document.knowledge_base_id,
            document_id=document.id,
            version_no=len(self.versions) + 1,
            filename=filename,
            **kwargs,
        )
        self.versions[version.id] = version
        return version

    async def upload_document_version_file(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        document_id: uuid.UUID,
        document_version_id: uuid.UUID,
        file_bytes: bytes,
        filename: str,
        mime_type: str | None = None,
        file_size: int | None = None,
    ) -> DocumentVersion:
        """模拟上传接口返回完成或 outcome-unknown 的版本。"""

        document = await self.get_document(tenant_id, document_id)
        version = self.versions.get(document_version_id)
        if version is None or version.document_id != document.id:
            raise ValueError("missing")
        version.filename = filename
        version.mime_type = mime_type
        version.file_size = file_size
        version.ogx_file_id = "file_123"
        if self.upload_outcome_unknown:
            version.ogx_vector_store_file_id = None
            version.file_status = "uploaded"
            version.index_status = "processing"
            version.error_code = "OGX_OUTCOME_UNKNOWN"
            version.error_message = "attach response timeout"
        else:
            version.ogx_vector_store_file_id = "file_123"
            version.file_status = "completed"
            version.index_status = "completed"
            version.error_code = None
            version.error_message = None
        return version

    async def list_document_versions(
        self,
        tenant_id: uuid.UUID,
        document_id: uuid.UUID,
    ) -> list[DocumentVersion]:
        await self.get_document(tenant_id, document_id)
        return [
            version
            for version in self.versions.values()
            if version.tenant_id == tenant_id and version.document_id == document_id
        ]

    async def activate_document_version(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        document_version_id: uuid.UUID,
    ) -> DocumentVersion:
        version = self.versions.get(document_version_id)
        if version is None or version.tenant_id != tenant_id:
            raise ValueError("missing")
        if version.index_status != "completed":
            raise ValueError("Only completed document versions can be activated.")

        for existing_version in self.versions.values():
            if (
                existing_version.document_id == version.document_id
                and existing_version.id != version.id
                and existing_version.is_active
            ):
                existing_version.is_active = False

        version.is_active = True
        document = self.documents[version.document_id]
        document.current_version_id = version.id
        document.updated_by = current_user_id
        return version

    async def commit(self) -> None:
        """No-op commit hook for routes that finalize write transactions."""

        return None

    async def prepare_for_serialization(self, resource: object) -> None:
        """No-op response preload hook for in-memory route tests."""

        return None

    async def rollback(self) -> None:
        """No-op rollback hook for routes that abort write transactions."""

        return None


class TransactionalKnowledgeStore:
    """Shared committed state for cross-request transaction tests.

    committed_knowledge_bases represents data visible to a new API request.
    """

    def __init__(self) -> None:
        """Initialize committed KnowledgeBase storage."""

        self.committed_knowledge_bases: dict[uuid.UUID, KnowledgeBase] = {}


class TransactionalFakeKnowledgeService:
    """Transaction-aware service fake for cross-request persistence checks.

    Writes stay pending until commit() promotes them into the shared store.
    A fresh service instance can only read committed data, matching independent
    SQLAlchemy sessions across separate HTTP requests.
    """

    def __init__(self, store: TransactionalKnowledgeStore) -> None:
        """Bind the service instance to shared committed state."""

        self.store = store
        self.pending_knowledge_bases: dict[uuid.UUID, KnowledgeBase] = {}

    async def create_knowledge_base(
        self,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        name: str,
        description: str | None = None,
        visibility: str = "private",
        metadata: dict[str, Any] | None = None,
    ) -> KnowledgeBase:
        """Create a pending KnowledgeBase that is invisible until commit()."""

        knowledge_base = build_knowledge_base(
            tenant_id=tenant_id,
            owner_user_id=current_user_id,
            name=name,
            description=description,
            visibility=visibility,
            metadata=metadata or {},
        )
        self.pending_knowledge_bases[knowledge_base.id] = knowledge_base
        return knowledge_base

    async def get_knowledge_base(
        self,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
    ) -> KnowledgeBase:
        """Read only committed KnowledgeBase data for this request."""

        knowledge_base = self.store.committed_knowledge_bases.get(knowledge_base_id)
        if knowledge_base is None or knowledge_base.tenant_id != tenant_id:
            raise ValueError("missing")
        return knowledge_base

    async def list_knowledge_bases(
        self,
        tenant_id: uuid.UUID,
        visibility: str | None = None,
        status: str | None = None,
    ) -> list[KnowledgeBase]:
        """List only committed KnowledgeBase data for this request."""

        return [
            knowledge_base
            for knowledge_base in self.store.committed_knowledge_bases.values()
            if knowledge_base.tenant_id == tenant_id
            and (visibility is None or knowledge_base.visibility == visibility)
            and (status is None or knowledge_base.status == status)
        ]

    async def commit(self) -> None:
        """Promote pending writes to committed cross-request state."""

        self.store.committed_knowledge_bases.update(self.pending_knowledge_bases)
        self.pending_knowledge_bases.clear()

    async def prepare_for_serialization(self, resource: object) -> None:
        """No-op response preload hook because this fake has no expired ORM state."""

        return None

    async def rollback(self) -> None:
        """Discard pending writes after an API exception."""

        self.pending_knowledge_bases.clear()


class ExpiredDocumentVersionService:
    """Service double that async-loads an expired DocumentVersion response field.

    The DocumentVersion instance itself is a real SQLAlchemy ORM object bound to
    an AsyncSession; only the refresh operation is kept local to avoid requiring
    a PostgreSQL server during unit tests.
    """

    def __init__(self, loaded_updated_at: datetime) -> None:
        """Store the timestamp that simulates an async refresh result."""

        self.loaded_updated_at = loaded_updated_at
        self.prepared = False
        self.committed = False
        self.rolled_back = False

    async def prepare_for_serialization(self, resource: object) -> None:
        """Load serializer-required fields before sync serialization."""

        self.prepared = True
        if isinstance(resource, DocumentVersion):
            set_committed_value(resource, "updated_at", self.loaded_updated_at)

    async def commit(self) -> None:
        """Record transaction commit."""

        self.committed = True

    async def rollback(self) -> None:
        """Record transaction rollback."""

        self.rolled_back = True


def build_knowledge_base(
    tenant_id: uuid.UUID,
    owner_user_id: uuid.UUID,
    name: str,
    description: str | None = None,
    visibility: str = "private",
    metadata: dict[str, Any] | None = None,
) -> KnowledgeBase:
    knowledge_base = KnowledgeBase(
        tenant_id=tenant_id,
        name=name,
        description=description,
        visibility=visibility,
        owner_user_id=owner_user_id,
        status="draft",
        metadata_json=metadata or {},
        created_by=owner_user_id,
        updated_by=owner_user_id,
    )
    knowledge_base.id = uuid.uuid4()
    knowledge_base.created_at = datetime.now(UTC)
    knowledge_base.updated_at = knowledge_base.created_at
    return knowledge_base


def build_document(
    tenant_id: uuid.UUID,
    knowledge_base_id: uuid.UUID,
    owner_user_id: uuid.UUID,
    title: str,
    description: str | None = None,
    source_type: str = "upload",
    visibility: str = "private",
    metadata: dict[str, Any] | None = None,
) -> Document:
    document = Document(
        tenant_id=tenant_id,
        knowledge_base_id=knowledge_base_id,
        title=title,
        description=description,
        source_type=source_type,
        visibility=visibility,
        owner_user_id=owner_user_id,
        status="active",
        metadata_json=metadata or {},
        created_by=owner_user_id,
        updated_by=owner_user_id,
    )
    document.id = uuid.uuid4()
    document.created_at = datetime.now(UTC)
    document.updated_at = document.created_at
    return document


def build_version(
    tenant_id: uuid.UUID,
    knowledge_base_id: uuid.UUID,
    document_id: uuid.UUID,
    version_no: int,
    filename: str,
    **kwargs: Any,
) -> DocumentVersion:
    version = DocumentVersion(
        tenant_id=tenant_id,
        knowledge_base_id=knowledge_base_id,
        document_id=document_id,
        version_no=version_no,
        filename=filename,
        file_status=kwargs.get("file_status", "pending_upload"),
        index_status=kwargs.get("index_status", "not_indexed"),
        is_active=False,
        created_by=kwargs.get("created_by"),
    )
    version.id = uuid.uuid4()
    version.created_at = datetime.now(UTC)
    version.updated_at = version.created_at
    return version


@pytest.fixture
def api_context() -> tuple[TestClient, FakeKnowledgeService, FakePermissionService, CurrentUser]:
    tenant_id = uuid.uuid4()
    current_user = CurrentUser(id=uuid.uuid4(), tenant_id=tenant_id)
    knowledge_service = FakeKnowledgeService()
    permission_service = FakePermissionService()

    app.dependency_overrides[get_current_user] = lambda: current_user
    app.dependency_overrides[get_knowledge_service] = lambda: knowledge_service
    app.dependency_overrides[get_permission_service] = lambda: permission_service

    try:
        yield TestClient(app), knowledge_service, permission_service, current_user
    finally:
        app.dependency_overrides.clear()


def test_create_knowledge_base_api(api_context: tuple[TestClient, FakeKnowledgeService, FakePermissionService, CurrentUser]) -> None:
    client, _service, permission_service, current_user = api_context

    response = client.post("/api/v1/knowledge-bases", json={"name": "Engineering KB"})

    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "Engineering KB"
    assert body["tenant_id"] == str(current_user.tenant_id)
    assert body["visibility"] == "private"
    assert permission_service.calls == [
        (current_user.tenant_id, current_user.id, "knowledge_base:create")
    ]


def test_create_knowledge_base_persists_across_independent_requests() -> None:
    """POST-created KnowledgeBase is visible to a later GET in a fresh request."""

    tenant_id = uuid.uuid4()
    current_user = CurrentUser(id=uuid.uuid4(), tenant_id=tenant_id)
    store = TransactionalKnowledgeStore()
    permission_service = FakePermissionService()

    app.dependency_overrides[get_current_user] = lambda: current_user
    app.dependency_overrides[get_permission_service] = lambda: permission_service
    app.dependency_overrides[get_knowledge_service] = lambda: TransactionalFakeKnowledgeService(store)

    try:
        client = TestClient(app)
        create_response = client.post("/api/v1/knowledge-bases", json={"name": "Persistent KB"})
        assert create_response.status_code == 201
        knowledge_base_id = create_response.json()["id"]

        get_response = client.get(f"/api/v1/knowledge-bases/{knowledge_base_id}")

        assert get_response.status_code == 200
        assert get_response.json()["name"] == "Persistent KB"
    finally:
        app.dependency_overrides.clear()


def test_document_version_write_preloads_expired_updated_at_before_serialization() -> None:
    """Expired DocumentVersion.updated_at is loaded before sync serialization."""

    created_at = datetime(2026, 1, 1, tzinfo=UTC)
    loaded_updated_at = datetime(2026, 1, 2, tzinfo=UTC)
    async_engine = create_async_engine("postgresql+asyncpg://user:pass@127.0.0.1:9/missing")
    session = AsyncSession(async_engine, expire_on_commit=False)
    version = DocumentVersion(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        knowledge_base_id=uuid.uuid4(),
        version_no=1,
        filename="handbook.pdf",
        mime_type="application/pdf",
        file_size=128,
        file_hash=None,
        storage_uri=None,
        ogx_file_id="file_real_123",
        ogx_vector_store_file_id="vsf_real_123",
        file_status="completed",
        index_status="completed",
        chunking_strategy=None,
        error_code=None,
        error_message=None,
        is_active=False,
        created_by=None,
        created_at=created_at,
        updated_at=created_at,
    )
    # 状态流转：模拟 PostgreSQL flush 后 server-side updated_at 被标记为 expired。
    make_transient_to_detached(version)
    session.sync_session.add(version)
    session.sync_session.expire(version, ["updated_at"])
    service = ExpiredDocumentVersionService(loaded_updated_at=loaded_updated_at)

    async def return_version() -> DocumentVersion:
        """Return the real ORM object produced by a write workflow."""

        return version

    async def run_persist() -> Any:
        """Execute the same write finalizer used by Knowledge API routes."""

        return await persist_knowledge_write(return_version(), service, serialize_document_version)

    try:
        response = asyncio.run(run_persist())

        assert response.updated_at == loaded_updated_at
        assert response.ogx_file_id == "file_real_123"
        assert response.ogx_vector_store_file_id == "vsf_real_123"
        assert service.prepared is True
        assert service.committed is True
        assert service.rolled_back is False
    finally:
        asyncio.run(session.close())
        asyncio.run(async_engine.dispose())


def test_list_knowledge_bases_api(api_context: tuple[TestClient, FakeKnowledgeService, FakePermissionService, CurrentUser]) -> None:
    client, service, _permission_service, current_user = api_context
    service.knowledge_bases[uuid.uuid4()] = build_knowledge_base(
        current_user.tenant_id,
        current_user.id,
        "Engineering KB",
    )

    response = client.get("/api/v1/knowledge-bases")

    assert response.status_code == 200
    assert response.json()[0]["name"] == "Engineering KB"


def test_create_document_api(api_context: tuple[TestClient, FakeKnowledgeService, FakePermissionService, CurrentUser]) -> None:
    client, service, permission_service, current_user = api_context
    knowledge_base = build_knowledge_base(current_user.tenant_id, current_user.id, "Policy KB")
    service.knowledge_bases[knowledge_base.id] = knowledge_base

    response = client.post(
        "/api/v1/documents",
        json={"knowledge_base_id": str(knowledge_base.id), "title": "Security Policy"},
    )

    assert response.status_code == 201
    assert response.json()["knowledge_base_id"] == str(knowledge_base.id)
    assert permission_service.calls[-1] == (current_user.tenant_id, current_user.id, "document:create")


def test_create_document_version_api(api_context: tuple[TestClient, FakeKnowledgeService, FakePermissionService, CurrentUser]) -> None:
    client, service, _permission_service, current_user = api_context
    knowledge_base = build_knowledge_base(current_user.tenant_id, current_user.id, "Policy KB")
    service.knowledge_bases[knowledge_base.id] = knowledge_base
    document = build_document(current_user.tenant_id, knowledge_base.id, current_user.id, "Handbook")
    service.documents[document.id] = document

    response = client.post(
        f"/api/v1/documents/{document.id}/versions",
        json={"filename": "handbook.pdf"},
    )

    assert response.status_code == 201
    assert response.json()["filename"] == "handbook.pdf"
    assert response.json()["index_status"] == "not_indexed"


def test_upload_document_version_returns_202_when_attach_outcome_is_unknown(
    api_context: tuple[TestClient, FakeKnowledgeService, FakePermissionService, CurrentUser],
) -> None:
    """transport timeout 已持久化为 outcome-unknown 时 API 应返回 202 而不是 502。"""

    client, service, _permission_service, current_user = api_context
    knowledge_base = build_knowledge_base(current_user.tenant_id, current_user.id, "Upload KB")
    knowledge_base.ogx_vector_store_id = "vs_123"
    service.knowledge_bases[knowledge_base.id] = knowledge_base
    document = build_document(current_user.tenant_id, knowledge_base.id, current_user.id, "Guide")
    service.documents[document.id] = document
    version = build_version(
        current_user.tenant_id,
        knowledge_base.id,
        document.id,
        1,
        "guide.txt",
        created_by=current_user.id,
    )
    service.versions[version.id] = version
    service.upload_outcome_unknown = True

    response = client.post(
        f"/api/v1/documents/{document.id}/versions/{version.id}/upload",
        params={"filename": "guide.txt"},
        content=b"hello",
        headers={"content-type": "application/octet-stream"},
    )

    assert response.status_code == 202
    body = response.json()
    assert body["ogx_file_id"] == "file_123"
    assert body["ogx_vector_store_file_id"] is None
    assert body["index_status"] == "processing"
    assert body["error_code"] == "OGX_OUTCOME_UNKNOWN"


def test_activate_completed_document_version_preserves_completed_status(
    api_context: tuple[TestClient, FakeKnowledgeService, FakePermissionService, CurrentUser],
) -> None:
    """A completed version can be activated without changing its index status."""

    client, service, permission_service, current_user = api_context
    knowledge_base = build_knowledge_base(current_user.tenant_id, current_user.id, "Activation KB")
    service.knowledge_bases[knowledge_base.id] = knowledge_base
    document = build_document(
        current_user.tenant_id,
        knowledge_base.id,
        current_user.id,
        "Activation Document",
    )
    service.documents[document.id] = document

    previous_version = build_version(
        current_user.tenant_id,
        knowledge_base.id,
        document.id,
        1,
        "activation-v1.txt",
        created_by=current_user.id,
        file_status="completed",
        index_status="completed",
    )
    previous_version.is_active = True
    service.versions[previous_version.id] = previous_version
    document.current_version_id = previous_version.id

    target_version = build_version(
        current_user.tenant_id,
        knowledge_base.id,
        document.id,
        2,
        "activation-v2.txt",
        created_by=current_user.id,
        file_status="completed",
        index_status="completed",
    )
    service.versions[target_version.id] = target_version

    response = client.post(
        f"/api/v1/documents/{document.id}/versions/{target_version.id}/activate"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(target_version.id)
    assert body["index_status"] == "completed"
    assert body["is_active"] is True
    assert service.versions[target_version.id].index_status == "completed"
    assert service.versions[target_version.id].is_active is True
    assert service.versions[previous_version.id].index_status == "completed"
    assert service.versions[previous_version.id].is_active is False
    assert service.documents[document.id].current_version_id == target_version.id
    assert service.documents[document.id].updated_by == current_user.id
    assert permission_service.calls[-1] == (
        current_user.tenant_id,
        current_user.id,
        "document_version:activate",
    )


def test_permission_denied_returns_403(api_context: tuple[TestClient, FakeKnowledgeService, FakePermissionService, CurrentUser]) -> None:
    client, _service, permission_service, _current_user = api_context
    permission_service.allowed = False

    response = client.post("/api/v1/knowledge-bases", json={"name": "Blocked KB"})

    assert response.status_code == 403


def test_tenant_isolation_returns_404(api_context: tuple[TestClient, FakeKnowledgeService, FakePermissionService, CurrentUser]) -> None:
    client, service, _permission_service, current_user = api_context
    other_tenant_kb = build_knowledge_base(uuid.uuid4(), current_user.id, "Other KB")
    service.knowledge_bases[other_tenant_kb.id] = other_tenant_kb

    response = client.get(f"/api/v1/knowledge-bases/{other_tenant_kb.id}")

    assert response.status_code == 404

