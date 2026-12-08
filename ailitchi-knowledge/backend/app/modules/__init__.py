"""
模块名称：业务模块包

职责：承载 Ailitchi Knowledge 后端的领域模块。

主要能力：
- 按 auth、tenant、organization、permission、knowledge 等边界组织业务代码。

依赖：各子模块自行声明依赖。

不负责内容：
- 不负责启动 FastAPI。
- 不负责 OGX 调用、RAG、文件上传或数据库迁移。
"""
