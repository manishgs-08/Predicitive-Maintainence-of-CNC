"""Machine-to-worker and machine-to-technician assignment service."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, status

from backend.database.models import UserRole
from backend.database.repositories import AssignmentRepository, MachineRepository, UserRepository
from backend.services.audit_service import AuditService


class AssignmentService:
    """Validates and persists machine assignments to workers and technicians."""

    def __init__(
        self,
        *,
        assignments_repo: AssignmentRepository,
        machines_repo: MachineRepository,
        users_repo: UserRepository,
        audit_service: AuditService,
    ) -> None:
        self.assignments_repo = assignments_repo
        self.machines_repo = machines_repo
        self.users_repo = users_repo
        self.audit_service = audit_service

    def _validate_assignee(self, user_id: str | None, expected_role: UserRole) -> dict[str, Any] | None:
        if user_id is None:
            return None
        user = self.users_repo.get_by_id(user_id, include_hash=False)
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Assigned user '{user_id}' not found.",
            )
        if not user.get("is_active", False):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Assigned user '{user['username']}' is disabled.",
            )
        if user["role"] != expected_role.value:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"User '{user['username']}' has role '{user['role']}', expected '{expected_role.value}'.",
            )
        return user

    def list_assignments(self, *, actor: dict[str, Any]) -> list[dict[str, Any]]:
        all_items = self.assignments_repo.list_active()
        role = actor["role"]
        if role == UserRole.MANAGER.value:
            return all_items
        if role == UserRole.WORKER.value:
            return [a for a in all_items if a.get("worker_id") == actor["user_id"]]
        if role == UserRole.TECHNICIAN.value:
            return [a for a in all_items if a.get("technician_id") == actor["user_id"]]
        return []

    def assign_machine(
        self,
        *,
        actor: dict[str, Any],
        machine_id: str,
        worker_id: str | None,
        technician_id: str | None,
    ) -> dict[str, Any]:
        machine = self.machines_repo.get(machine_id)
        if machine is None or machine.get("is_archived"):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Machine '{machine_id}' not found.",
            )

        self._validate_assignee(worker_id, UserRole.WORKER)
        self._validate_assignee(technician_id, UserRole.TECHNICIAN)

        record = self.assignments_repo.upsert_active_assignment(
            machine_id=machine_id,
            worker_id=worker_id,
            technician_id=technician_id,
            assigned_by=actor["user_id"],
        )
        # Enrich with usernames
        enriched = next(
            (item for item in self.assignments_repo.list_active() if item["assignment_id"] == record["assignment_id"]),
            record,
        )
        self.audit_service.record(
            acting_user_id=actor["user_id"],
            acting_username=actor["username"],
            acting_role=actor["role"],
            machine_id=machine_id,
            operation="MACHINE_ASSIGNMENT",
            operation_result="SUCCESS",
            metadata={"worker_id": worker_id, "technician_id": technician_id},
        )
        return enriched

    def update_assignment(
        self,
        *,
        actor: dict[str, Any],
        assignment_id: str,
        worker_id: str | None,
        technician_id: str | None,
    ) -> dict[str, Any]:
        existing = self.assignments_repo.get_by_id(assignment_id)
        if existing is None or not existing["is_active"]:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active assignment not found.")
        self._validate_assignee(worker_id, UserRole.WORKER)
        self._validate_assignee(technician_id, UserRole.TECHNICIAN)
        updated = self.assignments_repo.update_assignment(
            assignment_id,
            worker_id=worker_id,
            technician_id=technician_id,
            assigned_by=actor["user_id"],
        )
        enriched = next(
            (item for item in self.assignments_repo.list_active() if item["assignment_id"] == updated["assignment_id"]),
            updated,
        )
        self.audit_service.record(
            acting_user_id=actor["user_id"],
            acting_username=actor["username"],
            acting_role=actor["role"],
            machine_id=existing["machine_id"],
            operation="MACHINE_ASSIGNMENT_UPDATE",
            operation_result="SUCCESS",
            metadata={"worker_id": worker_id, "technician_id": technician_id},
        )
        return enriched

    def remove_assignment(self, *, actor: dict[str, Any], assignment_id: str) -> dict[str, Any]:
        try:
            removed = self.assignments_repo.deactivate_assignment(assignment_id)
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        self.audit_service.record(
            acting_user_id=actor["user_id"],
            acting_username=actor["username"],
            acting_role=actor["role"],
            machine_id=removed["machine_id"],
            operation="MACHINE_ASSIGNMENT_REMOVE",
            operation_result="SUCCESS",
            metadata={"assignment_id": assignment_id},
        )
        return removed
