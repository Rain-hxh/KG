"""
模块名称：RAG Chat ContextBuilder 模块

职责：将调用方传入的已授权 RetrievalSearchResult 转换为 grounded evidence context。

主要能力：
- 保持 retrieval score/order。
- 按 chunk id 和完全相同 content 去重。
- 丢弃空 content。
- 应用 top_k 和 context token budget。
- 分配稳定的 1..N citation id。

依赖：Settings、RetrievalSearchResult。

不负责内容：
- 不主动调用 RetrievalService、OGX、数据库或其他文档搜索。
- 不执行 ACL、Tenant、User 或 KnowledgeBase 业务逻辑。
- 不构造 Prompt，不调用推理。
"""

from __future__ import annotations

from dataclasses import dataclass

from app.core.config import settings
from app.modules.ogx_adapter.types import RetrievalSearchResult


def estimate_tokens(text: str) -> int:
    """估算文本 token 数。

    当前项目没有可复用 tokenizer；这里使用可替换、确定性且偏保守的字符估算。
    第一版按 1 character 约等于 1 token 计算，避免低估中文 context 大小。
    关键变量 ``text`` 来源于已授权 retrieval chunk content，不来自模型输出。
    """

    normalized = text.strip()
    if not normalized:
        return 0
    return len(normalized)


@dataclass(frozen=True)
class Evidence:
    """标准化 evidence chunk。

    citation_id 是 ContextBuilder 按最终 evidence 顺序分配的 1..N ID。
    document_id/version_id/document_name/page_number 均来自 backend retrieval data。
    """

    citation_id: int
    chunk_id: str
    document_id: str
    version_id: str
    document_name: str
    page_number: int | None
    content: str
    score: float
    estimated_tokens: int


@dataclass(frozen=True)
class GroundedContext:
    """已授权 RAG evidence 上下文。

    evidence 保存最终可注入 Prompt 的证据列表；total_estimated_tokens 记录预算占用。
    """

    evidence: tuple[Evidence, ...]
    total_estimated_tokens: int

    def as_evidence_text(self) -> str:
        """按 PromptBuilder 约定格式渲染 evidence 文本块。"""

        lines = ["===== 已授权知识库证据开始 =====", ""]
        for evidence in self.evidence:
            lines.extend(
                [
                    f"【证据 {evidence.citation_id}】",
                    f"文档：{evidence.document_name}",
                    self._render_page(evidence.page_number),
                    "内容：",
                    evidence.content,
                    "",
                ]
            )
        lines.append("===== 已授权知识库证据结束 =====")
        return "\n".join(lines)

    def _render_page(self, page_number: int | None) -> str:
        """渲染 nullable page number，避免让模型自行补全页码。"""

        if page_number is None:
            return "页码：未知"
        return f"页码：{page_number}"


class ContextBuilder:
    """已授权 retrieval results 到 grounded context 的构造器。

    输入只能是调用方传入的 RetrievalSearchResult 列表；输出 GroundedContext。
    本类不扩展检索范围，不补充任何未传入 chunk。
    """

    def __init__(self, *, max_context_tokens: int | None = None) -> None:
        self.max_context_tokens = (
            max_context_tokens
            if max_context_tokens is not None
            else settings.rag_max_context_tokens
        )

    def build(
        self,
        retrieval_results: list[RetrievalSearchResult],
        *,
        top_k: int,
    ) -> GroundedContext:
        """构造 GroundedContext。

        状态流转：已授权 retrieval results -> 清洗/去重 -> top_k -> token budget
        -> 稳定 citation id。顺序完全按调用方传入结果保留。
        """

        selected: list[Evidence] = []
        seen_chunk_ids: set[str] = set()
        seen_contents: set[str] = set()
        total_tokens = 0

        for result in retrieval_results:
            content = self._extract_content(result)
            if not content:
                continue

            chunk_id = self._attribute_to_string(result, "ailitchi_chunk_id")
            if chunk_id and chunk_id in seen_chunk_ids:
                continue
            if content in seen_contents:
                continue

            estimated_tokens = estimate_tokens(content)
            if total_tokens + estimated_tokens > self.max_context_tokens:
                continue

            evidence = Evidence(
                citation_id=len(selected) + 1,
                chunk_id=chunk_id or self._fallback_chunk_id(result, content),
                document_id=self._attribute_to_string(result, "ailitchi_document_id"),
                version_id=self._attribute_to_string(result, "ailitchi_version_id"),
                document_name=self._document_name(result),
                page_number=self._page_number(result),
                content=content,
                score=result.score,
                estimated_tokens=estimated_tokens,
            )
            selected.append(evidence)
            total_tokens += estimated_tokens
            if chunk_id:
                seen_chunk_ids.add(chunk_id)
            seen_contents.add(content)
            if len(selected) >= top_k:
                break

        return GroundedContext(evidence=tuple(selected), total_estimated_tokens=total_tokens)

    def _extract_content(self, result: RetrievalSearchResult) -> str:
        """提取真实 chunk 文本并丢弃空 content。"""

        texts = [
            content.text.strip()
            for content in result.content
            if content.type == "text" and content.text.strip()
        ]
        return "\n".join(texts).strip()

    def _attribute_to_string(self, result: RetrievalSearchResult, key: str) -> str:
        """从 retrieval attributes 中读取字符串 metadata。"""

        value = result.attributes.get(key)
        if value is None:
            return ""
        return str(value)

    def _document_name(self, result: RetrievalSearchResult) -> str:
        """读取 backend document_name；缺失时使用 retrieval filename 作为后端元数据回退。"""

        document_name = self._attribute_to_string(result, "ailitchi_document_name")
        if document_name:
            return document_name
        return result.filename

    def _page_number(self, result: RetrievalSearchResult) -> int | None:
        """读取 nullable page_number，来源于 backend retrieval attributes。"""

        value = result.attributes.get("ailitchi_page_number")
        if value is None:
            return None
        if isinstance(value, bool):
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    def _fallback_chunk_id(self, result: RetrievalSearchResult, content: str) -> str:
        """构造内部稳定 chunk id 回退值。

        ``result.file_id`` 是 OGX 外部系统 ID；这里只参与内部去重身份，不进入 Citation。
        """

        return f"{result.file_id}:{content}"
