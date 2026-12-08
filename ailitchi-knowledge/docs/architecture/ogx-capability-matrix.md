# OGX Capability Matrix

本文档基于当前代码结构整理 Ailitchi Knowledge 与 OGX 的能力边界。结论只描述已有实现，不代表后续开发任务。

## 边界原则

- Ailitchi Knowledge 负责企业平台能力：Tenant、User、RBAC/ACL、KnowledgeBase、Document、DocumentVersion、权限过滤、RAG Chat 编排和 Citation 响应。
- OGX 负责底层 AI 执行能力：Files、File Processing、Chunk、Embedding、VectorStore、Search、Rerank/Ranking、Inference 等。
- 当前接入必须通过 `backend/app/modules/ogx_adapter/` 防腐层进入 OGX，不修改 OGX Core，不在业务层散落 OGX HTTP 协议细节。

## Capability Matrix

| Capability | OGX 负责模块 | Ailitchi 调用位置 | 当前状态 | V1 优先级 | 备注 |
| --- | --- | --- | --- | --- | --- |
| File Upload | OGX Files API：`POST /v1/files`，`src/ogx_api/files/`；Ailitchi 侧由 `FileAdapter` 封装 | `backend/app/modules/ogx_adapter/file_adapter.py`；`KnowledgeService.upload_document_version_file()`；`POST /api/v1/documents/{document_id}/versions/{version_id}/upload` | 已接入 | 必须 | Ailitchi 上传原始文件字节到 OGX，保存 `ogx_file_id`，并将 tenant/document/version metadata 写入 OGX File。 |
| Docling OCR / File Processing | OGX FileProcessors API：`src/ogx_api/file_processors/`；Docling provider：`src/ogx/providers/inline/file_processor/docling/`，支持 OCR、VLM 和结构化 chunk | Ailitchi 不直接调用 FileProcessors API；通过 `VectorStoreFileAdapter.attach_file_to_vector_store()` 触发 OGX VectorStore file processing | 预留 | 必须 | Ailitchi 只观察 `File` / `VectorStoreFile` 状态，不解析文件、不执行 OCR。是否使用 Docling 取决于 OGX 运行配置。 |
| Chunk | OGX `Chunk` / `VectorStoreChunkingStrategy`：`src/ogx_api/vector_io/models.py`；Docling/MarkItDown/PyPDF processors 产出 chunks | Ailitchi `backend/app/modules/chunk/__init__.py` 仅占位；`DocumentVersion.chunking_strategy` 已作为本地字段存在，但当前 attach 调用未传入 chunking_strategy | 预留 | 必须 | 当前 Ailitchi 不切 chunk，也没有本地 chunk 表；检索结果中的 chunk text 由 OGX Search 返回后进入 ContextBuilder。 |
| Embedding | OGX Inference Embeddings：`POST /v1/embeddings`；`VectorStoreWithIndex.query_chunks()` 使用 vector store 的 embedding model 生成查询向量 | Ailitchi 无独立 EmbeddingAdapter；文件入库后由 OGX VectorStore pipeline 执行；检索由 `RetrievalAdapter.search()` 间接依赖 OGX embedding | 预留 | 必须 | Ailitchi 不直接调用 `/v1/embeddings`，不保存 embedding 向量。 |
| Vector Search | OGX VectorStore Search：`POST /v1/vector_stores/{id}/search`；`src/ogx_api/vector_io/models.py`；`src/ogx/core/routers/vector_io.py` | `backend/app/modules/ogx_adapter/retrieval_adapter.py`；`RetrievalService.search()`；`POST /api/v1/retrieval/search` | 已接入 | 必须 | Ailitchi 传入服务端生成的 filters、`rewrite_query=False`、`search_mode="vector"`，并对 OGX candidates 做数据库二次校验。 |
| Reranker | OGX Inference Rerank：`POST /v1alpha/inference/rerank`；VectorStore `SearchRankingOptions`；`VectorStoreWithIndex.apply_neural_rerank()` | `RetrievalAdapter.search()` 支持 `ranking_options` 参数；当前 `RetrievalService._execute_filter_plan()` 未传入 ranking_options；无 Ailitchi RerankerAdapter | 未接入 | 可选 | OGX 具备 ranking/rerank 能力，Ailitchi 当前只按 OGX score 做本地降序排序。 |
| Hybrid Search | OGX VectorIO 支持 `search_mode` / `mode="hybrid"`，并可结合 vector + keyword score aggregation | `RetrievalAdapter.search()` 支持 `search_mode` 参数；当前 `RetrievalService._execute_filter_plan()` 固定 `search_mode="vector"` | 未接入 | 可选 | V1 当前只走向量检索；hybrid 未暴露给 Ailitchi API，也未由配置驱动。 |
| Query Rewrite | OGX VectorStore Search request 支持 `rewrite_query` | `RetrievalAdapter.search()` 支持 `rewrite_query` 参数；当前 `RetrievalService._execute_filter_plan()` 固定 `rewrite_query=False` | 未接入 | 暂缓 | 已有 adapter 参数位，但业务层明确关闭 query rewrite，避免未审计改写影响权限感知检索。 |
| LLM Inference | OGX Chat Completions：`POST /v1/chat/completions`；`src/ogx_api/inference/`；`src/ogx/core/routers/inference.py` | `backend/app/modules/ogx_adapter/inference_adapter.py`；`RAGChatService.answer()`；`POST /api/v1/chat/completions` | 已接入 | 必须 | Ailitchi 构造 grounded messages 后经 OGX 推理；无上下文时返回 `no_context`，不调用 LLM。 |
| Citation | OGX Responses API 有 file citation annotations；VectorStore Search 返回 content/attributes | Ailitchi 自建 `backend/app/modules/rag_chat/context_builder.py`、`citations.py`、`prompt.py`；`RAGChatService.answer()` 返回 citations | 已接入 | 必须 | Citation 当前由 Ailitchi 基于已授权 retrieval evidence 生成，不解析模型输出，不直接采用 OGX Responses annotations。 |

## 当前已接入链路

1. KnowledgeBase 创建时，如注入 `VectorStoreAdapter`，Ailitchi 先创建 OGX VectorStore 并保存 `ogx_vector_store_id`。
2. DocumentVersion 上传时，Ailitchi 通过 `FileAdapter.upload()` 创建 OGX File，再通过 `VectorStoreFileAdapter.attach_file_to_vector_store()` 绑定到 OGX VectorStore，并写入 Ailitchi tenant/kb/document/version attributes。
3. 同步状态查询通过 OGX File 和 VectorStoreFile 状态回填 Ailitchi 的 `file_status` / `index_status`。
4. Retrieval 先解析当前用户 ACL scope，再编译成 OGX pre-filter，调用 OGX VectorStore Search，最后用 PostgreSQL 状态与 ACL 做 defensive validation。
5. RAG Chat 复用 RetrievalService，只把已授权 evidence 交给 ContextBuilder / CitationBuilder / PromptBuilder，再通过 OGX Chat Completions 推理。

## 发现的缺口

- `DocumentVersion.chunking_strategy` 已预留，但当前 `VectorStoreFileAdapter.attach_file_to_vector_store()` 调用没有把该策略传给 OGX。
- Ailitchi 没有直接 Docling/FileProcessors 配置或状态可见性；实际 OCR processor 取决于 OGX 运行配置。
- Embedding、Reranker、Hybrid Search、Query Rewrite 都主要停留在 OGX 能力或 Ailitchi adapter 参数位，尚未作为 Ailitchi 业务配置接入。
- Citation 由 Ailitchi evidence 构造，未使用 OGX Responses file citation annotation；这保持了 ACL 后置校验后的可信边界，但也意味着没有模型输出引用校验器。
- Soft delete KnowledgeBase/Document 当前只处理 Ailitchi 本地状态；OGX VectorStore / VectorStoreFile 删除是预留或未执行的清理边界。
