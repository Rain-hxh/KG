"""
模块名称：数据库基础模型模块

职责：定义 SQLAlchemy 声明式基类和企业表通用字段。

主要能力：
- 提供 Base.metadata 给 Alembic 自动发现模型。
- 为业务表提供 id、created_at、updated_at 公共字段。
- 导入各业务模型模块以注册元数据。

依赖：SQLAlchemy ORM。

不负责内容：
- 不负责创建数据库连接。
- 不负责执行 migration。
- 不负责 OGX 调用、RAG、文件上传或业务权限判断。
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """SQLAlchemy 声明式基类。

    输出 Base.metadata 给 Alembic 和运行时 ORM 使用。
    不包含业务字段。
    """


class BaseModel(Base):
    """企业平台表公共字段基类。

    为继承模型提供 UUID 主键、创建时间和更新时间。
    不包含 tenant_id，因为并非所有表都按租户隔离。
    """

    __abstract__ = True

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


# Import model modules so Alembic can discover all metadata from Base.metadata.
from app.modules.auth import models as auth_models  # noqa: E402,F401
from app.modules.knowledge import models as knowledge_models  # noqa: E402,F401
from app.modules.organization import models as organization_models  # noqa: E402,F401
from app.modules.permission import models as permission_models  # noqa: E402,F401
from app.modules.tenant import models as tenant_models  # noqa: E402,F401
