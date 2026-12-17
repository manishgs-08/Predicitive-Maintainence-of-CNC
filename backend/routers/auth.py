"""Authentication endpoints: login, logout, and current-user inspection."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from backend.auth.authentication import (
    AuthError,
    AuthService,
    get_auth_service,
    get_bearer_token,
    get_current_user,
)
from backend.schemas import ErrorResponse, LoginRequest, LoginResponse, UserResponse, WsTicketResponse

router = APIRouter(prefix="/api/v1/auth", tags=["Authentication"])


@router.post(
    "/login",
    response_model=LoginResponse,
    summary="Authenticate user and issue a persistent server-managed bearer token",
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
    },
)
async def login(
    payload: LoginRequest,
    request: Request,
    auth_service: AuthService = Depends(get_auth_service),
) -> LoginResponse:
    client_host = request.client.host if request.client else "local"
    try:
        result = auth_service.login(
            identifier=payload.username,
            password=payload.password,
            client_key=client_host,
        )
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return LoginResponse(**result)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke current session token",
)
async def logout(
    token: str = Depends(get_bearer_token),
    current_user: dict[str, Any] = Depends(get_current_user),
    auth_service: AuthService = Depends(get_auth_service),
) -> None:
    auth_service.logout(token, current_user)


@router.get(
    "/me",
    response_model=UserResponse,
    summary="Return currently authenticated user profile and verified role",
)
async def get_me(current_user: dict[str, Any] = Depends(get_current_user)) -> UserResponse:
    return UserResponse(**current_user)


@router.post(
    "/ws-ticket",
    response_model=WsTicketResponse,
    summary="Issue a short-lived single-use ticket for browser WebSocket authentication",
    responses={401: {"model": ErrorResponse}},
)
async def issue_ws_ticket(
    token: str = Depends(get_bearer_token),
    auth_service: AuthService = Depends(get_auth_service),
) -> WsTicketResponse:
    try:
        ticket, ttl = auth_service.issue_ws_ticket(token)
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return WsTicketResponse(ticket=ticket, expires_in_seconds=ttl)
