"""Persistent session authentication service and FastAPI user dependencies."""

from __future__ import annotations

from typing import Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.auth.security import (
    LoginRateLimiter,
    WebSocketTicketStore,
    compute_session_expiry,
    generate_session_token,
    hash_token,
    is_expired,
    verify_password,
)
from backend.database.repositories import SessionRepository, UserRepository
from backend.services.audit_service import AuditService

_BEARER_SCHEME = HTTPBearer(auto_error=False)


class AuthError(Exception):
    """Raised on login/session validation failures."""

    def __init__(self, message: str, *, status_code: int = 401, error_code: str = "UNAUTHORIZED") -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_code = error_code


class AuthService:
    """Handles login validation, session lifecycle, rate limiting, and token verification."""

    def __init__(
        self,
        *,
        users_repo: UserRepository,
        sessions_repo: SessionRepository,
        audit_service: AuditService,
        session_ttl_seconds: int = 28800,
        rate_limiter: LoginRateLimiter | None = None,
    ) -> None:
        self.users_repo = users_repo
        self.sessions_repo = sessions_repo
        self.audit_service = audit_service
        self.session_ttl_seconds = max(60, int(session_ttl_seconds))
        self.rate_limiter = rate_limiter or LoginRateLimiter()
        self.ws_ticket_store = WebSocketTicketStore(ttl_seconds=30.0)

    def login(self, *, identifier: str, password: str, client_key: str = "local") -> dict[str, Any]:
        clean_id = (identifier or "").strip()
        rate_key = f"{client_key}:{clean_id.lower()}"
        allowed, retry_after = self.rate_limiter.check_allowed(rate_key)
        if not allowed:
            self.audit_service.record(
                acting_user_id=None,
                acting_username=clean_id or None,
                acting_role=None,
                machine_id=None,
                operation="AUTH_LOGIN",
                operation_result="DENIED",
                metadata={"reason": "rate_limited", "retry_after_seconds": retry_after},
            )
            raise AuthError(
                f"Too many failed login attempts. Try again in {retry_after} seconds.",
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                error_code="LOGIN_RATE_LIMITED",
            )

        user = self.users_repo.get_by_login(clean_id, include_hash=True)
        if user is None or not verify_password(password, user.get("password_hash", "")):
            self.rate_limiter.record_failure(rate_key)
            self.audit_service.record(
                acting_user_id=user["user_id"] if user else None,
                acting_username=clean_id or None,
                acting_role=user["role"] if user else None,
                machine_id=None,
                operation="AUTH_LOGIN",
                operation_result="FAILED",
                metadata={"reason": "invalid_credentials"},
            )
            raise AuthError(
                "Invalid username/email or password.",
                status_code=status.HTTP_401_UNAUTHORIZED,
                error_code="INVALID_CREDENTIALS",
            )

        if not user.get("is_active", False):
            self.audit_service.record(
                acting_user_id=user["user_id"],
                acting_username=user["username"],
                acting_role=user["role"],
                machine_id=None,
                operation="AUTH_LOGIN",
                operation_result="DENIED",
                metadata={"reason": "account_disabled"},
            )
            raise AuthError(
                "Account is disabled. Contact a plant manager.",
                status_code=status.HTTP_403_FORBIDDEN,
                error_code="ACCOUNT_DISABLED",
            )

        self.rate_limiter.reset(rate_key)
        raw_token, token_digest = generate_session_token()
        expires_at = compute_session_expiry(self.session_ttl_seconds)
        session = self.sessions_repo.create(
            token_hash=token_digest,
            user_id=user["user_id"],
            expires_at=expires_at,
        )

        safe_user = {k: v for k, v in user.items() if k != "password_hash"}
        self.audit_service.record(
            acting_user_id=safe_user["user_id"],
            acting_username=safe_user["username"],
            acting_role=safe_user["role"],
            machine_id=None,
            operation="AUTH_LOGIN",
            operation_result="SUCCESS",
            metadata={"session_id": session["session_id"]},
        )
        return {
            "access_token": raw_token,
            "token_type": "bearer",
            "expires_at": expires_at,
            "session_id": session["session_id"],
            "user": safe_user,
        }

    def authenticate_token(self, raw_token: str | None) -> dict[str, Any]:
        if not raw_token or not raw_token.strip():
            raise AuthError("Authentication required.", status_code=401, error_code="MISSING_TOKEN")

        token_digest = hash_token(raw_token.strip())
        session = self.sessions_repo.get_by_token_hash(token_digest)
        if session is None or session.get("revoked_at") is not None:
            raise AuthError("Invalid or revoked session token.", status_code=401, error_code="INVALID_SESSION")

        if is_expired(session["expires_at"]):
            self.sessions_repo.revoke_by_token_hash(token_digest)
            raise AuthError("Session expired. Please sign in again.", status_code=401, error_code="SESSION_EXPIRED")

        user = self.users_repo.get_by_id(session["user_id"], include_hash=False)
        if user is None:
            raise AuthError("User account not found.", status_code=401, error_code="INVALID_SESSION")
        if not user.get("is_active", False):
            raise AuthError("Account has been disabled.", status_code=403, error_code="ACCOUNT_DISABLED")

        self.sessions_repo.touch(session["session_id"])
        return {**user, "session_id": session["session_id"], "expires_at": session["expires_at"]}

    def issue_ws_ticket(self, raw_token: str) -> tuple[str, int]:
        """Validate session token and issue a short-lived single-use WebSocket handshake ticket."""
        self.authenticate_token(raw_token)
        return self.ws_ticket_store.issue(raw_token), int(self.ws_ticket_store.ttl_seconds)

    def authenticate_ws_ticket(self, ticket: str | None) -> tuple[dict[str, Any], str]:
        """Consume a single-use WS ticket and return (authenticated_user, raw_session_token)."""
        raw_token = self.ws_ticket_store.consume(ticket)
        if not raw_token:
            raise AuthError(
                "Invalid or expired WebSocket ticket.",
                status_code=status.HTTP_401_UNAUTHORIZED,
                error_code="INVALID_WS_TICKET",
            )
        user = self.authenticate_token(raw_token)
        return user, raw_token

    def logout(self, raw_token: str, user: dict[str, Any]) -> None:
        self.sessions_repo.revoke_by_token_hash(hash_token(raw_token.strip()))
        self.audit_service.record(
            acting_user_id=user["user_id"],
            acting_username=user["username"],
            acting_role=user["role"],
            machine_id=None,
            operation="AUTH_LOGOUT",
            operation_result="SUCCESS",
            metadata={"session_id": user.get("session_id")},
        )


def get_auth_service(request: Request) -> AuthService:
    return request.app.state.auth_service


def get_bearer_token(
    credentials: HTTPAuthorizationCredentials | None = Depends(_BEARER_SCHEME),
) -> str:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Authorization Bearer token.",
        )
    return credentials.credentials


def get_current_user(
    token: str = Depends(get_bearer_token),
    auth_service: AuthService = Depends(get_auth_service),
) -> dict[str, Any]:
    try:
        return auth_service.authenticate_token(token)
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
