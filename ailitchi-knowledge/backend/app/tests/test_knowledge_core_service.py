import asyncio
import uuid
from typing import Any

from app.modules.knowledge.models import Document, DocumentVersion, KnowledgeBase
from app.modules.knowledge.service import KnowledgePermissionService, KnowledgeService


class FakeKnowledgeRepository:
    def __init__(self) -> None:
        self.knowledge_bases: dict[uuid.UUID, KnowledgeBase] = {}
        self.documents: dict[uuid.UUID, Document] = {}
        self.versions: dict[uuid.UUID, DocumentVersion] = {}

    async def flush(self) -> None:
        return None

    async def get_knowledge_base(
        self,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        include_deleted: bool = False,
    ) -> KnowledgeBase | None:
        knowledge_base = self.knowledge_bases.get(knowledge_base_id)
        if knowledge_base is None or knowledge_base.tenant_id != tenant_id:
            return None
        if knowledge_base.deleted_at is not None and not include_deleted:
            return None
        return knowledge_base

    async def list_knowledge_bases(
        self,
        tenant_id: uuid.UUID,
        visibility: str | None = None,
        status: str | None = None,
    ) -> list[KnowledgeBase]:
        result = [
            knowledge_base
            for knowledge_base in self.knowledge_bases.values()
            if knowledge_base.tenant_id == tenant_id and knowledge_base.deleted_at is None
        ]
        if visibility is not None:
            result = [knowledge_base for knowledge_base in result if knowledge_base.visibility == visibility]
        if status is not None:
            result = [knowledge_base for knowledge_base in result if knowledge_base.status == status]
        return result

    async def create_knowledge_base(self, **kwargs: Any) -> KnowledgeBase:
        knowledge_base = KnowledgeBase(**kwargs)
        knowledge_base.id = uuid.uuid4()
        self.knowledge_bases[knowledge_base.id] = knowledge_base
        return knowledge_base

    async def get_document(
        self,
        tenant_id: uuid.UUID,
        document_id: uuid.UUID,
        include_deleted: bool = False,
    ) -> Document | None:
        document = self.documents.get(document_id)
        if document is None or document.tenant_id != tenant_id:
            return None
        if document.deleted_at is not None and not include_deleted:
            return None
        return document

    async def list_documents(
        self,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID | None = None,
    ) -> list[Document]:
        result = [
            document
            for document in self.documents.values()
            if document.tenant_id == tenant_id and document.deleted_at is None
        ]
        if knowledge_base_id is not None:
            result = [document for document in result if document.knowledge_base_id == knowledge_base_id]
        return result

    async def create_document(self, **kwargs: Any) -> Document:
        document = Document(**kwargs)
        document.id = uuid.uuid4()
        self.documents[document.id] = document
        return document

    async def get_next_document_version_no(self, tenant_id: uuid.UUID, document_id: uuid.UUID) -> int:
        version_numbers = [
            version.version_no
            for version in self.versions.values()
            if version.tenant_id == tenant_id and version.document_id == document_id
        ]
        return max(version_numbers, default=0) + 1

    async def get_document_version(
        self,
        tenant_id: uuid.UUID,
        document_version_id: uuid.UUID,
    ) -> DocumentVersion | None:
        version = self.versions.get(document_version_id)
        if version is None or version.tenant_id != tenant_id:
            return None
        return version

    async def list_document_versions(
        self,
        tenant_id: uuid.UUID,
        document_id: uuid.UUID,
    ) -> list[DocumentVersion]:
        return [
            version
            for version in self.versions.values()
            if version.tenant_id == tenant_id and version.document_id == document_id
        ]

    async def create_document_version(self, **kwargs: Any) -> DocumentVersion:
        version = DocumentVersion(**kwargs)
        version.id = uuid.uuid4()
        self.versions[version.id] = version
        return version


class FakePermissionService:
    def __init__(self, allowed: bool = True) -> None:
        self.allowed = allowed
        self.calls: list[tuple[uuid.UUID, uuid.UUID, str]] = []

    async def user_has_permission(self, tenant_id: uuid.UUID, user_id: uuid.UUID, code: str) -> bool:
        self.calls.append((tenant_id, user_id, code))
        return self.allowed


def build_service(
    repository: FakeKnowledgeRepository | None = None,
    permission_service: FakePermissionService | None = None,
) -> tuple[KnowledgeService, FakeKnowledgeRepository, FakePermissionService]:
    repository = repository or FakeKnowledgeRepository()
    permission_service = permission_service or FakePermissionService()
    service = KnowledgeService(repository, permission_service=permission_service)
    return service, repository, permission_service


def test_create_knowledge_base() -> None:
    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    service, _repository, permission_service = build_service()

    knowledge_base = asyncio.run(
        service.create_knowledge_base(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            name="Engineering KB",
        )
    )

    assert knowledge_base.tenant_id == tenant_id
    assert knowledge_base.owner_user_id == current_user_id
    assert knowledge_base.created_by == current_user_id
    assert knowledge_base.updated_by == current_user_id
    assert knowledge_base.status == "draft"
    assert knowledge_base.visibility == "private"
    assert permission_service.calls == [(tenant_id, current_user_id, "knowledge_base:create")]


def test_tenant_isolation() -> None:
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    current_user_id = uuid.uuid4()
    service, _repository, _permission_service = build_service()

    asyncio.run(service.create_knowledge_base(tenant_a, current_user_id, "Tenant A KB"))
    asyncio.run(service.create_knowledge_base(tenant_b, current_user_id, "Tenant B KB"))

    result = asyncio.run(service.list_knowledge_bases(tenant_a))

    assert len(result) == 1
    assert result[0].tenant_id == tenant_a


def test_soft_delete_knowledge_base() -> None:
    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    service, _repository, _permission_service = build_service()
    knowledge_base = asyncio.run(service.create_knowledge_base(tenant_id, current_user_id, "Legacy KB"))

    deleted = asyncio.run(service.soft_delete_knowledge_base(tenant_id, current_user_id, knowledge_base.id))
    visible = asyncio.run(service.list_knowledge_bases(tenant_id))

    assert deleted.status == "deleted"
    assert deleted.deleted_at is not None
    assert deleted.updated_by == current_user_id
    assert visible == []


def test_create_document() -> None:
    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    service, _repository, permission_service = build_service()
    knowledge_base = asyncio.run(service.create_knowledge_base(tenant_id, current_user_id, "Policy KB"))

    document = asyncio.run(
        service.create_document(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base_id=knowledge_base.id,
            title="Security Policy",
        )
    )

    assert document.tenant_id == tenant_id
    assert document.knowledge_base_id == knowledge_base.id
    assert document.owner_user_id == current_user_id
    assert document.created_by == current_user_id
    assert document.status == "active"
    assert permission_service.calls[-1] == (tenant_id, current_user_id, "document:create")


def test_document_version_increment() -> None:
    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    service, _repository, _permission_service = build_service()
    knowledge_base = asyncio.run(service.create_knowledge_base(tenant_id, current_user_id, "Policy KB"))
    document = asyncio.run(service.create_document(tenant_id, current_user_id, knowledge_base.id, "Handbook"))

    first = asyncio.run(service.create_document_version(tenant_id, current_user_id, document.id, "handbook-v1.pdf"))
    second = asyncio.run(service.create_document_version(tenant_id, current_user_id, document.id, "handbook-v2.pdf"))

    assert first.version_no == 1
    assert second.version_no == 2
    assert second.file_status == "pending_upload"
    assert second.index_status == "not_indexed"


def test_activate_document_version() -> None:
    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    service, _repository, _permission_service = build_service()

    knowledge_base = asyncio.run(
        service.create_knowledge_base(
            tenant_id,
            current_user_id,
            "Policy KB",
        )
    )

    document = asyncio.run(
        service.create_document(
            tenant_id,
            current_user_id,
            knowledge_base.id,
            "Handbook",
        )
    )

    old_version = asyncio.run(
        service.create_document_version(
            tenant_id,
            current_user_id,
            document.id,
            "v1.pdf",
        )
    )

    new_version = asyncio.run(
        service.create_document_version(
            tenant_id,
            current_user_id,
            document.id,
            "v2.pdf",
        )
    )

    # 两个版本都已经完成索引。
    old_version.index_status = "completed"
    old_version.is_active = True
    document.current_version_id = old_version.id

    new_version.index_status = "completed"

    activated = asyncio.run(
        service.activate_document_version(
            tenant_id,
            current_user_id,
            new_version.id,
        )
    )

    # 新版本成为当前生效版本。
    assert activated.id == new_version.id
    assert activated.is_active is True
    assert activated.index_status == "completed"

    # Document 指针切换到新版本。
    assert document.current_version_id == new_version.id

    # 旧版本只取消 active，不破坏已经完成的索引状态。
    assert old_version.is_active is False
    assert old_version.index_status == "completed"

    # 新版本保持 completed。
    assert new_version.is_active is True
    assert new_version.index_status == "completed"


def test_private_visibility_permission() -> None:
    tenant_id = uuid.uuid4()
    owner_user_id = uuid.uuid4()
    other_user_id = uuid.uuid4()
    knowledge_base = KnowledgeBase(
        tenant_id=tenant_id,
        name="Private KB",
        visibility="private",
        owner_user_id=owner_user_id,
        status="draft",
        metadata_json={},
    )

    permission_service = KnowledgePermissionService()

    assert permission_service.check_kb_access(knowledge_base, tenant_id, owner_user_id) is True
    assert permission_service.check_kb_access(knowledge_base, tenant_id, other_user_id) is False


def test_retry_index_resets_failed_version_to_not_indexed() -> None:
    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    service, _repository, _permission_service = build_service()
    knowledge_base = asyncio.run(service.create_knowledge_base(tenant_id, current_user_id, "Policy KB"))
    document = asyncio.run(service.create_document(tenant_id, current_user_id, knowledge_base.id, "Handbook"))
    version = asyncio.run(service.create_document_version(tenant_id, current_user_id, document.id, "v1.pdf"))
    version.index_status = "failed"
    version.error_code = "INDEX_FAILED"
    version.error_message = "worker timeout"

    retried = asyncio.run(service.retry_index(tenant_id, current_user_id, version.id))

    assert retried.index_status == "not_indexed"
    assert retried.error_code is None
    assert retried.error_message is None
