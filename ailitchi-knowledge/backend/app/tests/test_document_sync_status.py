"""
文件职责：
验证 DocumentVersion 与 OGX File / VectorStoreFile 的同步状态查询。

所属模块：
Knowledge Core 与 OGX Adapter 集成测试。

不负责内容：
- 不连接真实 OGX。
- 不测试 RAG、Retrieval、Agent、Expert 或前端。
- 不修改数据库结构。
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from app.modules.knowledge.models import Document, DocumentVersion, KnowledgeBase
from app.modules.knowledge.service import KnowledgeService
from app.modules.ogx_adapter.exceptions import OGXRequestError, OGXUnavailableError
from app.modules.ogx_adapter.types import OGXFileStatus, OGXVectorStoreFile


class FakeKnowledgeRepository:
    """同步状态测试仓储。

    只提供 KnowledgeService 查询状态所需的读取和 flush 能力。
    """

    def __init__(
        self,
        *,
        knowledge_base: KnowledgeBase,
        document: Document,
        version: DocumentVersion | None,
    ) -> None:
        self.knowledge_base = knowledge_base
        self.document = document
        self.version = version
        self.flush_count = 0

    async def get_knowledge_base(
        self,
        tenant_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
    ) -> KnowledgeBase | None:
        """按租户和知识库主键读取知识库。"""

        if self.knowledge_base.tenant_id == tenant_id and self.knowledge_base.id == knowledge_base_id:
            return self.knowledge_base
        return None

    async def get_document(self, tenant_id: uuid.UUID, document_id: uuid.UUID) -> Document | None:
        """按租户和文档主键读取文档。"""

        if self.document.tenant_id == tenant_id and self.document.id == document_id:
            return self.document
        return None

    async def get_document_version(
        self,
        tenant_id: uuid.UUID,
        document_version_id: uuid.UUID,
    ) -> DocumentVersion | None:
        """按租户和文档版本主键读取版本。"""

        if self.version and self.version.tenant_id == tenant_id and self.version.id == document_version_id:
            return self.version
        return None

    async def flush(self) -> None:
        """记录状态刷新写回次数。"""

        self.flush_count += 1


class StaticFileStatusAdapter:
    """返回固定 OGX File 状态的测试适配器。"""

    def __init__(self, status: str) -> None:
        self.status = status
        self.calls: list[str] = []

    def get_file_status(self, ogx_file_id: str) -> OGXFileStatus:
        """记录查询的 OGX File ID 并返回预设状态。"""

        self.calls.append(ogx_file_id)
        return OGXFileStatus(
            id=ogx_file_id,
            filename="guide.txt",
            purpose="user_data",
            status=self.status,
            raw={"id": ogx_file_id, "status": self.status},
        )


class FailingFileStatusAdapter:
    """模拟 OGX File 状态查询失败的测试适配器。"""

    def get_file_status(self, ogx_file_id: str) -> OGXFileStatus:
        """抛出统一 OGX 异常。"""

        raise OGXUnavailableError("OGX status unavailable")


class StaticVectorStoreFileStatusAdapter:
    """返回固定 OGX VectorStoreFile 状态的测试适配器。"""

    def __init__(
        self,
        status: str,
        *,
        last_error_code: str | None = None,
        last_error_message: str | None = None,
    ) -> None:
        self.status = status
        self.last_error_code = last_error_code
        self.last_error_message = last_error_message
        self.calls: list[dict[str, str]] = []
        self.lookup_calls: list[dict[str, str]] = []

    def _build(self, *, vector_store_id: str, file_id: str) -> OGXVectorStoreFile:
        raw: dict[str, Any] = {"id": file_id, "status": self.status}
        if self.last_error_code or self.last_error_message:
            raw["last_error"] = {
                "code": self.last_error_code,
                "message": self.last_error_message,
            }
        return OGXVectorStoreFile(
            id=file_id,
            vector_store_id=vector_store_id,
            file_id=file_id,
            status=self.status,
            last_error_code=self.last_error_code,
            last_error_message=self.last_error_message,
            raw=raw,
        )

    def get_vector_store_file_status(
        self,
        *,
        vector_store_id: str,
        vector_store_file_id: str,
    ) -> OGXVectorStoreFile:
        """记录绑定 ID 查询参数并返回预设状态。"""

        self.calls.append(
            {
                "vector_store_id": vector_store_id,
                "vector_store_file_id": vector_store_file_id,
            }
        )
        return self._build(vector_store_id=vector_store_id, file_id=vector_store_file_id)

    def get_vector_store_file_by_file_id(
        self,
        *,
        vector_store_id: str,
        file_id: str,
    ) -> OGXVectorStoreFile:
        """记录 OGX File ID reconciliation 查询。"""

        self.lookup_calls.append({"vector_store_id": vector_store_id, "file_id": file_id})
        return self._build(vector_store_id=vector_store_id, file_id=file_id)


class MissingVectorStoreFileStatusAdapter:
    """模拟 OGX attach 请求仍在执行，绑定暂时 404。"""

    def __init__(self) -> None:
        self.lookup_calls: list[dict[str, str]] = []

    def get_vector_store_file_by_file_id(
        self,
        *,
        vector_store_id: str,
        file_id: str,
    ) -> OGXVectorStoreFile:
        self.lookup_calls.append({"vector_store_id": vector_store_id, "file_id": file_id})
        raise OGXRequestError("not found", status_code=404, response_body={"detail": "not found"})


def test_get_document_version_sync_status_maps_ogx_completed_to_local_completed() -> None:
    """OGX completed/indexed 应同步为本地 completed。"""

    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    knowledge_base, document, version = build_synced_document_graph(tenant_id, current_user_id)
    repository = FakeKnowledgeRepository(
        knowledge_base=knowledge_base,
        document=document,
        version=version,
    )
    service = KnowledgeService(
        repository,
        file_adapter=StaticFileStatusAdapter("completed"),
        vector_store_file_adapter=StaticVectorStoreFileStatusAdapter("indexed"),
    )

    sync_status = asyncio.run(
        service.get_document_version_sync_status(
            tenant_id=tenant_id,
            document_id=document.id,
            document_version_id=version.id,
        )
    )

    assert sync_status.document_version_id == version.id
    assert sync_status.ogx_file_id == "file_123"
    assert sync_status.ogx_vector_store_file_id == "vsf_123"
    assert sync_status.file_status == "completed"
    assert sync_status.index_status == "completed"
    assert sync_status.ogx_status == "file=completed; vector_store_file=indexed"
    assert sync_status.error_message is None
    assert repository.flush_count == 1


def test_get_document_version_sync_status_maps_ogx_processing_to_local_processing() -> None:
    """OGX processing/in_progress 应同步为本地 processing。"""

    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    knowledge_base, document, version = build_synced_document_graph(tenant_id, current_user_id)
    repository = FakeKnowledgeRepository(
        knowledge_base=knowledge_base,
        document=document,
        version=version,
    )
    service = KnowledgeService(
        repository,
        file_adapter=StaticFileStatusAdapter("processing"),
        vector_store_file_adapter=StaticVectorStoreFileStatusAdapter("in_progress"),
    )

    sync_status = asyncio.run(
        service.get_document_version_sync_status(
            tenant_id=tenant_id,
            document_id=document.id,
            document_version_id=version.id,
        )
    )

    assert sync_status.file_status == "processing"
    assert sync_status.index_status == "processing"
    assert sync_status.ogx_status == "file=processing; vector_store_file=in_progress"
    assert repository.flush_count == 1


def test_get_document_version_sync_status_marks_failed_when_ogx_failed() -> None:
    """OGX failed 应同步为本地 failed 并保留错误信息。"""

    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    knowledge_base, document, version = build_synced_document_graph(tenant_id, current_user_id)
    repository = FakeKnowledgeRepository(
        knowledge_base=knowledge_base,
        document=document,
        version=version,
    )
    service = KnowledgeService(
        repository,
        file_adapter=StaticFileStatusAdapter("failed"),
        vector_store_file_adapter=StaticVectorStoreFileStatusAdapter(
            "failed",
            last_error_code="server_error",
            last_error_message="No chunks were generated from the file",
        ),
    )

    sync_status = asyncio.run(
        service.get_document_version_sync_status(
            tenant_id=tenant_id,
            document_id=document.id,
            document_version_id=version.id,
        )
    )

    assert sync_status.file_status == "failed"
    assert sync_status.index_status == "failed"
    assert sync_status.error_code == "server_error"
    assert sync_status.error_message == "No chunks were generated from the file"
    assert version.error_code == "server_error"
    assert version.error_message == "No chunks were generated from the file"
    assert repository.flush_count == 1


def test_get_document_version_sync_status_preserves_local_state_when_ogx_unavailable() -> None:
    """状态查询网络失败不能把远端资源误判为 failed。"""

    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    knowledge_base, document, version = build_synced_document_graph(tenant_id, current_user_id)
    repository = FakeKnowledgeRepository(
        knowledge_base=knowledge_base,
        document=document,
        version=version,
    )
    service = KnowledgeService(
        repository,
        file_adapter=FailingFileStatusAdapter(),
        vector_store_file_adapter=StaticVectorStoreFileStatusAdapter("in_progress"),
    )

    sync_status = asyncio.run(
        service.get_document_version_sync_status(
            tenant_id=tenant_id,
            document_id=document.id,
            document_version_id=version.id,
        )
    )

    assert sync_status.file_status == "uploaded"
    assert sync_status.index_status == "processing"
    assert sync_status.ogx_status is None
    assert sync_status.error_code == "OGXUnavailableError"
    assert "OGX status unavailable" in str(sync_status.error_message)
    assert version.error_code == "OGXUnavailableError"
    assert repository.flush_count == 1


def test_sync_status_reconciles_missing_vector_store_mapping_by_ogx_file_id() -> None:
    """只有 ogx_file_id 时应按 File ID 查询并 adopt VectorStoreFile。"""

    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    knowledge_base, document, version = build_synced_document_graph(tenant_id, current_user_id)
    version.ogx_vector_store_file_id = None
    version.error_code = "OGX_OUTCOME_UNKNOWN"
    version.error_message = "attach response timeout"
    adapter = StaticVectorStoreFileStatusAdapter("completed")
    repository = FakeKnowledgeRepository(
        knowledge_base=knowledge_base,
        document=document,
        version=version,
    )
    service = KnowledgeService(
        repository,
        file_adapter=StaticFileStatusAdapter("completed"),
        vector_store_file_adapter=adapter,
    )

    sync_status = asyncio.run(
        service.get_document_version_sync_status(
            tenant_id=tenant_id,
            document_id=document.id,
            document_version_id=version.id,
        )
    )

    assert adapter.lookup_calls == [{"vector_store_id": "vs_123", "file_id": "file_123"}]
    assert sync_status.ogx_vector_store_file_id == "file_123"
    assert sync_status.file_status == "completed"
    assert sync_status.index_status == "completed"
    assert version.error_code is None
    assert version.error_message is None


def test_sync_status_keeps_outcome_unknown_when_binding_lookup_is_temporarily_404() -> None:
    """attach timeout 后 lookup 404 不能自动 re-attach 或误标记 failed。"""

    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    knowledge_base, document, version = build_synced_document_graph(tenant_id, current_user_id)
    version.ogx_vector_store_file_id = None
    version.file_status = "uploaded"
    version.index_status = "processing"
    version.error_code = "OGX_OUTCOME_UNKNOWN"
    version.error_message = "attach response timeout"
    adapter = MissingVectorStoreFileStatusAdapter()
    repository = FakeKnowledgeRepository(
        knowledge_base=knowledge_base,
        document=document,
        version=version,
    )
    service = KnowledgeService(
        repository,
        file_adapter=StaticFileStatusAdapter("completed"),
        vector_store_file_adapter=adapter,
    )

    sync_status = asyncio.run(
        service.get_document_version_sync_status(
            tenant_id=tenant_id,
            document_id=document.id,
            document_version_id=version.id,
        )
    )

    assert adapter.lookup_calls == [{"vector_store_id": "vs_123", "file_id": "file_123"}]
    assert sync_status.ogx_vector_store_file_id is None
    assert sync_status.file_status == "completed"
    assert sync_status.index_status == "processing"
    assert version.error_code == "OGX_OUTCOME_UNKNOWN"
    assert version.error_message == "attach response timeout"


def test_retry_index_reconciles_existing_ogx_file_instead_of_blind_reset() -> None:
    """failed 版本已有 OGX File 时，retry 应先对账并 adopt completed binding。"""

    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    knowledge_base, document, version = build_synced_document_graph(tenant_id, current_user_id)
    version.ogx_vector_store_file_id = None
    version.file_status = "uploaded"
    version.index_status = "failed"
    version.error_code = "OGXUnavailableError"
    version.error_message = "previous status query failed"
    adapter = StaticVectorStoreFileStatusAdapter("completed")
    repository = FakeKnowledgeRepository(
        knowledge_base=knowledge_base,
        document=document,
        version=version,
    )
    service = KnowledgeService(
        repository,
        file_adapter=StaticFileStatusAdapter("completed"),
        vector_store_file_adapter=adapter,
    )

    retried = asyncio.run(
        service.retry_index(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            document_version_id=version.id,
        )
    )

    assert adapter.lookup_calls == [{"vector_store_id": "vs_123", "file_id": "file_123"}]
    assert retried.ogx_vector_store_file_id == "file_123"
    assert retried.index_status == "completed"
    assert retried.error_code is None
    assert retried.error_message is None


def test_get_document_version_sync_status_raises_value_error_when_version_missing() -> None:
    """查询不存在的版本应由业务层抛出 ValueError，API 层可转换为 404。"""

    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    knowledge_base, document, _version = build_synced_document_graph(tenant_id, current_user_id)
    repository = FakeKnowledgeRepository(
        knowledge_base=knowledge_base,
        document=document,
        version=None,
    )
    service = KnowledgeService(repository)

    with pytest.raises(ValueError):
        asyncio.run(
            service.get_document_version_sync_status(
                tenant_id=tenant_id,
                document_id=document.id,
                document_version_id=uuid.uuid4(),
            )
        )


def build_synced_document_graph(
    tenant_id: uuid.UUID,
    current_user_id: uuid.UUID,
) -> tuple[KnowledgeBase, Document, DocumentVersion]:
    """构造已经完成 OGX ID 映射的文档版本测试对象。"""

    # Ailitchi 知识库主键，用于关联 Document。
    knowledge_base_id = uuid.uuid4()
    # Ailitchi 文档主键，用于关联 DocumentVersion。
    document_id = uuid.uuid4()
    # Ailitchi 文档版本主键，用于同步状态查询。
    document_version_id = uuid.uuid4()
    now = datetime.now(UTC)
    knowledge_base = KnowledgeBase(
        id=knowledge_base_id,
        tenant_id=tenant_id,
        name="Engineering KB",
        visibility="private",
        status="draft",
        owner_user_id=current_user_id,
        ogx_vector_store_id="vs_123",
        metadata_json={},
        created_at=now,
        updated_at=now,
    )
    document = Document(
        id=document_id,
        tenant_id=tenant_id,
        knowledge_base_id=knowledge_base_id,
        title="Guide",
        source_type="upload",
        visibility="private",
        status="active",
        owner_user_id=current_user_id,
        metadata_json={},
        created_at=now,
        updated_at=now,
    )
    version = DocumentVersion(
        id=document_version_id,
        tenant_id=tenant_id,
        knowledge_base_id=knowledge_base_id,
        document_id=document_id,
        version_no=1,
        filename="guide.txt",
        ogx_file_id="file_123",
        ogx_vector_store_file_id="vsf_123",
        file_status="uploaded",
        index_status="processing",
        is_active=False,
        created_by=current_user_id,
        created_at=now,
        updated_at=now,
    )
    return knowledge_base, document, version
