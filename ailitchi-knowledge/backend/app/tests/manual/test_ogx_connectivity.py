"""
模块名称：OGX 人工联调脚本

职责：在部署服务器上人工验证 Ailitchi OGX MVP Client 是否能调用真实 OGX。

主要能力：
- 读取 OGX_BASE_URL 和 OGX_API_KEY 配置。
- 调用 GET /v1/models 验证 OGX 基础连通性。
- 连通后调用 FileAdapter.upload() 和 get_status() 验证 Files API 最小闭环。

依赖：app.core.config.settings、OGXClient、FileAdapter。

不负责内容：
- 不作为 pytest 自动测试执行。
- 不创建 Ailitchi Document 或 KnowledgeBase。
- 不实现 KnowledgeAdapter、Retrieval、Agent、Audit 或前端。
"""

from __future__ import annotations

from app.core.config import settings
from app.modules.ogx_adapter.client import OGXClient
from app.modules.ogx_adapter.exceptions import OGXAdapterError
from app.modules.ogx_adapter.file_adapter import FileAdapter


def main() -> None:
    """执行真实 OGX 人工联调。

    成功时打印 models、upload 和 status 结果；失败时打印 Adapter 异常。
    """

    client = OGXClient(
        base_url=settings.ogx_base_url,
        api_key=settings.ogx_api_key,
        timeout_seconds=30.0,
    )

    print(f"OGX_BASE_URL: {settings.ogx_base_url}")
    print("Checking GET /v1/models ...")

    try:
        models = client.get("/v1/models")
    except OGXAdapterError as exc:
        print(f"GET /v1/models failed: {exc}")
        raise SystemExit(1) from exc

    print("GET /v1/models succeeded.")
    print(models)

    print("Checking FileAdapter.upload() ...")
    adapter = FileAdapter(client)
    try:
        uploaded = adapter.upload(
            file_bytes=b"Ailitchi Knowledge OGX connectivity smoke test.\n",
            filename="ailitchi-ogx-smoke-test.txt",
            purpose="user_data",
            metadata={
                "ailitchi_purpose": "knowledge",
                "source": "manual_deploy_check",
                "service": "ailitchi-knowledge",
            },
        )
        print("FileAdapter.upload() succeeded.")
        print(uploaded)

        status = adapter.get_status(uploaded.id)
        print("FileAdapter.get_status() succeeded.")
        print(status)
    except OGXAdapterError as exc:
        print(f"FileAdapter check failed: {exc}")
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
