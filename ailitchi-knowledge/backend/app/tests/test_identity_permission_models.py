from sqlalchemy import ForeignKeyConstraint, UniqueConstraint

from app.db.base import Base
from app.modules.auth.models import User
from app.modules.organization.models import Department, UserDepartment
from app.modules.permission.models import (
    Permission,
    ResourceACLGrant,
    Role,
    RolePermission,
    UserRole,
)
from app.modules.tenant.models import Tenant


def test_identity_permission_tables_are_registered() -> None:
    expected_tables = {
        "tenants",
        "users",
        "departments",
        "user_departments",
        "roles",
        "permissions",
        "user_roles",
        "role_permissions",
        "resource_acl_grants",
    }

    assert expected_tables <= set(Base.metadata.tables)


def test_tenant_scoped_tables_have_tenant_id() -> None:
    tenant_scoped_models = [
        User,
        Department,
        UserDepartment,
        Role,
        UserRole,
        RolePermission,
        ResourceACLGrant,
    ]

    for model in tenant_scoped_models:
        assert "tenant_id" in model.__table__.columns

    assert "tenant_id" not in Tenant.__table__.columns
    assert "tenant_id" not in Permission.__table__.columns


def test_expected_unique_constraints_exist() -> None:
    expected = {
        "tenants": {"uq_tenants_slug"},
        "users": {"uq_users_tenant_email"},
        "departments": {"uq_departments_tenant_parent_name"},
        "roles": {"uq_roles_tenant_code"},
        "permissions": {"uq_permissions_code"},
        "user_departments": {"uq_user_departments_tenant_user_department"},
        "user_roles": {"uq_user_roles_tenant_user_role"},
        "role_permissions": {"uq_role_permissions_tenant_role_permission"},
    }

    for table_name, constraint_names in expected.items():
        table = Base.metadata.tables[table_name]
        actual_names = {
            constraint.name
            for constraint in table.constraints
            if isinstance(constraint, UniqueConstraint)
        }
        assert constraint_names <= actual_names


def test_resource_acl_grant_expected_indexes_exist() -> None:
    """资源 ACL grant 表声明 principal/resource 查询和去重索引。"""

    index_names = {index.name for index in ResourceACLGrant.__table__.indexes}

    assert {
        "ix_resource_acl_grants_tenant_permission_resource",
        "ix_resource_acl_grants_user",
        "ix_resource_acl_grants_role",
        "ix_resource_acl_grants_department",
        "uq_resource_acl_grants_user_document",
        "uq_resource_acl_grants_role_document",
        "uq_resource_acl_grants_department_document",
        "uq_resource_acl_grants_user_kb",
        "uq_resource_acl_grants_role_kb",
        "uq_resource_acl_grants_department_kb",
    } <= index_names


def test_expected_foreign_keys_exist() -> None:
    expected = {
        "users": {"tenants"},
        "departments": {"tenants", "departments"},
        "roles": {"tenants"},
        "user_departments": {"tenants", "users", "departments"},
        "user_roles": {"tenants", "users", "roles"},
        "role_permissions": {"tenants", "roles", "permissions"},
        "resource_acl_grants": {
            "tenants",
            "permissions",
            "users",
            "roles",
            "departments",
            "knowledge_bases",
            "documents",
        },
    }

    for table_name, referred_tables in expected.items():
        table = Base.metadata.tables[table_name]
        actual_referred_tables = {
            element.column.table.name
            for constraint in table.constraints
            if isinstance(constraint, ForeignKeyConstraint)
            for element in constraint.elements
        }
        assert referred_tables <= actual_referred_tables
