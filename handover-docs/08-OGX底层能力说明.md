# OGX 底层能力说明

## OGX 是什么

【当前已实现】

在本项目中，`ogx-baseline` 是底层知识处理和 RAG 基础设施。Ailitchi 不自己实现 PDF 解析、OCR、Chunk、Embedding、Vector Store 写入和底层检索，而是通过 OGX API/Adapter 把这些能力委托给 OGX。

代码位置：

- OGX 源码：`ogx-baseline/src/ogx/`
- OGX API schema/routes：`ogx-baseline/src/ogx_api/`
- Starter 配置：`ogx-baseline/src/ogx/distributions/starter/config.yaml`

## OGX 负责什么

【当前已实现】

OGX 代码侧覆盖：

- 文件存储和文件 metadata。
- Docling / Docling Serve / Auto / PyPDF / MarkItDown / Unstructured 等文件处理 provider。
- PDF、Office、HTML、图片等格式解析入口。
- OCR 和扫描 PDF 自动识别配置。
- Chunk 生成。
- Embedding 调用。
- Vector Store 写入、搜索和文件状态管理。
- Reranker provider。
- OpenAI-compatible Chat Completions。
- 向量后端 provider，例如 FAISS、sqlite-vec、pgvector、qdrant 等配置入口。

重要代码：

- Docling：`ogx-baseline/src/ogx/providers/inline/file_processor/docling/docling.py`
- Docling Serve：`ogx-baseline/src/ogx/providers/remote/file_processor/docling_serve/`
- Vector Store 核心：`ogx-baseline/src/ogx/providers/utils/memory/openai_vector_store_mixin.py`
- Vector API：`ogx-baseline/src/ogx_api/vector_io/fastapi_routes.py`
- FAISS：`ogx-baseline/src/ogx/providers/inline/vector_io/faiss/faiss.py`
- Sentence Transformers：`ogx-baseline/src/ogx/providers/inline/inference/sentence_transformers/`
- Ollama：`ogx-baseline/src/ogx/providers/remote/inference/ollama/`

## Ailitchi 负责什么

【当前已实现】

Ailitchi 负责企业业务包装：

- 用户登录、JWT、当前用户解析。
- 租户、用户、角色、部门、权限。
- KB/Document/DocumentVersion 生命周期。
- ACL 授权和 Retrieval 范围计算。
- 前端页面和管理员操作。
- RAG 问答、Prompt、上下文、引用元数据。
- 调用 OGX 前后做业务状态持久化和权限校验。

代码位置：

- Backend：`ailitchi-knowledge/backend/app/`
- Frontend：`ailitchi-knowledge/frontend/src/`
- OGX Adapter：`ailitchi-knowledge/backend/app/modules/ogx_adapter/`

## OGX Adapter 在哪里

【当前已实现】

| Adapter | 文件 | 作用 |
| --- | --- | --- |
| OGXClient | `backend/app/modules/ogx_adapter/client.py` | 封装 HTTP、multipart、SSE、错误映射 |
| FileAdapter | `backend/app/modules/ogx_adapter/file_adapter.py` | 上传文件、查询文件状态 |
| VectorStoreAdapter | `backend/app/modules/ogx_adapter/vector_store_adapter.py` | 创建/查询/删除 vector store |
| VectorStoreFileAdapter | `backend/app/modules/ogx_adapter/vector_store_file_adapter.py` | attach 文件、查询/删除 vector store file |
| RetrievalAdapter | `backend/app/modules/ogx_adapter/retrieval_adapter.py` | 调用 vector store search |
| OGXInferenceAdapter | `backend/app/modules/ogx_adapter/inference_adapter.py` | 调用 chat completions |

## 文件上传如何调用 OGX

【当前已实现】

流程：

1. Ailitchi 创建 KB 时调用 OGX 创建 Vector Store。
2. 上传文档版本时调用 OGX `/v1/files` 上传原始文件。
3. Ailitchi 持久化 `ogx_file_id` 作为 durable checkpoint。
4. Ailitchi 调用 OGX `/v1/vector_stores/{vector_store_id}/files` attach 文件。
5. attach 请求带 Ailitchi attributes。
6. OGX 在底层执行 parse/OCR/chunk/embedding/index。
7. Ailitchi 保存返回状态。

关键代码：

- `backend/app/modules/knowledge/service.py`
- `backend/app/modules/ogx_adapter/file_adapter.py`
- `backend/app/modules/ogx_adapter/vector_store_file_adapter.py`
- `ogx-baseline/src/ogx/providers/utils/memory/openai_vector_store_mixin.py`

## 检索如何调用 OGX

【当前已实现】

流程：

1. Ailitchi 根据 current_user 计算 `AuthorizedScope`。
2. `FilterCompiler` 将授权范围编译为 OGX filter。
3. `RetrievalAdapter` 调 OGX search。
4. OGX 返回 candidates 和 attributes。
5. `DefensiveValidator` 校验 tenant/kb/doc/version/ACL。
6. RAG Chat 只使用校验后的结果构建上下文。

关键代码：

- `backend/app/modules/retrieval/service.py`
- `backend/app/modules/retrieval/filter_compiler.py`
- `backend/app/modules/ogx_adapter/retrieval_adapter.py`
- `backend/app/modules/retrieval/validator.py`

## 配置在哪里

【当前已实现】

Ailitchi：

- `backend/app/core/config.py`
- `backend/.env.example`
- `frontend/.env.example`

OGX：

- `ogx-baseline/pyproject.toml`
- `ogx-baseline/src/ogx/distributions/starter/config.yaml`
- `ogx-baseline/src/ogx/distributions/starter/run-with-postgres-store.yaml`

⚠️ 上述配置中的默认值或示例值不代表生产服务器真实配置。

## 需求/问题定位表

| 需求/问题 | 优先查看 |
| --- | --- |
| 登录问题 | `ailitchi-knowledge/backend/app/modules/auth` |
| JWT / 密码 | `ailitchi-knowledge/backend/app/core/security.py` |
| 用户权限 | `ailitchi-knowledge/backend/app/modules/permission`、`acl` |
| 页面问题 | `ailitchi-knowledge/frontend/src/pages`、`frontend/src/api` |
| 上传业务流程 | `ailitchi-knowledge/backend/app/modules/knowledge` |
| OGX 调用失败 | `ailitchi-knowledge/backend/app/modules/ogx_adapter` |
| PDF 解析问题 | `ogx-baseline/src/ogx/providers/inline/file_processor/docling` |
| OCR 问题 | `ogx-baseline/src/ogx/providers/inline/file_processor/docling` |
| Chunk 问题 | `ogx-baseline/src/ogx/providers/inline/file_processor/docling`、`openai_vector_store_mixin.py` |
| Embedding 问题 | `ogx-baseline/src/ogx/providers/inline/inference/sentence_transformers` 或生产实际 embedding provider |
| Vector 检索问题 | `ogx-baseline/src/ogx/providers/utils/memory/openai_vector_store_mixin.py`、实际 vector provider |
| Reranker 问题 | `ogx-baseline/src/ogx/providers/inline/inference/sentence_transformers`、Ailitchi `retrieval/service.py` |
| LLM 生成问题 | Ailitchi `rag_chat` / `ogx_adapter/inference_adapter.py` / 生产模型服务 |

## OGX 能力边界提醒

【当前部分实现】

- OGX 有 file batch API，但 Ailitchi 当前文档上传链路使用单文件 attach。
- OGX starter 配置有多个 vector provider，但生产实际启用哪个 provider 需要服务器确认。
- OGX starter 配置有多个 inference provider，但生产实际 LLM/Embedding/Reranker 需要服务器确认。
- FAISS provider 代码侧可见 vector search；keyword/hybrid search 在 FAISS provider 中为未支持分支。
- Docling 代码侧有 converter lock，可能影响并发解析。

