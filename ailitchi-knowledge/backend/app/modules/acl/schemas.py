"""Pydantic schemas for resource ACL management APIs.

Grant requests keep tenant, permission, resource targeting, and enabled state
server-controlled. Principal selector responses expose only the fields needed by ACL UI.
"""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict


PrincipalType = Literal["USER", "ROLE", "DEPARTMENT"]
ResourceType = Literal["knowledge_base", "document"]


class ACLGrantCreate(BaseModel):
    """Client input for granting retrieve access to one principal."""

    model_config = ConfigDict(extra="forbid")

    principal_type: PrincipalType
    principal_id: uuid.UUID


class ACLGrantRead(BaseModel):
    """External ACL grant representation enriched with principal display data."""

    id: uuid.UUID
    principal_type: PrincipalType
    principal_id: uuid.UUID
    principal_name: str
    principal_detail: str | None = None
    resource_type: ResourceType
    permission_code: str
    enabled: bool


class ACLUserPrincipalRead(BaseModel):
    """Selectable active user exposed to an authorized KB ACL manager."""

    id: uuid.UUID
    display_name: str
    email: str


class ACLNamedPrincipalRead(BaseModel):
    """Selectable role or department exposed to an authorized KB ACL manager."""

    id: uuid.UUID
    name: str
