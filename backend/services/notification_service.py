"""Centralized backend notification service with role-specific wording and deduplication."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, status

from backend.database.models import NOTIFICATION_PRIORITY_RANK, NotificationSeverity, UserRole
from backend.database.repositories import (
    AssignmentRepository,
    MaintenanceRepository,
    NotificationRepository,
    UserRepository,
)
from backend.services.audit_service import AuditService


class NotificationService:
    """Creates persistent, recipient-scoped notifications and manages read/acknowledgment state."""

    def __init__(
        self,
        *,
        notifications_repo: NotificationRepository,
        users_repo: UserRepository,
        assignments_repo: AssignmentRepository,
        maintenance_repo: MaintenanceRepository,
        audit_service: AuditService,
    ) -> None:
        self.notifications_repo = notifications_repo
        self.users_repo = users_repo
        self.assignments_repo = assignments_repo
        self.maintenance_repo = maintenance_repo
        self.audit_service = audit_service

    def _resolve_recipients(
        self,
        *,
        machine_id: str | None,
        include_workers: bool = True,
        include_managers: bool = True,
        include_technicians: bool = True,
        extra_user_ids: set[str] | None = None,
        specific_technician_id: str | None = None,
    ) -> dict[str, dict[str, Any]]:
        recipients: dict[str, dict[str, Any]] = {}

        if include_managers:
            for mgr in self.users_repo.list_users(role=UserRole.MANAGER.value, active_only=True):
                recipients[mgr["user_id"]] = mgr

        assignment = self.assignments_repo.get_active_for_machine(machine_id) if machine_id else None

        if include_workers and assignment and assignment.get("worker_id"):
            w = self.users_repo.get_by_id(assignment["worker_id"], include_hash=False)
            if w and w.get("is_active"):
                recipients[w["user_id"]] = w

        if include_technicians:
            tech_ids: set[str] = set()
            if specific_technician_id:
                tech_ids.add(specific_technician_id)
            if assignment and assignment.get("technician_id"):
                tech_ids.add(assignment["technician_id"])
            if machine_id:
                for req in self.maintenance_repo.list_requests(machine_id=machine_id, limit=50):
                    if req.get("status") not in ("COMPLETED", "CANCELLED") and req.get("assigned_technician_id"):
                        tech_ids.add(req["assigned_technician_id"])
            for tid in tech_ids:
                t = self.users_repo.get_by_id(tid, include_hash=False)
                if t and t.get("is_active"):
                    recipients[t["user_id"]] = t

        for uid in extra_user_ids or set():
            u = self.users_repo.get_by_id(uid, include_hash=False)
            if u and u.get("is_active"):
                recipients[u["user_id"]] = u

        return recipients

    def dispatch_for_incident(
        self,
        *,
        event_id: str,
        event_type: str,
        severity: str,
        machine_id: str | None,
        incident_id: str | None = None,
        maintenance_request_id: str | None = None,
        title_by_role: dict[str, str],
        message_by_role: dict[str, str],
        metadata: dict[str, Any] | None = None,
        dedup_prefix: str | None = None,
        include_workers: bool = True,
        include_managers: bool = True,
        include_technicians: bool = True,
        extra_user_ids: set[str] | None = None,
        specific_technician_id: str | None = None,
    ) -> list[dict[str, Any]]:
        recipients = self._resolve_recipients(
            machine_id=machine_id,
            include_workers=include_workers,
            include_managers=include_managers,
            include_technicians=include_technicians,
            extra_user_ids=extra_user_ids,
            specific_technician_id=specific_technician_id,
        )
        created_items: list[dict[str, Any]] = []
        for uid, user in recipients.items():
            role = user["role"]
            title = title_by_role.get(role) or title_by_role.get("DEFAULT") or event_type
            msg = message_by_role.get(role) or message_by_role.get("DEFAULT") or title
            dedup_key = f"{dedup_prefix}" if dedup_prefix else None
            notif, is_new = self.notifications_repo.create(
                recipient_user_id=uid,
                machine_id=machine_id,
                maintenance_request_id=maintenance_request_id,
                incident_id=incident_id,
                event_id=event_id,
                event_type=event_type,
                severity=severity,
                title=title,
                message=msg,
                metadata=metadata,
                dedup_key=dedup_key,
            )
            if is_new:
                created_items.append(notif)
        return created_items

    def list_for_user(
        self,
        user: dict[str, Any],
        *,
        unread_only: bool = False,
        unacknowledged_only: bool = False,
        severity: str | None = None,
        machine_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        items = self.notifications_repo.list_for_user(
            user["user_id"],
            unread_only=unread_only,
            unacknowledged_only=unacknowledged_only,
            severity=severity,
            machine_id=machine_id,
            limit=limit,
        )
        if unacknowledged_only:
            items.sort(
                key=lambda n: (
                    NOTIFICATION_PRIORITY_RANK.get(n["severity"], 99),
                    n["created_at"],
                )
            )
        return items

    def unread_count(self, user: dict[str, Any]) -> int:
        return self.notifications_repo.unread_count(user["user_id"])

    def mark_read(self, *, user: dict[str, Any], notification_id: str) -> dict[str, Any]:
        try:
            return self.notifications_repo.mark_read(notification_id, user["user_id"])
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    def mark_acknowledged(self, *, user: dict[str, Any], notification_id: str) -> dict[str, Any]:
        try:
            notif = self.notifications_repo.mark_acknowledged(notification_id, user["user_id"])
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

        self.audit_service.record(
            acting_user_id=user["user_id"],
            acting_username=user["username"],
            acting_role=user["role"],
            machine_id=notif.get("machine_id"),
            operation="NOTIFICATION_ACKNOWLEDGE",
            operation_result="SUCCESS",
            metadata={
                "notification_id": notification_id,
                "event_type": notif.get("event_type"),
                "severity": notif.get("severity"),
            },
        )
        return notif

    def mark_all_read(self, *, user: dict[str, Any]) -> int:
        return self.notifications_repo.mark_all_read(user["user_id"])

    def resolve_machine_critical_notifications(self, machine_id: str, note: str) -> None:
        self.notifications_repo.resolve_incident_notifications(machine_id, note)
