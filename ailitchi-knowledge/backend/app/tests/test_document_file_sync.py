"""
模块名称：DocumentVersion 文件同步测试模块

模块职责：
验证 DocumentVersion 与 OGX File / VectorStoreFile 的最小同步闭环。

主要能力：
- 覆盖 VectorStoreFile Adapter 参数转换。
- 覆盖文档版本上传与绑定成功后的状态写入。
- 覆盖 OGX 调用失败后的错误状态保存。
- 覆盖权限失败时不调用外部 OGX。

不负责：
- 不连接真实 OGX。
- 不测试 RAG、Retrieval、Agent 或前端。
- 不修改数据库结构。

依赖：
- pytest
- KnowledgeService
- OGX Adapter fake transport
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest

from app.modules.knowledge.models import Document, DocumentVersion, KnowledgeBase
from app.modules.knowledge.service import KnowledgeService
from app.modules.ogx_adapter.client import OGXClient
from app.modules.ogx_adapter.exceptions import OGXRequestError, OGXUnavailableError
from app.modules.ogx_adapter.types import OGXFileInfo, OGXVectorStoreFile
from app.modules.ogx_adapter.vector_store_file_adapter import VectorStoreFileAdapter


@dataclass
class FakeHTTPResponse:
    """测试用 HTTP 响应对象。"""

    status_code: int
    body: dict[str, Any]

    def json(self) -> dict[str, Any]:
        """返回模拟 JSON 响应。"""

        return self.body


class FakeTransport:
    """记录 OGX HTTP 请求的测试传输层。"""

    def __init__(self, response: FakeHTTPResponse) -> None:
        self.response = response
        self.calls: list[dict[str, Any]] = []

    def request(
        self,
        *,
        method: str,
        url: str,
        headers: dict[str, str],
        timeout: float,
        json_body: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
    ) -> FakeHTTPResponse:
        """记录请求参数并返回预设响应。"""

        self.calls.append(
            {
                "method": method,
                "url": url,
                "json_body": json_body,
                "files": files,
            }
        )
        return self.response


class FakeKnowledgeRepository:
    """DocumentVersion 文件同步测试仓储。"""

    def __init__(
        self,
        *,
        knowledge_base: KnowledgeBase,
        document: Document,
        version: DocumentVersion,
    ) -> None:
        self.knowledge_base = knowledge_base
        self.document = document
        self.version = version
        self.flush_count = 0
        self.commit_count = 0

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

        if self.version.tenant_id == tenant_id and self.version.id == document_version_id:
            return self.version
        return None

    async def flush(self) -> None:
        """记录业务层 flush 次数。"""

        self.flush_count += 1

    async def commit(self) -> None:
        """记录业务层建立持久化 checkpoint 的次数。"""

        self.commit_count += 1


class PermissionServiceStub:
    """测试用权限服务。"""

    def __init__(self, allowed: bool) -> None:
        self.allowed = allowed
        self.checked_codes: list[str] = []

    async def user_has_permission(self, tenant_id: uuid.UUID, user_id: uuid.UUID, code: str) -> bool:
        """记录权限码并返回预设判断结果。"""

        self.checked_codes.append(code)
        return self.allowed


class SuccessfulFileAdapter:
    """返回固定 OGX File 的测试适配器。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def upload(
        self,
        *,
        file_bytes: bytes,
        filename: str,
        purpose: str = "user_data",
        metadata: dict[str, Any] | None = None,
    ) -> OGXFileInfo:
        """记录上传请求并返回模拟 OGX File 信息。"""

        self.calls.append(
            {
                "file_bytes": file_bytes,
                "filename": filename,
                "purpose": purpose,
                "metadata": metadata,
            }
        )
        return OGXFileInfo(
            id="file_123",
            filename=filename,
            purpose=purpose,
            status="uploaded",
            raw={"id": "file_123", "filename": filename, "purpose": purpose, "status": "uploaded"},
        )

    def get_file_status(self, ogx_file_id: str) -> OGXFileInfo:
        """返回已存在 OGX File 的状态，供重复上传 reconciliation 使用。"""

        return OGXFileInfo(
            id=ogx_file_id,
            filename="guide.txt",
            purpose="user_data",
            status="uploaded",
            raw={"id": ogx_file_id, "status": "uploaded"},
        )


class FailingFileAdapter:
    """模拟 OGX File API 不可用的适配器。"""

    def __init__(self) -> None:
        self.calls = 0

    def upload(
        self,
        *,
        file_bytes: bytes,
        filename: str,
        purpose: str = "user_data",
        metadata: dict[str, Any] | None = None,
    ) -> OGXFileInfo:
        """抛出统一 OGX 异常。"""

        self.calls += 1
        raise OGXUnavailableError("OGX file upload unavailable")


class SuccessfulVectorStoreFileAdapter:
    """返回固定 OGX VectorStoreFile 的测试适配器。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def attach_file_to_vector_store(
        self,
        *,
        vector_store_id: str,
        file_id: str,
        metadata: dict[str, Any] | None = None,
        attributes: dict[str, str | int | float | bool] | None = None,
        chunking_strategy: dict[str, Any] | None = None,
    ) -> OGXVectorStoreFile:
        """记录绑定请求并返回模拟绑定结果。"""

        self.calls.append(
            {
                "vector_store_id": vector_store_id,
                "file_id": file_id,
                "metadata": metadata,
                "attributes": attributes,
                "chunking_strategy": chunking_strategy,
            }
        )
        return OGXVectorStoreFile(
            id="vsf_123",
            vector_store_id=vector_store_id,
            file_id=file_id,
            status="indexed",
            raw={"id": "vsf_123", "vector_store_id": vector_store_id, "file_id": file_id},
        )


class TimeoutVectorStoreFileAdapter:
    """模拟 attach 请求已经发出但客户端发生传输超时。"""

    def __init__(self) -> None:
        self.attach_calls: list[dict[str, Any]] = []

    def attach_file_to_vector_store(
        self,
        *,
        vector_store_id: str,
        file_id: str,
        metadata: dict[str, Any] | None = None,
        attributes: dict[str, str | int | float | bool] | None = None,
        chunking_strategy: dict[str, Any] | None = None,
    ) -> OGXVectorStoreFile:
        self.attach_calls.append({"vector_store_id": vector_store_id, "file_id": file_id})
        raise OGXUnavailableError("timed out while waiting for attach response")


class CheckpointAssertingVectorStoreFileAdapter(SuccessfulVectorStoreFileAdapter):
    """验证 attach 发起前 File 映射已经 durable commit。"""

    def __init__(self, repository: FakeKnowledgeRepository, version: DocumentVersion) -> None:
        super().__init__()
        self.repository = repository
        self.version = version

    def attach_file_to_vector_store(
        self,
        *,
        vector_store_id: str,
        file_id: str,
        metadata: dict[str, Any] | None = None,
        attributes: dict[str, str | int | float | bool] | None = None,
        chunking_strategy: dict[str, Any] | None = None,
    ) -> OGXVectorStoreFile:
        assert self.repository.commit_count == 1
        assert self.version.ogx_file_id == "file_123"
        assert self.version.file_status == "uploaded"
        return super().attach_file_to_vector_store(
            vector_store_id=vector_store_id,
            file_id=file_id,
            metadata=metadata,
            attributes=attributes,
            chunking_strategy=chunking_strategy,
        )


class MissingVectorStoreFileAdapter:
    """模拟 outcome-unknown 后 OGX 暂时还查不到绑定。"""

    def __init__(self) -> None:
        self.lookup_calls: list[dict[str, str]] = []
        self.attach_calls: list[dict[str, str]] = []

    def get_vector_store_file_by_file_id(
        self,
        *,
        vector_store_id: str,
        file_id: str,
    ) -> OGXVectorStoreFile:
        self.lookup_calls.append({"vector_store_id": vector_store_id, "file_id": file_id})
        raise OGXRequestError("not found", status_code=404, response_body={"detail": "not found"})

    def attach_file_to_vector_store(
        self,
        *,
        vector_store_id: str,
        file_id: str,
        metadata: dict[str, Any] | None = None,
        attributes: dict[str, str | int | float | bool] | None = None,
        chunking_strategy: dict[str, Any] | None = None,
    ) -> OGXVectorStoreFile:
        self.attach_calls.append({"vector_store_id": vector_store_id, "file_id": file_id})
        raise AssertionError("outcome-unknown must not auto re-attach")


class CompletedLookupVectorStoreFileAdapter:
    """模拟远端 attach 已成功但本地 mapping 尚未提交的恢复场景。"""

    def __init__(self) -> None:
        self.lookup_calls: list[dict[str, str]] = []
        self.attach_calls: list[dict[str, str]] = []

    def get_vector_store_file_by_file_id(
        self,
        *,
        vector_store_id: str,
        file_id: str,
    ) -> OGXVectorStoreFile:
        self.lookup_calls.append({"vector_store_id": vector_store_id, "file_id": file_id})
        return OGXVectorStoreFile(
            id=file_id,
            vector_store_id=vector_store_id,
            file_id=file_id,
            status="completed",
            raw={"id": file_id, "vector_store_id": vector_store_id, "status": "completed"},
        )

    def attach_file_to_vector_store(
        self,
        *,
        vector_store_id: str,
        file_id: str,
        metadata: dict[str, Any] | None = None,
        attributes: dict[str, str | int | float | bool] | None = None,
        chunking_strategy: dict[str, Any] | None = None,
    ) -> OGXVectorStoreFile:
        self.attach_calls.append({"vector_store_id": vector_store_id, "file_id": file_id})
        raise AssertionError("existing File ID must reconcile before re-attach")


class FailedStatusVectorStoreFileAdapter:
    """返回 HTTP 成功但 OGX 索引状态 failed + last_error。"""

    def attach_file_to_vector_store(
        self,
        *,
        vector_store_id: str,
        file_id: str,
        metadata: dict[str, Any] | None = None,
        attributes: dict[str, str | int | float | bool] | None = None,
        chunking_strategy: dict[str, Any] | None = None,
    ) -> OGXVectorStoreFile:
        return OGXVectorStoreFile(
            id=file_id,
            vector_store_id=vector_store_id,
            file_id=file_id,
            status="failed",
            last_error_code="server_error",
            last_error_message="No chunks were generated from the file",
            raw={
                "id": file_id,
                "status": "failed",
                "last_error": {
                    "code": "server_error",
                    "message": "No chunks were generated from the file",
                },
            },
        )


def test_vector_store_file_adapter_attach_converts_parameters() -> None:
    """VectorStoreFile Adapter 未传 attributes 时应保持旧 payload。"""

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
    adapter = VectorStoreFileAdapter(OGXClient(base_url="http://ogx.local", transport=transport))

    vector_store_file = adapter.attach_file_to_vector_store(
        vector_store_id="vs_123",
        file_id="file_123",
        metadata={"tenant_id": "tenant_1"},
    )

    assert vector_store_file.id == "vsf_123"
    assert vector_store_file.vector_store_id == "vs_123"
    assert vector_store_file.file_id == "file_123"
    assert vector_store_file.status == "indexed"
    assert transport.calls == [
        {
            "method": "POST",
            "url": "http://ogx.local/v1/vector_stores/vs_123/files",
            "json_body": {"file_id": "file_123", "metadata": {"tenant_id": "tenant_1"}},
            "files": None,
        }
    ]
    assert "attributes" not in transport.calls[0]["json_body"]


def test_vector_store_file_adapter_attach_includes_attributes_when_provided() -> None:
    """VectorStoreFile Adapter 应把 attributes 写入 OGX attach payload。"""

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
    adapter = VectorStoreFileAdapter(OGXClient(base_url="http://ogx.local", transport=transport))

    adapter.attach_file_to_vector_store(
        vector_store_id="vs_123",
        file_id="file_123",
        attributes={
            "ailitchi_document_id": "doc_123",
            "token_count": 12,
            "active": True,
        },
    )

    assert transport.calls == [
        {
            "method": "POST",
            "url": "http://ogx.local/v1/vector_stores/vs_123/files",
            "json_body": {
                "file_id": "file_123",
                "metadata": {},
                "attributes": {
                    "ailitchi_document_id": "doc_123",
                    "token_count": 12,
                    "active": True,
                },
            },
            "files": None,
        }
    ]


def test_vector_store_file_adapter_get_status_uses_vector_store_file_id() -> None:
    """VectorStoreFile Adapter 应按绑定 ID 查询 OGX 索引状态。"""

    transport = FakeTransport(
        FakeHTTPResponse(
            200,
            {
                "id": "vsf_123",
                "vector_store_id": "vs_123",
                "file_id": "file_123",
                "status": "processing",
            },
        )
    )
    adapter = VectorStoreFileAdapter(OGXClient(base_url="http://ogx.local", transport=transport))

    vector_store_file = adapter.get_vector_store_file_status(
        vector_store_id="vs_123",
        vector_store_file_id="vsf_123",
    )

    assert vector_store_file.id == "vsf_123"
    assert vector_store_file.vector_store_id == "vs_123"
    assert vector_store_file.file_id == "file_123"
    assert vector_store_file.status == "processing"
    assert transport.calls[0]["method"] == "GET"
    assert transport.calls[0]["url"] == "http://ogx.local/v1/vector_stores/vs_123/files/vsf_123"


def test_vector_store_file_adapter_lookup_by_file_id_parses_last_error() -> None:
    """Reconciliation lookup 应使用 OGX File ID 并保留 last_error。"""

    transport = FakeTransport(
        FakeHTTPResponse(
            200,
            {
                "id": "file_123",
                "vector_store_id": "vs_123",
                "status": "failed",
                "last_error": {
                    "code": "server_error",
                    "message": "No chunks were generated from the file",
                },
            },
        )
    )
    adapter = VectorStoreFileAdapter(OGXClient(base_url="http://ogx.local", transport=transport))

    vector_store_file = adapter.get_vector_store_file_by_file_id(
        vector_store_id="vs_123",
        file_id="file_123",
    )

    assert vector_store_file.id == "file_123"
    assert vector_store_file.file_id == "file_123"
    assert vector_store_file.last_error_code == "server_error"
    assert vector_store_file.last_error_message == "No chunks were generated from the file"
    assert transport.calls[0]["url"] == "http://ogx.local/v1/vector_stores/vs_123/files/file_123"


def test_upload_document_version_file_commits_file_checkpoint_before_attach() -> None:
    """OGX File 成功后必须先提交 File ID checkpoint，再发起不可回滚的 attach。"""

    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    knowledge_base, document, version = build_document_graph(tenant_id, current_user_id)
    repository = FakeKnowledgeRepository(
        knowledge_base=knowledge_base,
        document=document,
        version=version,
    )
    vector_store_file_adapter = CheckpointAssertingVectorStoreFileAdapter(repository, version)
    service = KnowledgeService(
        repository,
        permission_service=PermissionServiceStub(allowed=True),
        file_adapter=SuccessfulFileAdapter(),
        vector_store_file_adapter=vector_store_file_adapter,
    )

    synced_version = asyncio.run(
        service.upload_document_version_file(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            document_id=document.id,
            document_version_id=version.id,
            file_bytes=b"hello",
            filename="guide.txt",
        )
    )

    assert synced_version.ogx_file_id == "file_123"
    assert repository.commit_count == 1


def test_attach_transport_timeout_preserves_file_checkpoint_as_outcome_unknown() -> None:
    """attach transport timeout 不能清空 File ID，也不能误标记为远端 failed。"""

    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    knowledge_base, document, version = build_document_graph(tenant_id, current_user_id)
    repository = FakeKnowledgeRepository(
        knowledge_base=knowledge_base,
        document=document,
        version=version,
    )
    file_adapter = SuccessfulFileAdapter()
    vector_store_file_adapter = TimeoutVectorStoreFileAdapter()
    service = KnowledgeService(
        repository,
        permission_service=PermissionServiceStub(allowed=True),
        file_adapter=file_adapter,
        vector_store_file_adapter=vector_store_file_adapter,
    )

    synced_version = asyncio.run(
        service.upload_document_version_file(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            document_id=document.id,
            document_version_id=version.id,
            file_bytes=b"hello",
            filename="guide.txt",
        )
    )

    assert synced_version.ogx_file_id == "file_123"
    assert synced_version.ogx_vector_store_file_id is None
    assert synced_version.file_status == "uploaded"
    assert synced_version.index_status == "processing"
    assert synced_version.error_code == "OGX_OUTCOME_UNKNOWN"
    assert "timed out" in str(synced_version.error_message)
    assert repository.commit_count == 2
    assert len(file_adapter.calls) == 1
    assert len(vector_store_file_adapter.attach_calls) == 1


def test_repeated_upload_reconciles_existing_file_before_any_reattach() -> None:
    """本地只有 File checkpoint 时，先 adopt 已完成远端 binding，不能直接重发 attach。"""

    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    knowledge_base, document, version = build_document_graph(tenant_id, current_user_id)
    version.ogx_file_id = "file_123"
    version.file_status = "uploaded"
    version.index_status = "not_indexed"
    repository = FakeKnowledgeRepository(
        knowledge_base=knowledge_base,
        document=document,
        version=version,
    )
    file_adapter = SuccessfulFileAdapter()
    vector_store_file_adapter = CompletedLookupVectorStoreFileAdapter()
    service = KnowledgeService(
        repository,
        permission_service=PermissionServiceStub(allowed=True),
        file_adapter=file_adapter,
        vector_store_file_adapter=vector_store_file_adapter,
    )

    synced_version = asyncio.run(
        service.upload_document_version_file(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            document_id=document.id,
            document_version_id=version.id,
            file_bytes=b"ignored",
            filename="guide.txt",
        )
    )

    assert synced_version.ogx_file_id == "file_123"
    assert synced_version.ogx_vector_store_file_id == "file_123"
    assert synced_version.index_status == "completed"
    assert file_adapter.calls == []
    assert vector_store_file_adapter.lookup_calls == [
        {"vector_store_id": "vs_123", "file_id": "file_123"}
    ]
    assert vector_store_file_adapter.attach_calls == []


def test_repeated_upload_with_outcome_unknown_does_not_create_second_ogx_file_or_attach() -> None:
    """同一版本已有 OGX File 且 attach 结果未知时，只 reconciliation，不重复远端副作用。"""

    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    knowledge_base, document, version = build_document_graph(tenant_id, current_user_id)
    version.ogx_file_id = "file_123"
    version.file_status = "uploaded"
    version.index_status = "processing"
    version.error_code = "OGX_OUTCOME_UNKNOWN"
    version.error_message = "attach response timeout"
    repository = FakeKnowledgeRepository(
        knowledge_base=knowledge_base,
        document=document,
        version=version,
    )
    file_adapter = SuccessfulFileAdapter()
    vector_store_file_adapter = MissingVectorStoreFileAdapter()
    service = KnowledgeService(
        repository,
        permission_service=PermissionServiceStub(allowed=True),
        file_adapter=file_adapter,
        vector_store_file_adapter=vector_store_file_adapter,
    )

    synced_version = asyncio.run(
        service.upload_document_version_file(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            document_id=document.id,
            document_version_id=version.id,
            file_bytes=b"hello again",
            filename="guide.txt",
        )
    )

    assert synced_version.ogx_file_id == "file_123"
    assert synced_version.ogx_vector_store_file_id is None
    assert synced_version.index_status == "processing"
    assert synced_version.error_code == "OGX_OUTCOME_UNKNOWN"
    assert file_adapter.calls == []
    assert vector_store_file_adapter.attach_calls == []
    assert vector_store_file_adapter.lookup_calls == [
        {"vector_store_id": "vs_123", "file_id": "file_123"}
    ]


def test_attach_status_failed_preserves_remote_ids_and_last_error() -> None:
    """OGX HTTP 200 + status=failed 应保存远端身份和结构化 last_error。"""

    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    knowledge_base, document, version = build_document_graph(tenant_id, current_user_id)
    repository = FakeKnowledgeRepository(
        knowledge_base=knowledge_base,
        document=document,
        version=version,
    )
    service = KnowledgeService(
        repository,
        permission_service=PermissionServiceStub(allowed=True),
        file_adapter=SuccessfulFileAdapter(),
        vector_store_file_adapter=FailedStatusVectorStoreFileAdapter(),
    )

    synced_version = asyncio.run(
        service.upload_document_version_file(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            document_id=document.id,
            document_version_id=version.id,
            file_bytes=b"scan",
            filename="scan.pdf",
        )
    )

    assert synced_version.ogx_file_id == "file_123"
    assert synced_version.ogx_vector_store_file_id == "file_123"
    assert synced_version.index_status == "failed"
    assert synced_version.error_code == "server_error"
    assert synced_version.error_message == "No chunks were generated from the file"


def test_upload_document_version_file_syncs_ogx_file_and_vector_store_file() -> None:
    """文件上传成功后应保存 OGX File 与 VectorStoreFile 映射并进入 completed 状态。"""

    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    knowledge_base, document, version = build_document_graph(tenant_id, current_user_id)
    repository = FakeKnowledgeRepository(
        knowledge_base=knowledge_base,
        document=document,
        version=version,
    )
    file_adapter = SuccessfulFileAdapter()
    vector_store_file_adapter = SuccessfulVectorStoreFileAdapter()
    service = KnowledgeService(
        repository,
        permission_service=PermissionServiceStub(allowed=True),
        file_adapter=file_adapter,
        vector_store_file_adapter=vector_store_file_adapter,
    )

    synced_version = asyncio.run(
        service.upload_document_version_file(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            document_id=document.id,
            document_version_id=version.id,
            file_bytes=b"hello",
            filename="guide.txt",
            mime_type="text/plain",
            file_size=5,
        )
    )

    assert synced_version.ogx_file_id == "file_123"
    assert synced_version.ogx_vector_store_file_id == "vsf_123"
    assert synced_version.file_status == "uploaded"
    assert synced_version.index_status == "completed"
    assert synced_version.error_code is None
    assert synced_version.error_message is None
    assert repository.flush_count == 2
    assert repository.commit_count == 1
    assert file_adapter.calls[0]["purpose"] == "user_data"
    assert file_adapter.calls[0]["metadata"]["ailitchi_document_version_id"] == str(version.id)
    assert vector_store_file_adapter.calls == [
        {
            "vector_store_id": "vs_123",
            "file_id": "file_123",
            "metadata": {
                "tenant_id": str(tenant_id),
                "ailitchi_document_id": str(document.id),
                "ailitchi_document_version_id": str(version.id),
            },
            "attributes": {
                "ailitchi_tenant_id": str(tenant_id),
                "ailitchi_kb_id": str(knowledge_base.id),
                "ailitchi_document_id": str(document.id),
                "ailitchi_version_id": str(version.id),
            },
            "chunking_strategy": None,
        }
    ]


def test_upload_document_version_file_marks_failure_without_ogx_mapping_when_upload_fails() -> None:
    """OGX 上传失败时应保留本地版本并写入失败原因，但不写入外部映射 ID。"""

    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    knowledge_base, document, version = build_document_graph(tenant_id, current_user_id)
    repository = FakeKnowledgeRepository(
        knowledge_base=knowledge_base,
        document=document,
        version=version,
    )
    file_adapter = FailingFileAdapter()
    vector_store_file_adapter = SuccessfulVectorStoreFileAdapter()
    service = KnowledgeService(
        repository,
        permission_service=PermissionServiceStub(allowed=True),
        file_adapter=file_adapter,
        vector_store_file_adapter=vector_store_file_adapter,
    )

    with pytest.raises(OGXUnavailableError):
        asyncio.run(
            service.upload_document_version_file(
                tenant_id=tenant_id,
                current_user_id=current_user_id,
                document_id=document.id,
                document_version_id=version.id,
                file_bytes=b"hello",
                filename="guide.txt",
            )
        )

    assert version.ogx_file_id is None
    assert version.ogx_vector_store_file_id is None
    assert version.file_status == "failed"
    assert version.index_status == "failed"
    assert version.error_code == "OGXUnavailableError"
    assert "unavailable" in str(version.error_message)
    assert repository.flush_count == 1
    assert file_adapter.calls == 1
    assert vector_store_file_adapter.calls == []


def test_upload_document_version_file_denies_without_calling_ogx_when_permission_fails() -> None:
    """权限失败应在进入 OGX 前终止，避免越权上传外部文件。"""

    tenant_id = uuid.uuid4()
    current_user_id = uuid.uuid4()
    knowledge_base, document, version = build_document_graph(tenant_id, current_user_id)
    repository = FakeKnowledgeRepository(
        knowledge_base=knowledge_base,
        document=document,
        version=version,
    )
    file_adapter = SuccessfulFileAdapter()
    vector_store_file_adapter = SuccessfulVectorStoreFileAdapter()
    permission_service = PermissionServiceStub(allowed=False)
    service = KnowledgeService(
        repository,
        permission_service=permission_service,
        file_adapter=file_adapter,
        vector_store_file_adapter=vector_store_file_adapter,
    )

    with pytest.raises(PermissionError):
        asyncio.run(
            service.upload_document_version_file(
                tenant_id=tenant_id,
                current_user_id=current_user_id,
                document_id=document.id,
                document_version_id=version.id,
                file_bytes=b"hello",
                filename="guide.txt",
            )
        )

    assert permission_service.checked_codes == ["document_version:upload"]
    assert file_adapter.calls == []
    assert vector_store_file_adapter.calls == []
    assert version.file_status == "pending_upload"
    assert version.index_status == "not_indexed"
    assert repository.flush_count == 0


def build_document_graph(
    tenant_id: uuid.UUID,
    current_user_id: uuid.UUID,
) -> tuple[KnowledgeBase, Document, DocumentVersion]:
    """构造同租户 KnowledgeBase、Document 和 DocumentVersion 测试对象。"""

    # Ailitchi 知识库主键，用于关联 Document。
    knowledge_base_id = uuid.uuid4()
    # Ailitchi 文档主键，用于关联 DocumentVersion。
    document_id = uuid.uuid4()
    # Ailitchi 文档版本主键，用于保存 OGX 外部映射。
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
        file_status="pending_upload",
        index_status="not_indexed",
        is_active=False,
        created_by=current_user_id,
        created_at=now,
        updated_at=now,
    )
    return knowledge_base, document, version
