"""ACL management orchestration for knowledge-base and document grants.

This module owns ACL-management authorization and grant lifecycle orchestration.
It does not participate in retrieval-scope resolution and does not introduce any
owner retrieval bypass.
"""

from __future__ import annotations

import uuid

from app.modules.auth.models import User
from app.modules.knowledge.models import Document, KnowledgeBase
from app.modules.knowledge.repository import KnowledgeRepository
from app.modules.organization.models import Department
from app.modules.permission.models import Permission, ResourceACLGrant, Role
from app.modules.permission.repository import PermissionRepository
from app.modules.permission.service import (
    DOCUMENT_RETRIEVE_PERMISSION_CODE,
    KNOWLEDGE_BASE_RETRIEVE_PERMISSION_CODE,
    PermissionService,
)

KNOWLEDGE_BASE_MANAGE_ACL_PERMISSION_CODE = "knowledge_base:manage_acl"


class ACLResourceNotFoundError(ValueError):
    """Raised when an ACL resource or principal is not visible in the current tenant."""


class ACLForbiddenError(PermissionError):
    """Raised when the authenticated user is not allowed to manage the target ACL."""


class ACLManagementService:
    """Authorize ACL managers and orchestrate tenant-scoped grant operations.

    ``tenant_id`` and ``current_user_id`` are expected to come from authenticated
    server context. Persistence remains delegated to the existing knowledge and
    permission repositories.
    """

    def __init__(
        self,
        *,
        permission_repository: PermissionRepository,
        permission_service: PermissionService,
        knowledge_repository: KnowledgeRepository,
    ) -> None:
        self.permission_repository = permission_repository
        self.permission_service = permission_service
        self.knowledge_repository = knowledge_repository

    async def assert_can_manage_kb_acl(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
    ) -> KnowledgeBase:
        """Return the current-tenant KB when the caller may manage its ACL.

        ACL management requires ``knowledge_base:manage_acl`` through the normal
        RBAC permission chain. KnowledgeBase ownership is not an ACL-management grant.
        """

        knowledge_base = await self.knowledge_repository.get_knowledge_base(
            tenant_id,
            knowledge_base_id,
        )
        if knowledge_base is None:
            raise ACLResourceNotFoundError("knowledge base not found")

        if await self.permission_service.user_has_permission(
            tenant_id,
            current_user_id,
            KNOWLEDGE_BASE_MANAGE_ACL_PERMISSION_CODE,
        ):
            return knowledge_base

        raise ACLForbiddenError("current user cannot manage knowledge base ACL")

    async def list_kb_grants(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
    ) -> list[ResourceACLGrant]:
        """List enabled retrieve grants for a manageable KnowledgeBase."""

        knowledge_base = await self.assert_can_manage_kb_acl(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base_id=knowledge_base_id,
        )
        permission = await self._require_permission(KNOWLEDGE_BASE_RETRIEVE_PERMISSION_CODE)
        return await self.permission_repository.list_resource_acl_grants(
            tenant_id=tenant_id,
            permission_id=permission.id,
            resource_type="knowledge_base",
            knowledge_base_id=knowledge_base.id,
            document_id=None,
            enabled=True,
        )

    async def grant_kb_retrieve(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        principal_type: str,
        principal_id: uuid.UUID,
    ) -> ResourceACLGrant:
        """Create, preserve, or re-enable one exact KnowledgeBase retrieve grant."""

        knowledge_base = await self.assert_can_manage_kb_acl(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base_id=knowledge_base_id,
        )
        permission = await self._require_permission(KNOWLEDGE_BASE_RETRIEVE_PERMISSION_CODE)
        principal_kwargs = await self._resolve_principal_target(
            tenant_id=tenant_id,
            principal_type=principal_type,
            principal_id=principal_id,
        )
        return await self._grant_retrieve(
            tenant_id=tenant_id,
            permission=permission,
            principal_type=principal_type,
            resource_type="knowledge_base",
            knowledge_base_id=knowledge_base.id,
            document_id=None,
            principal_kwargs=principal_kwargs,
        )

    async def revoke_kb_grant(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        grant_id: uuid.UUID,
    ) -> ResourceACLGrant:
        """Soft-revoke one exact KnowledgeBase retrieve grant idempotently."""

        knowledge_base = await self.assert_can_manage_kb_acl(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base_id=knowledge_base_id,
        )
        permission = await self._require_permission(KNOWLEDGE_BASE_RETRIEVE_PERMISSION_CODE)
        grant = await self.permission_repository.get_resource_acl_grant_by_id(
            tenant_id=tenant_id,
            grant_id=grant_id,
        )
        self._assert_grant_target(
            grant,
            permission_id=permission.id,
            resource_type="knowledge_base",
            knowledge_base_id=knowledge_base.id,
            document_id=None,
        )
        return await self._disable_grant(grant)

    async def list_document_grants(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        document_id: uuid.UUID,
    ) -> list[ResourceACLGrant]:
        """List enabled retrieve grants for a document after parent-KB authorization."""

        document = await self._get_document_or_raise(tenant_id=tenant_id, document_id=document_id)
        await self.assert_can_manage_kb_acl(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base_id=document.knowledge_base_id,
        )
        permission = await self._require_permission(DOCUMENT_RETRIEVE_PERMISSION_CODE)
        return await self.permission_repository.list_resource_acl_grants(
            tenant_id=tenant_id,
            permission_id=permission.id,
            resource_type="document",
            knowledge_base_id=document.knowledge_base_id,
            document_id=document.id,
            enabled=True,
        )

    async def grant_document_retrieve(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        document_id: uuid.UUID,
        principal_type: str,
        principal_id: uuid.UUID,
    ) -> ResourceACLGrant:
        """Create, preserve, or re-enable one exact Document retrieve grant."""

        document = await self._get_document_or_raise(tenant_id=tenant_id, document_id=document_id)
        await self.assert_can_manage_kb_acl(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base_id=document.knowledge_base_id,
        )
        permission = await self._require_permission(DOCUMENT_RETRIEVE_PERMISSION_CODE)
        principal_kwargs = await self._resolve_principal_target(
            tenant_id=tenant_id,
            principal_type=principal_type,
            principal_id=principal_id,
        )
        return await self._grant_retrieve(
            tenant_id=tenant_id,
            permission=permission,
            principal_type=principal_type,
            resource_type="document",
            knowledge_base_id=document.knowledge_base_id,
            document_id=document.id,
            principal_kwargs=principal_kwargs,
        )

    async def revoke_document_grant(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        document_id: uuid.UUID,
        grant_id: uuid.UUID,
    ) -> ResourceACLGrant:
        """Soft-revoke one exact Document retrieve grant idempotently."""

        document = await self._get_document_or_raise(tenant_id=tenant_id, document_id=document_id)
        await self.assert_can_manage_kb_acl(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base_id=document.knowledge_base_id,
        )
        permission = await self._require_permission(DOCUMENT_RETRIEVE_PERMISSION_CODE)
        grant = await self.permission_repository.get_resource_acl_grant_by_id(
            tenant_id=tenant_id,
            grant_id=grant_id,
        )
        self._assert_grant_target(
            grant,
            permission_id=permission.id,
            resource_type="document",
            knowledge_base_id=document.knowledge_base_id,
            document_id=document.id,
        )
        return await self._disable_grant(grant)

    async def search_users(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        q: str | None = None,
        limit: int = 20,
    ) -> list[User]:
        """Search active tenant users only after ACL-management authorization."""

        await self.assert_can_manage_kb_acl(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base_id=knowledge_base_id,
        )
        return await self.permission_repository.search_active_users(tenant_id, q=q, limit=limit)

    async def search_roles(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        q: str | None = None,
        limit: int = 20,
    ) -> list[Role]:
        """Search tenant roles only after ACL-management authorization."""

        await self.assert_can_manage_kb_acl(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base_id=knowledge_base_id,
        )
        return await self.permission_repository.search_roles(tenant_id, q=q, limit=limit)

    async def search_departments(
        self,
        *,
        tenant_id: uuid.UUID,
        current_user_id: uuid.UUID,
        knowledge_base_id: uuid.UUID,
        q: str | None = None,
        limit: int = 20,
    ) -> list[Department]:
        """Search tenant departments only after ACL-management authorization."""

        await self.assert_can_manage_kb_acl(
            tenant_id=tenant_id,
            current_user_id=current_user_id,
            knowledge_base_id=knowledge_base_id,
        )
        return await self.permission_repository.search_departments(tenant_id, q=q, limit=limit)

    async def _require_permission(self, code: str) -> Permission:
        permission = await self.permission_repository.get_permission_by_code(code)
        if permission is None:
            raise RuntimeError(f"required permission is not seeded: {code}")
        return permission

    async def _get_document_or_raise(
        self,
        *,
        tenant_id: uuid.UUID,
        document_id: uuid.UUID,
    ) -> Document:
        document = await self.knowledge_repository.get_document(tenant_id, document_id)
        if document is None:
            raise ACLResourceNotFoundError("document not found")
        return document

    async def _resolve_principal_target(
        self,
        *,
        tenant_id: uuid.UUID,
        principal_type: str,
        principal_id: uuid.UUID,
    ) -> dict[str, uuid.UUID | None]:
        if principal_type == "USER":
            principal = await self.permission_repository.get_active_user_principal(
                tenant_id,
                principal_id,
            )
            kwargs: dict[str, uuid.UUID | None] = {
                "user_id": principal_id,
                "role_id": None,
                "department_id": None,
            }
        elif principal_type == "ROLE":
            principal = await self.permission_repository.get_role_principal(
                tenant_id,
                principal_id,
            )
            kwargs = {
                "user_id": None,
                "role_id": principal_id,
                "department_id": None,
            }
        elif principal_type == "DEPARTMENT":
            principal = await self.permission_repository.get_department_principal(
                tenant_id,
                principal_id,
            )
            kwargs = {
                "user_id": None,
                "role_id": None,
                "department_id": principal_id,
            }
        else:
            raise ACLResourceNotFoundError("principal not found")

        if principal is None:
            raise ACLResourceNotFoundError("principal not found")
        return kwargs

    async def _grant_retrieve(
        self,
        *,
        tenant_id: uuid.UUID,
        permission: Permission,
        principal_type: str,
        resource_type: str,
        knowledge_base_id: uuid.UUID,
        document_id: uuid.UUID | None,
        principal_kwargs: dict[str, uuid.UUID | None],
    ) -> ResourceACLGrant:
        existing = await self.permission_repository.get_resource_acl_grant(
            tenant_id=tenant_id,
            permission_id=permission.id,
            principal_type=principal_type,
            resource_type=resource_type,
            knowledge_base_id=knowledge_base_id,
            document_id=document_id,
            **principal_kwargs,
        )
        if existing is None:
            return await self.permission_repository.create_resource_acl_grant(
                tenant_id=tenant_id,
                permission_id=permission.id,
                principal_type=principal_type,
                resource_type=resource_type,
                knowledge_base_id=knowledge_base_id,
                document_id=document_id,
                enabled=True,
                **principal_kwargs,
            )
        if not existing.enabled:
            return await self.permission_repository.set_resource_acl_grant_enabled(existing, True)
        return existing

    def _assert_grant_target(
        self,
        grant: ResourceACLGrant | None,
        *,
        permission_id: uuid.UUID,
        resource_type: str,
        knowledge_base_id: uuid.UUID,
        document_id: uuid.UUID | None,
    ) -> None:
        if (
            grant is None
            or grant.permission_id != permission_id
            or grant.resource_type != resource_type
            or grant.knowledge_base_id != knowledge_base_id
            or grant.document_id != document_id
        ):
            raise ACLResourceNotFoundError("grant not found")

    async def _disable_grant(self, grant: ResourceACLGrant) -> ResourceACLGrant:
        if grant.enabled:
            return await self.permission_repository.set_resource_acl_grant_enabled(grant, False)
        return grant
