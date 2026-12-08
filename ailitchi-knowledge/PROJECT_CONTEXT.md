# Ailitchi Knowledge 项目背景


## 项目定位

Ailitchi Knowledge 是企业级AI知识库平台。

采用：

企业平台 + OGX Adapter 架构。


OGX v1.2.2作为底层RAG/Agent引擎。


## 架构原则

Ailitchi负责：

- 用户
- 部门
- 权限
- 知识库
- Expert Agent
- 审计


OGX负责：

- 文件解析
- Chunk
- Embedding
- Vector Search
- RAG
- Agent执行


禁止修改OGX核心。


## 核心业务

创建AI专家：

例如：

运维专家。


管理员上传：

运维手册。


系统解析：

文件
↓
Chunk
↓
Embedding


用户进入专家问答。


权限要求：

用户属于部门。

例如：

研发部
运维部
财务部
人事部


不同部门只能看到授权内容。


## 当前采用架构

方案C：

企业平台主导 + OGX Adapter


## 开发要求

企业级规范：

- 模块化
- 可扩展
- 权限隔离
- 审计
- Docker部署