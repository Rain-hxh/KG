"""
模块名称：Retrieval 模块包

职责：提供 Ailitchi Knowledge 检索能力的模块边界。

主要能力：
- 暴露最小 Retrieval Search API。
- 连接当前用户租户上下文、KnowledgeBase 与 OGX VectorStore Search。

不负责内容：
- 不实现 ACL、FilterCompiler、RAG Chat、LLM、Reranker、数据库迁移或前端。
"""
