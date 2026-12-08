"""Internal user management routes for tenant administrators."""

from __future__ import annotations

from typing import Annotated
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from app.db.session import get_db_session
from app.modules.auth.repository import UserRepository
from app.modules.auth.schemas import (
    UserCreate,
    UserRead,
    UserResourceAccessRead,
    UserResourceDocumentRead,
    serialize_user,
)
from app.modules.auth.service import (
    AuthService,
    CannotDeleteCurrentUserError,
    CannotDeleteSuperuserError,
    DuplicateUserEmailError,
    UserManagementForbiddenError,
    UserManagementService,
    UserNotFoundError,
)
from app.modules.knowledge.router import (
    CurrentUser,
    get_current_user,
    get_knowledge_service,
    get_permission_service,
    require_permission,
)
from app.modules.permission.repository import PermissionRepository
from app.modules.permission.service import PermissionService
from app.modules.knowledge.service import KnowledgeService


router = APIRouter(prefix="/api/v1/users", tags=["users"])


async def get_user_management_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> UserManagementService:
    """Build user-management service with one request-scoped transaction."""

    user_repository = UserRepository(session)
    permission_repository = PermissionRepository(session)
    return UserManagementService(
        user_repository=user_repository,
        permission_repository=permission_repository,
        auth_service=AuthService(user_repository),
        permission_service=PermissionService(permission_repository),
    )


@router.post(
    "",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_permission("user:create"))],
)
async def create_user(
    payload: UserCreate,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[UserManagementService, Depends(get_user_management_service)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> UserRead:
    """Create one employee account in the authenticated tenant."""

    try:
        user = await service.create_employee_user(
            tenant_id=current_user.tenant_id,
            email=payload.email,
            display_name=payload.display_name,
            initial_password=payload.initial_password,
        )
        response = serialize_user(user)
        await session.commit()
        return response
    except DuplicateUserEmailError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User email already exists",
        ) from exc
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User email already exists",
        ) from exc
    except Exception:
        await session.rollback()
        raise


@router.get(
    "",
    response_model=list[UserRead],
    dependencies=[Depends(require_permission("user:read"))],
)
async def list_users(
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[UserManagementService, Depends(get_user_management_service)],
    q: Annotated[str | None, Query(max_length=100)] = None,
) -> list[UserRead]:
    """List users from the authenticated tenant only."""

    users = await service.list_users(tenant_id=current_user.tenant_id, q=q)
    return [serialize_user(user) for user in users]


@router.get(
    "/{user_id}/resource-access",
    response_model=list[UserResourceAccessRead],
)
async def get_user_resource_access(
    user_id: uuid.UUID,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    user_service: Annotated[UserManagementService, Depends(get_user_management_service)],
    permission_service: Annotated[PermissionService, Depends(get_permission_service)],
    knowledge_service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> list[UserResourceAccessRead]:
    """Return effective KB/document retrieval access for self or an authorized user manager."""

    target = await user_service.user_repository.get(current_user.tenant_id, user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    if current_user.id != user_id:
        allowed = await permission_service.user_has_permission(
            current_user.tenant_id, current_user.id, "user:read"
        )
        if not allowed:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Permission denied")

    knowledge_bases = await knowledge_service.list_knowledge_bases(current_user.tenant_id)
    result: list[UserResourceAccessRead] = []
    for kb in knowledge_bases:
        scope = await permission_service.resolve_retrieval_scope(
            current_user.tenant_id, user_id, kb.id
        )
        if scope.is_empty:
            continue
        documents: list[UserResourceDocumentRead] = []
        if not scope.all_documents:
            kb_documents = await knowledge_service.list_documents(
                current_user.tenant_id, kb.id
            )
            documents = [
                UserResourceDocumentRead(id=str(doc.id), title=doc.title)
                for doc in kb_documents
                if doc.id in scope.document_ids
            ]
        result.append(
            UserResourceAccessRead(
                knowledge_base_id=str(kb.id),
                knowledge_base_name=kb.name,
                all_documents=scope.all_documents,
                documents=documents,
            )
        )
    return result


@router.delete(
    "/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def delete_user(
    user_id: uuid.UUID,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[UserManagementService, Depends(get_user_management_service)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    """Hard-delete a non-superuser employee account and its account bindings."""

    try:
        await service.delete_user(
            tenant_id=current_user.tenant_id,
            current_user_id=current_user.id,
            target_user_id=user_id,
        )
        await session.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except UserNotFoundError as exc:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found") from exc
    except UserManagementForbiddenError as exc:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Permission denied") from exc
    except CannotDeleteCurrentUserError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete current user",
        ) from exc
    except CannotDeleteSuperuserError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete super admin",
        ) from exc
    except Exception:
        await session.rollback()
        raise
