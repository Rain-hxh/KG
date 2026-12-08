"""create_resource_acl_grants(资源级检索 ACL 授权表)
建立 Permission-aware Retrieval V1 Phase 4 所需的 concrete resource allow grant。

Revision ID: 20260828_0003
Revises: 20260824_0002
Create Date: 2026-08-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260828_0003"
down_revision: str | None = "20260824_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def base_columns() -> list[sa.Column]:
    """返回项目通用基础列。"""

    return [
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    ]


def upgrade() -> None:
    """创建 resource_acl_grants 表和检索权限解析索引。"""

    op.create_table(
        "resource_acl_grants",
        *base_columns(),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("permission_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("principal_type", sa.String(length=32), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("role_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("resource_type", sa.String(length=32), nullable=False),
        sa.Column("knowledge_base_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.CheckConstraint(
            "principal_type in ('USER', 'ROLE', 'DEPARTMENT')",
            name="ck_resource_acl_grants_principal_type",
        ),
        sa.CheckConstraint(
            "resource_type in ('knowledge_base', 'document')",
            name="ck_resource_acl_grants_resource_type",
        ),
        sa.CheckConstraint(
            """
            (
                principal_type = 'USER'
                and user_id is not null
                and role_id is null
                and department_id is null
            )
            or (
                principal_type = 'ROLE'
                and user_id is null
                and role_id is not null
                and department_id is null
            )
            or (
                principal_type = 'DEPARTMENT'
                and user_id is null
                and role_id is null
                and department_id is not null
            )
            """,
            name="ck_resource_acl_grants_principal_target",
        ),
        sa.CheckConstraint(
            """
            (
                resource_type = 'knowledge_base'
                and knowledge_base_id is not null
                and document_id is null
            )
            or (
                resource_type = 'document'
                and knowledge_base_id is not null
                and document_id is not null
            )
            """,
            name="ck_resource_acl_grants_resource_target",
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["permission_id"], ["permissions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["role_id"], ["roles.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["department_id"], ["departments.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["knowledge_base_id"], ["knowledge_bases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_index("ix_resource_acl_grants_tenant_id", "resource_acl_grants", ["tenant_id"])
    op.create_index(
        "ix_resource_acl_grants_tenant_permission_resource",
        "resource_acl_grants",
        [
            "tenant_id",
            "permission_id",
            "resource_type",
            "knowledge_base_id",
            "document_id",
            "enabled",
        ],
    )
    op.create_index(
        "ix_resource_acl_grants_user",
        "resource_acl_grants",
        ["tenant_id", "principal_type", "user_id", "permission_id", "resource_type", "enabled"],
    )
    op.create_index(
        "ix_resource_acl_grants_role",
        "resource_acl_grants",
        ["tenant_id", "principal_type", "role_id", "permission_id", "resource_type", "enabled"],
    )
    op.create_index(
        "ix_resource_acl_grants_department",
        "resource_acl_grants",
        [
            "tenant_id",
            "principal_type",
            "department_id",
            "permission_id",
            "resource_type",
            "enabled",
        ],
    )

    op.create_index(
        "uq_resource_acl_grants_user_kb",
        "resource_acl_grants",
        ["tenant_id", "user_id", "permission_id", "knowledge_base_id"],
        unique=True,
        postgresql_where=sa.text(
            "principal_type = 'USER' and resource_type = 'knowledge_base' and document_id is null"
        ),
    )
    op.create_index(
        "uq_resource_acl_grants_role_kb",
        "resource_acl_grants",
        ["tenant_id", "role_id", "permission_id", "knowledge_base_id"],
        unique=True,
        postgresql_where=sa.text(
            "principal_type = 'ROLE' and resource_type = 'knowledge_base' and document_id is null"
        ),
    )
    op.create_index(
        "uq_resource_acl_grants_department_kb",
        "resource_acl_grants",
        ["tenant_id", "department_id", "permission_id", "knowledge_base_id"],
        unique=True,
        postgresql_where=sa.text(
            "principal_type = 'DEPARTMENT' and resource_type = 'knowledge_base' "
            "and document_id is null"
        ),
    )
    op.create_index(
        "uq_resource_acl_grants_user_document",
        "resource_acl_grants",
        ["tenant_id", "user_id", "permission_id", "document_id"],
        unique=True,
        postgresql_where=sa.text("principal_type = 'USER' and resource_type = 'document'"),
    )
    op.create_index(
        "uq_resource_acl_grants_role_document",
        "resource_acl_grants",
        ["tenant_id", "role_id", "permission_id", "document_id"],
        unique=True,
        postgresql_where=sa.text("principal_type = 'ROLE' and resource_type = 'document'"),
    )
    op.create_index(
        "uq_resource_acl_grants_department_document",
        "resource_acl_grants",
        ["tenant_id", "department_id", "permission_id", "document_id"],
        unique=True,
        postgresql_where=sa.text("principal_type = 'DEPARTMENT' and resource_type = 'document'"),
    )


def downgrade() -> None:
    """删除 resource_acl_grants 表及索引。"""

    op.drop_index("uq_resource_acl_grants_department_document", table_name="resource_acl_grants")
    op.drop_index("uq_resource_acl_grants_role_document", table_name="resource_acl_grants")
    op.drop_index("uq_resource_acl_grants_user_document", table_name="resource_acl_grants")
    op.drop_index("uq_resource_acl_grants_department_kb", table_name="resource_acl_grants")
    op.drop_index("uq_resource_acl_grants_role_kb", table_name="resource_acl_grants")
    op.drop_index("uq_resource_acl_grants_user_kb", table_name="resource_acl_grants")
    op.drop_index("ix_resource_acl_grants_department", table_name="resource_acl_grants")
    op.drop_index("ix_resource_acl_grants_role", table_name="resource_acl_grants")
    op.drop_index("ix_resource_acl_grants_user", table_name="resource_acl_grants")
    op.drop_index(
        "ix_resource_acl_grants_tenant_permission_resource",
        table_name="resource_acl_grants",
    )
    op.drop_index("ix_resource_acl_grants_tenant_id", table_name="resource_acl_grants")
    op.drop_table("resource_acl_grants")
