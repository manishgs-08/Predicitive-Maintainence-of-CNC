"""Backend-enforced Role-Based Access Control (RBAC) and anti-bypass policies."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, status

from backend.database.models import UserRole
from backend.database.repositories import AssignmentRepository


def require_roles(user: dict[str, Any], *allowed_roles: UserRole | str) -> None:
    """Enforce that the authenticated user holds one of the allowed roles."""
    allowed = {r.value if isinstance(r, UserRole) else str(r).upper() for r in allowed_roles}
    if str(user.get("role", "")).upper() not in allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Role '{user.get('role')}' is not authorized for this operation.",
        )


def get_authorized_machine_ids(
    user: dict[str, Any],
    assignments_repo: AssignmentRepository,
) -> set[str] | None:
    """Return set of authorized machine IDs for restricted roles, or None if fleet-wide access."""
    role = str(user.get("role", "")).upper()
    if role == UserRole.MANAGER.value:
        return None  # Fleet-wide access
    if role == UserRole.WORKER.value:
        return set(assignments_repo.list_machine_ids_for_worker(user["user_id"]))
    if role == UserRole.TECHNICIAN.value:
        return set(assignments_repo.list_machine_ids_for_technician(user["user_id"]))
    return set()


def is_machine_assigned_to_user(
    user: dict[str, Any],
    machine_id: str,
    assignments_repo: AssignmentRepository,
) -> bool:
    """Return True if user is explicitly assigned to machine_id (or holds an open tech task on it)."""
    role = str(user.get("role", "")).upper()
    if role == UserRole.WORKER.value:
        return machine_id in set(assignments_repo.list_machine_ids_for_worker(user["user_id"]))
    if role == UserRole.TECHNICIAN.value:
        return machine_id in set(assignments_repo.list_machine_ids_for_technician(user["user_id"]))
    return False


def ensure_machine_view_access(
    user: dict[str, Any],
    machine_id: str,
    assignments_repo: AssignmentRepository,
    *,
    technical_read: bool = False,
) -> None:
    """Enforce Section 10 read-access rules per role and assignment."""
    role = str(user.get("role", "")).upper()
    if role == UserRole.MANAGER.value:
        return
    if role == UserRole.TECHNICIAN.value:
        # Technicians can inspect fleet-wide diagnostics/telemetry/SHAP,
        # but control/maintenance operations require assignment.
        if technical_read:
            return
        if is_machine_assigned_to_user(user, machine_id, assignments_repo):
            return
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Technician is not assigned to machine '{machine_id}'.",
        )
    if role == UserRole.WORKER.value:
        if technical_read:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Workers do not have access to detailed telemetry history, SHAP, or prediction analytics.",
            )
        if is_machine_assigned_to_user(user, machine_id, assignments_repo):
            return
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Worker is not assigned to machine '{machine_id}'.",
        )
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unauthorized role.")


def ensure_machine_operation(
    user: dict[str, Any],
    operation: str,
    machine_id: str,
    assignments_repo: AssignmentRepository,
) -> None:
    """Enforce Section 10 operational permission matrix."""
    role = str(user.get("role", "")).upper()

    if operation in ("register", "remove", "scenario"):
        require_roles(user, UserRole.MANAGER)
        return

    if operation in ("start", "stop", "emergency_stop"):
        if role == UserRole.MANAGER.value:
            return
        if role in (UserRole.WORKER.value, UserRole.TECHNICIAN.value):
            if is_machine_assigned_to_user(user, machine_id, assignments_repo):
                return
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"{role.title()} is not assigned to machine '{machine_id}'.",
            )
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unauthorized.")

    if operation == "slow":
        if role == UserRole.MANAGER.value:
            return
        if role == UserRole.TECHNICIAN.value and is_machine_assigned_to_user(user, machine_id, assignments_repo):
            return
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Role '{role}' is not permitted to manually slow machine '{machine_id}'.",
        )

    if operation == "enter_maintenance":
        if role == UserRole.MANAGER.value:
            return
        if role == UserRole.TECHNICIAN.value and is_machine_assigned_to_user(user, machine_id, assignments_repo):
            return
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Role '{role}' is not permitted to place machine '{machine_id}' into maintenance.",
        )

    if operation == "recover":
        # Exclusive to assigned TECHNICIAN; Manager is strictly forbidden!
        if role != UserRole.TECHNICIAN.value:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only an authorized assigned technician may approve maintenance recovery and clear emergency lockout.",
            )
        if not is_machine_assigned_to_user(user, machine_id, assignments_repo):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Technician is not assigned to machine '{machine_id}'.",
            )
        return

    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Unknown operation '{operation}'.")
