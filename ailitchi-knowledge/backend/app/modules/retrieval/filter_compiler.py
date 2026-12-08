"""
模块名称：Retrieval 权限 Filter 编译模块

职责：将 AuthorizedScope 编译为安全的 OGX Search 执行计划。

主要能力：
- 表达 EMPTY、SINGLE、FANOUT 和 ALL_DOCUMENTS 四种检索计划。
- 将 Document 级授权转换为已验证可用的 ailitchi_document_id eq filter。
- 对多 Document 授权采用 FANOUT_EQ，不依赖未经服务器验证的 OR/IN filter。

依赖：AuthorizedScope。

不负责内容：
- 不负责数据库权限解析。
- 不负责调用 OGX Search。
- 不负责候选结果的防御性校验、RAG、LLM 或前端。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Literal

from app.modules.permission.service import AuthorizedScope

AILITCHI_TENANT_ID_ATTRIBUTE = "ailitchi_tenant_id"
AILITCHI_KB_ID_ATTRIBUTE = "ailitchi_kb_id"
AILITCHI_DOCUMENT_ID_ATTRIBUTE = "ailitchi_document_id"
AILITCHI_VERSION_ID_ATTRIBUTE = "ailitchi_version_id"

CompiledFilterPlanKind = Literal["EMPTY", "SINGLE", "FANOUT", "ALL_DOCUMENTS"]


@dataclass(frozen=True)
class CompiledSearch:
    """单次 OGX Search 执行单元。

    filters 是传给 RetrievalAdapter.search 的 OGX filter；None 仅用于 KB 级全量授权。
    """

    filters: dict[str, str] | None


@dataclass(frozen=True)
class CompiledFilterPlan:
    """权限感知 Retrieval 的 OGX 搜索计划。

    kind 表示计划类型；searches 是 RetrievalService 后续要执行的 OGX Search 列表。
    """

    kind: CompiledFilterPlanKind
    searches: tuple[CompiledSearch, ...]

    @property
    def is_empty(self) -> bool:
        """判断该计划是否不应调用 OGX。"""

        return self.kind == "EMPTY" or not self.searches


class FilterCompiler:
    """AuthorizedScope 到 OGX filter plan 的编译边界。

    本类只做确定性转换，不接触数据库、不读取用户输入中的权限参数。
    """

    def compile(self, scope: AuthorizedScope) -> CompiledFilterPlan:
        """将 AuthorizedScope 编译为 RetrievalService 可执行计划。

        状态流转：empty scope -> EMPTY；KB all_documents -> ALL_DOCUMENTS；
        单个 Document -> SINGLE eq filter；多个 Document -> FANOUT eq filters。
        """

        if scope.is_empty:
            return CompiledFilterPlan(kind="EMPTY", searches=())
        if scope.all_documents:
            return CompiledFilterPlan(
                kind="ALL_DOCUMENTS",
                searches=(CompiledSearch(filters=None),),
            )

        document_ids = tuple(sorted(scope.document_ids, key=str))
        searches = tuple(
            CompiledSearch(filters=self._document_filter(document_id))
            for document_id in document_ids
        )
        if len(searches) == 1:
            return CompiledFilterPlan(kind="SINGLE", searches=searches)
        return CompiledFilterPlan(kind="FANOUT", searches=searches)

    def _document_filter(self, document_id: uuid.UUID) -> dict[str, str]:
        """构造已在服务器验证过的 Document eq filter。

        document_id 来自 Ailitchi PostgreSQL AuthorizedScope，不来自客户端或 OGX。
        """

        return {
            "type": "eq",
            "key": AILITCHI_DOCUMENT_ID_ATTRIBUTE,
            "value": str(document_id),
        }
