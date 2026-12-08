# Ailitchi Knowledge

Ailitchi Knowledge 是企业级 AI 知识库平台。V1 采用企业平台主导 + OGX Adapter 架构。

## 项目定位

Ailitchi Knowledge 负责企业平台能力：

- 用户
- 部门
- RBAC / ACL 权限
- KnowledgeBase
- Document
- Chunk 权限元数据
- Expert Agent
- Model 管理
- Audit
- Security

OGX v1.2.2 负责底层 AI 能力：

- File Processing
- Chunk
- Embedding
- Vector Search
- RAG
- Agent Execution

禁止修改 OGX Core，禁止将企业权限逻辑写入 OGX。

## 目录说明

```text
backend/      Ailitchi 企业平台后端
frontend/     用户端与管理端前端
adapter/      OGX Adapter 防腐层
docs/         架构、API、数据库、部署文档
deployment/   Docker 与部署配置
storage/      本地开发文件目录
```

## 本地启动

启动基础依赖：

```bash
cd deployment
docker compose --env-file .env.example up -d
```

启动后端：

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

健康检查：

```bash
curl http://localhost:8000/health
```

启动前端：

```bash
cd frontend
npm install
npm run dev
```

## 开发规范

- 所有企业业务数据必须预留 `tenant_id`。
- 所有权限判断必须在进入 OGX Adapter 前完成。
- 不允许前端作为权限边界。
- Credential 不允许明文存储或明文返回。
- 每次 AI 问答后续必须带 `trace_id`。
- Sprint 0 只提供工程骨架，不包含业务表和业务逻辑。
