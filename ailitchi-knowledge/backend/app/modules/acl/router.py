"""KnowledgeBase and Document ACL management REST API for Phase 5A Tasks 4-5.

The router reuses the existing authenticated CurrentUser dependency and delegates
all management authorization and grant lifecycle decisions to ACLManagementService.
Only response enrichment and the request transaction boundary live here.
"""

from __future__ import annotations

import uuid
from typing import Annotated, NoReturn

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.modules.acl.schemas import (
    ACLGrantCreate,
    ACLGrantRead,
    ACLNamedPrincipalRead,
    ACLUserPrincipalRead,
)
from app.modules.acl.service import ACLForbiddenError, ACLManagementService, ACLResourceNotFoundError
from app.modules.knowledge.repository import KnowledgeRepository
from app.modules.knowledge.router import CurrentUser, get_current_user
from app.modules.permission.models import ResourceACLGrant
from app.modules.permission.repository import PermissionRepository
from app.modules.permission.service import (
    DOCUMENT_RETRIEVE_PERMISSION_CODE,
    KNOWLEDGE_BASE_RETRIEVE_PERMISSION_CODE,
    PermissionService,
)


router = APIRouter(prefix="/api/v1", tags=["acl"])


async def get_acl_permission_repository(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> PermissionRepository:
    """Build the tenant-scoped principal/grant repository used by ACL routes."""

    return PermissionRepository(session)


async def get_acl_management_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    permission_repository: Annotated[
        PermissionRepository,
        Depends(get_acl_permission_repository),
    ],
) -> ACLManagementService:
    """Build Task 3 ACLManagementService without introducing a second auth model."""

    return ACLManagementService(
        permission_repository=permission_repository,
        permission_service=PermissionService(permission_repository),
        knowledge_repository=KnowledgeRepository(session),
    )


def raise_acl_http_error(exc: ACLForbiddenError | ACLResourceNotFoundError) -> NoReturn:
    """Translate Task 3's narrow ACL exceptions without leaking cross-tenant existence."""

    if isinstance(exc, ACLForbiddenError):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="ACL management forbidden",
        ) from exc
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Resource not found",
    ) from exc


async def serialize_grant(
    *,
    grant: ResourceACLGrant,
    tenant_id: uuid.UUID,
    permission_code: str,
    permission_repository: PermissionRepository,
) -> ACLGrantRead:
    """Enrich one validated ACL grant with tenant-scoped principal display data."""

    if grant.principal_type == "USER" and grant.user_id is not None:
        principal = await permission_repository.get_active_user_principal(tenant_id, grant.user_id)
        if principal is None:
            raise ACLResourceNotFoundError("principal not found")
        principal_id = grant.user_id
        principal_name = principal.display_name
        principal_detail = principal.email
    elif grant.principal_type == "ROLE" and grant.role_id is not None:
        principal = await permission_repository.get_role_principal(tenant_id, grant.role_id)
        if principal is None:
            raise ACLResourceNotFoundError("principal not found")
        principal_id = grant.role_id
        principal_name = principal.name
        principal_detail = None
    elif grant.principal_type == "DEPARTMENT" and grant.department_id is not None:
        principal = await permission_repository.get_department_principal(
            tenant_id,
            grant.department_id,
        )
        if principal is None:
            raise ACLResourceNotFoundError("principal not found")
        principal_id = grant.department_id
        principal_name = principal.name
        principal_detail = None
    else:
        raise ACLResourceNotFoundError("principal not found")

    return ACLGrantRead(
        id=grant.id,
        principal_type=grant.principal_type,
        principal_id=principal_id,
        principal_name=principal_name,
        principal_detail=principal_detail,
        resource_type=grant.resource_type,
        permission_code=permission_code,
        enabled=grant.enabled,
    )


@router.get(
    "/knowledge-bases/{kb_id}/grants",
    response_model=list[ACLGrantRead],
)
async def list_knowledge_base_grants(
    kb_id: uuid.UUID,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[ACLManagementService, Depends(get_acl_management_service)],
    permission_repository: Annotated[
        PermissionRepository,
        Depends(get_acl_permission_repository),
    ],
) -> list[ACLGrantRead]:
    """List active KnowledgeBase retrieve grants for an authorized ACL manager."""

    try:
        knowledge_base_id = kb_id
        grants = await service.list_kb_grants(
            tenant_id=current_user.tenant_id,
            current_user_id=current_user.id,
            knowledge_base_id=knowledge_base_id,
        )
        return [
            await serialize_grant(
                grant=grant,
                tenant_id=current_user.tenant_id,
                permission_code=KNOWLEDGE_BASE_RETRIEVE_PERMISSION_CODE,
                permission_repository=permission_repository,
            )
            for grant in grants
        ]
    except (ACLForbiddenError, ACLResourceNotFoundError) as exc:
        raise_acl_http_error(exc)


@router.post(
    "/knowledge-bases/{kb_id}/grants",
    response_model=ACLGrantRead,
    status_code=status.HTTP_200_OK,
)
async def grant_knowledge_base_retrieve(
    kb_id: uuid.UUID,
    payload: ACLGrantCreate,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[ACLManagementService, Depends(get_acl_management_service)],
    permission_repository: Annotated[
        PermissionRepository,
        Depends(get_acl_permission_repository),
    ],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ACLGrantRead:
    """Create or re-enable one KnowledgeBase retrieve grant idempotently."""

    try:
        knowledge_base_id = kb_id
        grant = await service.grant_kb_retrieve(
            tenant_id=current_user.tenant_id,
            current_user_id=current_user.id,
            knowledge_base_id=knowledge_base_id,
            principal_type=payload.principal_type,
            principal_id=payload.principal_id,
        )
        response = await serialize_grant(
            grant=grant,
            tenant_id=current_user.tenant_id,
            permission_code=KNOWLEDGE_BASE_RETRIEVE_PERMISSION_CODE,
            permission_repository=permission_repository,
        )
        await session.commit()
        return response
    except (ACLForbiddenError, ACLResourceNotFoundError) as exc:
        await session.rollback()
        raise_acl_http_error(exc)
    except Exception:
        await session.rollback()
        raise


@router.delete(
    "/knowledge-bases/{kb_id}/grants/{grant_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def revoke_knowledge_base_grant(
    kb_id: uuid.UUID,
    grant_id: uuid.UUID,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[ACLManagementService, Depends(get_acl_management_service)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    """Soft-revoke one KnowledgeBase grant; repeated DELETE remains successful."""

    try:
        knowledge_base_id = kb_id
        await service.revoke_kb_grant(
            tenant_id=current_user.tenant_id,
            current_user_id=current_user.id,
            knowledge_base_id=knowledge_base_id,
            grant_id=grant_id,
        )
        await session.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except (ACLForbiddenError, ACLResourceNotFoundError) as exc:
        await session.rollback()
        raise_acl_http_error(exc)
    except Exception:
        await session.rollback()
        raise



@router.get(
    "/documents/{document_id}/grants",
    response_model=list[ACLGrantRead],
)
async def list_document_grants(
    document_id: uuid.UUID,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[ACLManagementService, Depends(get_acl_management_service)],
    permission_repository: Annotated[
        PermissionRepository,
        Depends(get_acl_permission_repository),
    ],
) -> list[ACLGrantRead]:
    """List active Document retrieve grants after parent-KB ACL authorization."""

    try:
        grants = await service.list_document_grants(
            tenant_id=current_user.tenant_id,
            current_user_id=current_user.id,
            document_id=document_id,
        )
        return [
            await serialize_grant(
                grant=grant,
                tenant_id=current_user.tenant_id,
                permission_code=DOCUMENT_RETRIEVE_PERMISSION_CODE,
                permission_repository=permission_repository,
            )
            for grant in grants
        ]
    except (ACLForbiddenError, ACLResourceNotFoundError) as exc:
        raise_acl_http_error(exc)


@router.post(
    "/documents/{document_id}/grants",
    response_model=ACLGrantRead,
    status_code=status.HTTP_200_OK,
)
async def grant_document_retrieve(
    document_id: uuid.UUID,
    payload: ACLGrantCreate,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[ACLManagementService, Depends(get_acl_management_service)],
    permission_repository: Annotated[
        PermissionRepository,
        Depends(get_acl_permission_repository),
    ],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ACLGrantRead:
    """Create or re-enable one Document retrieve grant idempotently."""

    try:
        grant = await service.grant_document_retrieve(
            tenant_id=current_user.tenant_id,
            current_user_id=current_user.id,
            document_id=document_id,
            principal_type=payload.principal_type,
            principal_id=payload.principal_id,
        )
        response = await serialize_grant(
            grant=grant,
            tenant_id=current_user.tenant_id,
            permission_code=DOCUMENT_RETRIEVE_PERMISSION_CODE,
            permission_repository=permission_repository,
        )
        await session.commit()
        return response
    except (ACLForbiddenError, ACLResourceNotFoundError) as exc:
        await session.rollback()
        raise_acl_http_error(exc)
    except Exception:
        await session.rollback()
        raise


@router.delete(
    "/documents/{document_id}/grants/{grant_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def revoke_document_grant(
    document_id: uuid.UUID,
    grant_id: uuid.UUID,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[ACLManagementService, Depends(get_acl_management_service)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    """Soft-revoke one Document grant; repeated DELETE remains successful."""

    try:
        await service.revoke_document_grant(
            tenant_id=current_user.tenant_id,
            current_user_id=current_user.id,
            document_id=document_id,
            grant_id=grant_id,
        )
        await session.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except (ACLForbiddenError, ACLResourceNotFoundError) as exc:
        await session.rollback()
        raise_acl_http_error(exc)
    except Exception:
        await session.rollback()
        raise


@router.get(
    "/knowledge-bases/{kb_id}/acl-principals/users",
    response_model=list[ACLUserPrincipalRead],
)
async def search_acl_users(
    kb_id: uuid.UUID,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[ACLManagementService, Depends(get_acl_management_service)],
    q: Annotated[str | None, Query(max_length=100)] = None,
) -> list[ACLUserPrincipalRead]:
    """Search active current-tenant users after KB ACL-management authorization."""

    try:
        knowledge_base_id = kb_id
        users = await service.search_users(
            tenant_id=current_user.tenant_id,
            current_user_id=current_user.id,
            knowledge_base_id=knowledge_base_id,
            q=q,
            limit=20,
        )
        return [
            ACLUserPrincipalRead(
                id=user.id,
                display_name=user.display_name,
                email=user.email,
            )
            for user in users
        ]
    except (ACLForbiddenError, ACLResourceNotFoundError) as exc:
        raise_acl_http_error(exc)


@router.get(
    "/knowledge-bases/{kb_id}/acl-principals/roles",
    response_model=list[ACLNamedPrincipalRead],
)
async def search_acl_roles(
    kb_id: uuid.UUID,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[ACLManagementService, Depends(get_acl_management_service)],
    q: Annotated[str | None, Query(max_length=100)] = None,
) -> list[ACLNamedPrincipalRead]:
    """Search current-tenant roles after KB ACL-management authorization."""

    try:
        knowledge_base_id = kb_id
        roles = await service.search_roles(
            tenant_id=current_user.tenant_id,
            current_user_id=current_user.id,
            knowledge_base_id=knowledge_base_id,
            q=q,
            limit=20,
        )
        return [ACLNamedPrincipalRead(id=role.id, name=role.name) for role in roles]
    except (ACLForbiddenError, ACLResourceNotFoundError) as exc:
        raise_acl_http_error(exc)


@router.get(
    "/knowledge-bases/{kb_id}/acl-principals/departments",
    response_model=list[ACLNamedPrincipalRead],
)
async def search_acl_departments(
    kb_id: uuid.UUID,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[ACLManagementService, Depends(get_acl_management_service)],
    q: Annotated[str | None, Query(max_length=100)] = None,
) -> list[ACLNamedPrincipalRead]:
    """Search current-tenant departments after KB ACL-management authorization."""

    try:
        knowledge_base_id = kb_id
        departments = await service.search_departments(
            tenant_id=current_user.tenant_id,
            current_user_id=current_user.id,
            knowledge_base_id=knowledge_base_id,
            q=q,
            limit=20,
        )
        return [
            ACLNamedPrincipalRead(id=department.id, name=department.name)
            for department in departments
        ]
    except (ACLForbiddenError, ACLResourceNotFoundError) as exc:
        raise_acl_http_error(exc)
