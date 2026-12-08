"""
模块名称：RAG Chat Builder 模块包

职责：提供 Phase 2 grounded context、citation 和 prompt 构造边界。

主要能力：
- 将已授权 retrieval results 转换为 evidence context。
- 从 evidence context 生成 citation metadata。
- 将 system/history/evidence/question 组装为推理 messages。

不负责内容：
- 不负责 RetrievalService、ACL、OGX inference、API 路由、SSE 或前端。
"""
