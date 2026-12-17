"""User management service enforcing trusted role provisioning rules."""

from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import HTTPException, status

from backend.auth.security import hash_password
from backend.database.models import UserRole
from backend.database.repositories import SessionRepository, UserRepository
from backend.services.audit_service import AuditService


class UserService:
    """Manages operational user accounts without allowing manager privilege escalation."""

    def __init__(
        self,
        *,
        users_repo: UserRepository,
        sessions_repo: SessionRepository,
        audit_service: AuditService,
    ) -> None:
        self.users_repo = users_repo
        self.sessions_repo = sessions_repo
        self.audit_service = audit_service

    def list_users(self, *, role: str | None = None) -> list[dict[str, Any]]:
        return self.users_repo.list_users(role=role)

    def get_user(self, user_id: str) -> dict[str, Any]:
        user = self.users_repo.get_by_id(user_id, include_hash=False)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
        return user

    def create_operational_user(
        self,
        *,
        actor: dict[str, Any],
        full_name: str,
        username: str,
        email: str | None,
        password: str,
        role: str,
    ) -> dict[str, Any]:
        target_role = role.strip().upper()
        if target_role != UserRole.WORKER.value:
            self.audit_service.record(
                acting_user_id=actor["user_id"],
                acting_username=actor["username"],
                acting_role=actor["role"],
                machine_id=None,
                operation="USER_CREATE",
                operation_result="DENIED",
                metadata={"requested_username": username, "requested_role": target_role},
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "Managers may only create WORKER accounts through the API. "
                    "TECHNICIAN and MANAGER accounts must be provisioned via the trusted bootstrap mechanism "
                    "to prevent recovery-authority escalation."
                ),
            )

        try:
            created = self.users_repo.create(
                full_name=full_name,
                username=username,
                email=email,
                password_hash=hash_password(password),
                role=target_role,
                is_active=True,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Username or email already exists: {username}",
            ) from exc

        created.pop("password_hash", None)
        self.audit_service.record(
            acting_user_id=actor["user_id"],
            acting_username=actor["username"],
            acting_role=actor["role"],
            machine_id=None,
            operation="USER_CREATE",
            operation_result="SUCCESS",
            metadata={"target_user_id": created["user_id"], "target_role": target_role},
        )
        return created

    def update_operational_user(
        self,
        *,
        actor: dict[str, Any],
        target_user_id: str,
        full_name: str | None = None,
        email: str | None = None,
        is_active: bool | None = None,
        requested_role: str | None = None,
    ) -> dict[str, Any]:
        if requested_role is not None:
            self.audit_service.record(
                acting_user_id=actor["user_id"],
                acting_username=actor["username"],
                acting_role=actor["role"],
                machine_id=None,
                operation="USER_ROLE_CHANGE_ATTEMPT",
                operation_result="DENIED",
                metadata={"target_user_id": target_user_id, "requested_role": requested_role},
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Changing user roles via API is forbidden.",
            )

        existing = self.get_user(target_user_id)
        if existing["role"] == UserRole.MANAGER.value:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Manager accounts cannot be modified or deactivated through this endpoint.",
            )

        try:
            updated = self.users_repo.update_profile(
                target_user_id,
                full_name=full_name,
                email=email,
                is_active=is_active,
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Email already in use by another account.",
            ) from exc

        if is_active is False:
            self.sessions_repo.revoke_for_user(target_user_id)

        self.audit_service.record(
            acting_user_id=actor["user_id"],
            acting_username=actor["username"],
            acting_role=actor["role"],
            machine_id=None,
            operation="USER_UPDATE",
            operation_result="SUCCESS",
            metadata={
                "target_user_id": target_user_id,
                "is_active": updated["is_active"],
            },
        )
        return updated
