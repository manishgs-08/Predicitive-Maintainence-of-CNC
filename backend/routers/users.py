"""User management REST endpoints (Manager-scoped, no privilege escalation)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, status

from backend.auth.authentication import get_current_user
from backend.auth.permissions import require_roles
from backend.database.models import UserRole
from backend.dependencies import get_user_service
from backend.schemas import CreateUserRequest, ErrorResponse, UpdateUserRequest, UserResponse
from backend.services.user_service import UserService

router = APIRouter(prefix="/api/v1/users", tags=["Users"])


@router.get(
    "",
    response_model=list[UserResponse],
    summary="List user accounts (Manager only)",
    responses={401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}},
)
async def list_users(
    role: str | None = Query(default=None),
    current_user: dict[str, Any] = Depends(get_current_user),
    user_service: UserService = Depends(get_user_service),
) -> list[UserResponse]:
    require_roles(current_user, UserRole.MANAGER)
    return [UserResponse(**u) for u in user_service.list_users(role=role)]


@router.post(
    "",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an operational WORKER account (Manager only)",
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
    },
)
async def create_user(
    payload: CreateUserRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
    user_service: UserService = Depends(get_user_service),
) -> UserResponse:
    require_roles(current_user, UserRole.MANAGER)
    created = user_service.create_operational_user(
        actor=current_user,
        full_name=payload.full_name,
        username=payload.username,
        email=payload.email,
        password=payload.password,
        role=payload.role,
    )
    return UserResponse(**created)


@router.get(
    "/{user_id}",
    response_model=UserResponse,
    summary="Get user account details (Manager only)",
)
async def get_user(
    user_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
    user_service: UserService = Depends(get_user_service),
) -> UserResponse:
    require_roles(current_user, UserRole.MANAGER)
    return UserResponse(**user_service.get_user(user_id))


@router.patch(
    "/{user_id}",
    response_model=UserResponse,
    summary="Update non-security profile info or active status (Manager only; role changes forbidden)",
)
async def update_user(
    user_id: str,
    payload: UpdateUserRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
    user_service: UserService = Depends(get_user_service),
) -> UserResponse:
    require_roles(current_user, UserRole.MANAGER)
    updated = user_service.update_operational_user(
        actor=current_user,
        target_user_id=user_id,
        full_name=payload.full_name,
        email=payload.email,
        is_active=payload.is_active,
        requested_role=payload.role,
    )
    return UserResponse(**updated)
