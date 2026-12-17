"""Recipient-scoped notification REST endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from backend.auth.authentication import get_current_user
from backend.dependencies import get_notification_service
from backend.schemas import NotificationResponse, UnreadCountResponse
from backend.services.notification_service import NotificationService

router = APIRouter(prefix="/api/v1/notifications", tags=["Notifications"])


@router.get(
    "",
    response_model=list[NotificationResponse],
    summary="List persistent notifications addressed to the authenticated user",
)
async def list_notifications(
    unread_only: bool = Query(default=False),
    unacknowledged_only: bool = Query(default=False),
    severity: str | None = Query(default=None),
    machine_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    current_user: dict[str, Any] = Depends(get_current_user),
    notif_service: NotificationService = Depends(get_notification_service),
) -> list[NotificationResponse]:
    items = notif_service.list_for_user(
        current_user,
        unread_only=unread_only,
        unacknowledged_only=unacknowledged_only,
        severity=severity,
        machine_id=machine_id,
        limit=limit,
    )
    return [NotificationResponse(**n) for n in items]


@router.get(
    "/unread-count",
    response_model=UnreadCountResponse,
    summary="Get unread notification count for the authenticated user",
)
async def get_unread_count(
    current_user: dict[str, Any] = Depends(get_current_user),
    notif_service: NotificationService = Depends(get_notification_service),
) -> UnreadCountResponse:
    return UnreadCountResponse(unread_count=notif_service.unread_count(current_user))


@router.post(
    "/{notification_id}/read",
    response_model=NotificationResponse,
    summary="Mark a notification as read",
)
async def mark_notification_read(
    notification_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
    notif_service: NotificationService = Depends(get_notification_service),
) -> NotificationResponse:
    return NotificationResponse(**notif_service.mark_read(user=current_user, notification_id=notification_id))


@router.post(
    "/{notification_id}/acknowledge",
    response_model=NotificationResponse,
    summary="Explicitly acknowledge a notification (does not clear machine lockout)",
)
async def acknowledge_notification(
    notification_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
    notif_service: NotificationService = Depends(get_notification_service),
) -> NotificationResponse:
    return NotificationResponse(
        **notif_service.mark_acknowledged(user=current_user, notification_id=notification_id)
    )


@router.post(
    "/read-all",
    summary="Mark all notifications for the current user as read",
)
async def mark_all_read(
    current_user: dict[str, Any] = Depends(get_current_user),
    notif_service: NotificationService = Depends(get_notification_service),
) -> dict[str, int]:
    updated = notif_service.mark_all_read(user=current_user)
    return {"marked_read": updated}
