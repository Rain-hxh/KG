# 交接文档导航

本文档集基于 `\KG` 本地仓库做静态代码分析生成，覆盖：

- `\KG\ogx-baseline`
- `\KG\ailitchi-knowledge`


## 阅读方式

建议第一次接手按以下顺序阅读：

1. `01-项目总体技术交接手册.md`
2. `06-系统架构与调用链.md`
3. `02-部署与启动手册-代码侧与待补充项.md`
4. `03-用户操作与管理员使用手册.md`
5. `04-日常运维与故障排查手册-代码侧.md`
6. `05-二次开发指南.md`

数据库、权限、OGX 底层能力和服务器采集清单可按需穿插阅读。

## 文档列表

| 文件 | 用途 |
| --- | --- |
| `00-README-交接文档导航.md` | 说明整套交接文档的阅读顺序和边界 |
| `01-项目总体技术交接手册.md` | 总体业务、双项目关系、核心调用链和当前实现状态 |
| `02-部署与启动手册-代码侧与待补充项.md` | 仅整理代码侧部署线索，并列出生产服务器待采集项 |
| `03-用户操作与管理员使用手册.md` | 根据前端页面和后端接口整理用户/管理员操作 |
| `04-日常运维与故障排查手册-代码侧.md` | 按故障现象定位到代码模块和日志点 |
| `05-二次开发指南.md` | 指导后续新增 API、数据库字段、权限、OGX 能力和模型配置 |
| `06-系统架构与调用链.md` | Mermaid 图和上传、RAG、权限、OGX 调用链 |
| `07-数据库与权限模型说明.md` | SQLAlchemy 模型、migration、RBAC/ACL/Retrieval 权限模型 |
| `08-OGX底层能力说明.md` | OGX 负责的解析、Chunk、Embedding、Vector Store、Retrieval 能力 |
| `09-已知问题与后续优化建议.md` | 静态分析发现的风险、限制和后续优化建议 |
| `10-交接检查清单.md` | 代码理解和服务器交接检查项 |


## 接手原则

- 业务需求通常优先修改 `ailitchi-knowledge`。
- 登录、用户、角色、部门、ACL、知识库、文档、RAG 问答入口通常看 `ailitchi-knowledge/backend` 和 `ailitchi-knowledge/frontend`。
- 文档解析、OCR、Chunk、Embedding、Vector Store、Retrieval 底层行为通常看 `ogx-baseline`。
- 模型推理慢、模型不存在、Ollama/vLLM/OpenAI 等 provider 不通，必须结合模型服务和 OGX 生产配置核实。

