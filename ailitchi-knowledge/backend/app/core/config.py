"""
模块名称：核心配置模块

职责：集中读取应用运行配置，并为 FastAPI、数据库、JWT 和默认种子数据提供配置入口。

主要能力：
- 从环境变量或 .env 文件读取本地运行配置。
- 提供数据库、Redis、对象存储和 OGX 未来对接地址的配置值。
- 提供默认租户和管理员初始化参数。

依赖：pydantic-settings。

不负责内容：
- 不负责创建数据库连接。
- 不负责执行数据库迁移。
- 不负责调用 OGX、RAG 或文件上传能力。
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """应用配置对象。

    输入来自环境变量和 .env 文件；输出为强类型配置字段，供其他模块读取。
    本类只声明配置，不做网络连接、数据库初始化或外部服务调用。
    """

    app_name: str = "Ailitchi Knowledge Backend"
    app_env: str = "local"
    debug: bool = True

    database_url: str = "postgresql+asyncpg://ailitchi:ailitchi@localhost:5432/ailitchi_knowledge"
    redis_url: str = "redis://localhost:6379/0"
    object_storage_endpoint: str = "http://localhost:9000"
    object_storage_bucket: str = "ailitchi-knowledge"

    ogx_base_url: str = "http://localhost:18080"
    ogx_api_key: str = ""
    ogx_version: str = "1.2.2"

    # RAG inference settings describe OGX model parameters; model id comes from OGX.
    rag_model: str = "ollama/qwen3:14b"
    rag_temperature: float = 0.1
    rag_max_output_tokens: int = 2048
    rag_request_timeout_seconds: float = 120.0
    rag_max_context_tokens: int = 12000
    rag_max_history_messages: int = 8
    rag_top_k: int = 8
    rag_reranker_enabled: bool = False
    rag_reranker_model: str = "Qwen/Qwen3-Reranker-0.6B"

    # JWT认证配置
    jwt_secret_key: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60

    # 默认初始化租户配置
    default_tenant_name: str = "Default Tenant"
    default_tenant_slug: str = "default"

    # 默认管理员配置
    default_admin_email: str = "admin@example.com"
    default_admin_password: str = "Admin@123456"
    default_admin_display_name: str = "Default Admin"



    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")


settings = Settings()
