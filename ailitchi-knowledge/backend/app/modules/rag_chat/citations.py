"""
模块名称：RAG Chat CitationBuilder 模块

职责：从 GroundedContext 生成 API 可返回的 citation metadata。

主要能力：
- Citation metadata 只来自 backend retrieval data。
- excerpt 只来自真实 evidence chunk。
- 不暴露 OGX file id 或 vector_store_id。

不负责内容：
- 不解析模型输出。
- 不生成 Chat Request/Response API schema。
- 不读取数据库、OGX 或权限服务。
"""

from __future__ import annotations

from dataclasses import dataclass

from app.modules.rag_chat.context_builder import GroundedContext


@dataclass(frozen=True)
class Citation:
    """RAG Chat citation metadata。

    id 对应正文引用格式【id】；document_id/version_id/document_name/page_number/excerpt
    均来自已授权 backend retrieval result 转换后的 evidence。
    """

    id: int
    document_id: str
    version_id: str
    document_name: str
    page_number: int | None
    excerpt: str


class CitationBuilder:
    """GroundedContext 到 Citation 列表的构造器。"""

    def build(self, context: GroundedContext) -> list[Citation]:
        """生成 citation metadata。

        状态流转：GroundedContext.evidence -> Citation；不读取模型输出，不补充元数据。
        """

        return [
            Citation(
                id=evidence.citation_id,
                document_id=evidence.document_id,
                version_id=evidence.version_id,
                document_name=evidence.document_name,
                page_number=evidence.page_number,
                excerpt=evidence.content,
            )
            for evidence in context.evidence
        ]
