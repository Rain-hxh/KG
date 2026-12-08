<!--
文档名称：Ailitchi Knowledge 前端 Pilot 使用说明
职责：说明本地启动、后端代理、MVP 页面与联调顺序。
-->

# Ailitchi Knowledge Frontend

这是面向公司内网 Pilot 的 React + TypeScript + Vite + Ant Design 前端。

## 本地启动

```powershell
cd E:\PythonProject\KG\ailitchi-knowledge\frontend
npm install
Copy-Item .env.example .env
npm run dev
```

默认开发地址：`http://localhost:5173`。

`.env.example` 已将本地代理默认指向当前测试后端：

```text
http://192.168.126.120:8001
```

如后端地址变化，只修改 `.env` 中：

```text
VITE_DEV_PROXY_TARGET=http://新的后端地址:端口
```

## 当前页面

- `/login`：租户、邮箱、密码登录。
- `/chat`：非流式知识问答与服务端引用展示。
- `/knowledge-bases`：知识库列表与创建。
- `/documents`：文档、版本、原始文件上传、同步状态和版本激活。
- `/acl`：用户/角色/部门的 KB/Document grant 与 revoke。
- `/users`：员工账号列表、搜索和创建。
- `/system`：显示 `/auth/me` 返回的当前身份，便于 Pilot 联调确认 JWT。

## 重要安全边界

前端不会发送或允许用户编辑：

- `tenant_id`
- OGX `vector_store_id`
- 任意 OGX filters
- `current_user_id`
- 超级管理员标识

上述安全边界由后端 JWT、RBAC、ACL 与 DefensiveValidator 最终保证。

## 推荐联调顺序

1. 管理员登录并确认“当前账号”。
2. 创建知识库。
3. 创建文档并上传新版本。
4. 检查同步状态，必要时激活版本。
5. 创建员工账号。
6. ACL 页面给员工授予 Document 或 KB retrieve 权限。
7. 员工登录后进行知识问答。
8. 管理员撤销授权。
9. 员工再次提问，确认出现 `no_context` 或等价无上下文结果。
