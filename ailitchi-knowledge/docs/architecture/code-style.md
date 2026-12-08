# Ailitchi Knowledge Code Style

本文档定义后端代码注释、分层职责和企业边界规范。目标是让后续 Sprint 在不接入 OGX Core 的前提下，保持 Ailitchi Knowledge 的企业平台职责清晰。

## Python 注释规范

每个业务 Python 文件顶部必须包含模块级 docstring，说明：

- 模块名称
- 职责
- 主要能力
- 依赖
- 不负责内容

主要 class 必须包含类级 docstring，说明类职责、输入输出和不负责内容。

Service、Repository、权限判断、状态流转函数必须包含函数级 docstring，说明：

- 功能
- 参数含义
- 返回结果
- 异常情况

不要给简单变量添加注释。只有权限范围、状态转换、外部系统映射、复杂 JSON 结构等需要解释的变量，才添加行内或块级注释。

## Service 职责

Service 是业务边界，负责：

- 业务生命周期规则
- 权限服务调用
- tenant 隔离的业务校验
- 状态流转
- 调用 Repository 完成持久化

Service 不负责：

- 直接拼 SQL
- 解析 HTTP 请求
- 返回 HTTP 状态码
- 调用 OGX API
- 文件上传、Embedding、RAG、Agent 执行

## Repository 职责

Repository 是数据库访问边界，负责：

- 按 tenant_id 查询数据
- 封装 ORM 查询
- 创建和 flush ORM 对象
- 提供业务层需要的最小查询方法

Repository 不负责：

- 判断当前用户权限
- 解析 token
- 做 HTTP 错误映射
- 执行 OGX、RAG、文件上传或外部任务

## Router 禁止事项

Router 只负责 HTTP 边界：

- 解析请求参数
- 注入当前用户和 Service
- 执行接口级权限依赖
- 调用 Service
- 将业务异常映射为 HTTP 响应

Router 禁止：

- 直接写复杂数据库查询
- 绕过 Service 修改业务状态
- 调用 OGX API
- 处理文件解析、Embedding、RAG 或 Agent 执行
- 在接口中硬编码跨租户访问逻辑

## OGX 边界原则

Ailitchi Knowledge 是企业平台主导，OGX 是底层 AI 执行引擎。当前阶段禁止修改或调用 OGX Core。

允许在 Ailitchi 数据模型中保留未来映射字段，例如：

- `ogx_vector_store_id`
- `ogx_file_id`
- `ogx_vector_store_file_id`
- `ogx_batch_id`

这些字段只表示未来 Adapter 映射关系，不代表当前代码可以直接调用 OGX。

未来 OGX 相关调用必须通过 Adapter 层进入，不得从 Router、Service 或 Repository 中散落调用。

## Tenant 隔离原则

所有企业业务对象必须以 `tenant_id` 作为隔离边界。

查询规则：

- Repository 查询必须包含 tenant 条件，除非查询的是全局权限码等明确全局对象。
- Service 在创建下级对象前，必须确认父对象属于当前 tenant。
- Router 不接受客户端传入的 tenant_id 作为可信来源，tenant_id 必须来自当前用户上下文。

权限规则：

- RBAC 判断回答“用户是否拥有某个权限码”。
- KnowledgeBase 和 Document 的资源可见性由 KnowledgePermissionService 或未来 ACL 服务判断。
- 检索、索引和 OGX metadata filter 的权限转换必须在未来 Adapter 边界显式实现。
