"""Persistent audit logging service using authenticated identities only."""

from __future__ import annotations

from typing import Any

from backend.database.repositories import AuditRepository


class AuditService:
    """Writes immutable-intent audit events to SQLite without ever storing secrets."""

    def __init__(self, audit_repo: AuditRepository) -> None:
        self.audit_repo = audit_repo

    def record(
        self,
        *,
        acting_user_id: str | None,
        acting_username: str | None,
        acting_role: str | None,
        machine_id: str | None,
        operation: str,
        operation_result: str,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        # Strip any accidental sensitive keys defensively
        clean_meta = {
            k: v
            for k, v in (metadata or {}).items()
            if not any(secret in k.lower() for secret in ("password", "token", "secret", "hash"))
        }
        return self.audit_repo.record(
            acting_user_id=acting_user_id,
            acting_username=acting_username,
            acting_role=acting_role,
            machine_id=machine_id,
            operation=operation,
            operation_result=operation_result,
            metadata=clean_meta,
        )

    def list_recent(
        self,
        *,
        machine_id: str | None = None,
        operation: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        return self.audit_repo.list_recent(machine_id=machine_id, operation=operation, limit=limit)
