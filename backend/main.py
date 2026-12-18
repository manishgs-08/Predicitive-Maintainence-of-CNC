"""FastAPI application entrypoint, SQLite lifespan persistence, auth/RBAC, and WebSockets."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import logging
import os

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.auth.authentication import AuthError, AuthService
from backend.auth.permissions import is_machine_assigned_to_user
from backend.database.connection import DatabaseManager
from backend.database.initialization import bootstrap_demo_users, initialize_database
from backend.database.models import UserRole
from backend.database.repositories import (
    AssignmentRepository,
    AuditRepository,
    MachineRepository,
    MaintenanceRepository,
    NotificationRepository,
    SessionRepository,
    UserRepository,
)
from backend.routers.assignments import router as assignments_router
from backend.routers.auth import router as auth_router
from backend.routers.machines import router as machines_router
from backend.routers.maintenance import router as maintenance_router
from backend.routers.notifications import router as notifications_router
from backend.routers.predictions import router as predictions_router
from backend.routers.system import health_router, system_router
from backend.routers.users import router as users_router
from backend.schemas import ErrorResponse
from backend.services.assignment_service import AssignmentService
from backend.services.audit_service import AuditService
from backend.services.event_service import EventService
from backend.services.maintenance_service import MaintenanceService
from backend.services.notification_service import NotificationService
from backend.services.user_service import UserService
from backend.websocket_manager import WebSocketManager
from simulation.cnc_machine import InvalidStateTransitionError, MachineState
from simulation.machine_manager import (
    DuplicateMachineError,
    MachineManager,
    MachineNotFoundError,
)
from simulation.simulation_engine import _SHAP_EXECUTOR

logger = logging.getLogger(__name__)

_API_DESCRIPTION = """
Role-Based Industrial CNC Management & Digital Twin Backend for **AI-Driven CNC Predictive Maintenance with Explainable AI and Autonomous Control**.

### Safety & Prototype Notice
> **Prototype Disclaimer:** This service controls **simulated** CNC machines for local research/development using a single Uvicorn worker and SQLite persistence. It is **not** a certified industrial safety controller.
"""


def _warm_ml_resources() -> tuple[bool, bool]:
    import src.prediction  # noqa: F401
    from src.explainability import warm_up_explainer

    warm_up_explainer()
    return True, True


def _restore_persisted_machines(
    *,
    manager: MachineManager,
    machines_repo: MachineRepository,
    maintenance_repo: MaintenanceRepository,
    audit_service: AuditService,
) -> None:
    """Safely restore registered machines and unresolved lockouts on backend restart.

    Machines are never auto-restarted into RUNNING/SLOWED. Unresolved emergency lockouts
    remain STOPPED with emergency_lockout=True requiring technician recovery.
    """
    for row in machines_repo.list_active():
        mid = row["machine_id"]
        if mid in manager.list_machine_ids():
            continue
        try:
            manager.register_machine(
                machine_id=mid,
                machine_name=row["machine_name"],
                machine_type=row["machine_type"],
                scenario=row["scenario"],
                seed=row.get("seed"),
                tick_interval_seconds=float(row["tick_interval"]),
                max_history=int(row["max_history"]),
                ai_enabled=bool(row["ai_enabled"]),
                control_enabled=bool(row["control_enabled"]),
                shap_enabled=bool(row["shap_enabled"]),
                critical_confirm_ticks=int(row["critical_confirm_ticks"]),
                recovery_confirm_ticks=int(row["recovery_confirm_ticks"]),
                degradation_profile=str(row.get("degradation_profile") or "balanced"),
                degradation_rate_multiplier=float(row.get("degradation_rate_multiplier") or 1.0),
            )
            machine = manager.get_machine(mid)
            machine.tool_wear = float(row.get("tool_wear") or 0.0)
            machine.mechanical_degradation = round(max(0.0, min(1.0, float(row.get("mechanical_degradation") or 0.0))), 4)
            machine.thermal_degradation = round(max(0.0, min(1.0, float(row.get("thermal_degradation") or 0.0))), 4)
            machine.wear_acceleration_factor = round(max(1.0, min(3.0, float(row.get("wear_acceleration_factor") or 1.0))), 4)
            machine.operating_time_seconds = round(max(0.0, float(row.get("operating_time_seconds") or 0.0)), 2)
            machine.tick_count = int(row.get("tick_count") or 0)
            machine.air_temperature = float(row.get("air_temperature") or 300.0)
            machine.process_temperature = float(row.get("process_temperature") or 300.0)
            machine.last_maintenance_notes = row.get("last_maintenance_notes")
            persisted_status = str(row.get("current_status", "IDLE")).upper()
            persisted_lockout = bool(row.get("emergency_lockout", False))
            persisted_maint_req = bool(row.get("maintenance_required", False))
            persisted_risk = str(row.get("current_risk_level") or "NORMAL")
            if row.get("failure_probability") is not None:
                machine.current_failure_probability = float(row["failure_probability"])

            # Conservative safety check: if any open CRITICAL AI request exists, preserve lockout/blocked state
            open_critical = any(
                r.get("priority") == "CRITICAL" and r.get("status") not in ("COMPLETED", "CANCELLED")
                for r in maintenance_repo.list_requests(machine_id=mid, limit=25)
            )

            if persisted_lockout or (open_critical and persisted_status in ("STOPPED", "MAINTENANCE")):
                machine.current_status = (
                    MachineState.MAINTENANCE
                    if persisted_status == "MAINTENANCE"
                    else MachineState.STOPPED
                )
                machine.emergency_lockout = True
                machine.maintenance_required = True
                machine.current_risk_level = "EMERGENCY"
                machine.current_control_action = "EMERGENCY_STOP"
            elif persisted_status == "MAINTENANCE":
                machine.current_status = MachineState.MAINTENANCE
                machine.maintenance_required = True
                machine.current_risk_level = persisted_risk
                machine.current_control_action = "MAINTENANCE"
            else:
                # Never auto-restart RUNNING/SLOWED machines after backend restart
                machine.current_status = MachineState.IDLE
                machine.maintenance_required = persisted_maint_req
                machine.current_risk_level = persisted_risk
                machine.current_control_action = "IDLE"
                if persisted_status in ("RUNNING", "SLOWED"):
                    machines_repo.sync_runtime_state(
                        machine_id=mid,
                        scenario=row["scenario"],
                        current_status=MachineState.IDLE.value,
                        emergency_lockout=False,
                        maintenance_required=persisted_maint_req,
                        tool_wear=machine.tool_wear,
                        speed_factor=1.0,
                        last_maintenance_notes=machine.last_maintenance_notes,
                        mechanical_degradation=machine.mechanical_degradation,
                        thermal_degradation=machine.thermal_degradation,
                        wear_acceleration_factor=machine.wear_acceleration_factor,
                        operating_time_seconds=machine.operating_time_seconds,
                        tick_count=machine.tick_count,
                        degradation_profile=machine.degradation_profile,
                        degradation_rate_multiplier=machine.degradation_rate_multiplier,
                        air_temperature=machine.air_temperature,
                        process_temperature=machine.process_temperature,
                        current_risk_level=machine.current_risk_level,
                        failure_probability=machine.current_failure_probability,
                    )

            audit_service.record(
                acting_user_id=None,
                acting_username="SYSTEM_STARTUP",
                acting_role="SYSTEM",
                machine_id=mid,
                operation="MACHINE_RESTORE_ON_STARTUP",
                operation_result="SUCCESS",
                metadata={
                    "restored_status": machine.current_status.value,
                    "emergency_lockout": machine.emergency_lockout,
                },
            )
        except Exception:
            logger.exception("Failed restoring machine '%s' from SQLite", mid)


def _extract_ws_token(websocket: WebSocket) -> str | None:
    token = websocket.query_params.get("token")
    if token:
        return token.strip()
    auth_header = websocket.headers.get("authorization")
    if auth_header and auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return None


def _authenticate_websocket(websocket: WebSocket, auth_svc: AuthService) -> tuple[dict[str, Any], str]:
    ticket = websocket.query_params.get("ticket")
    if ticket:
        return auth_svc.authenticate_ws_ticket(ticket)
    raw_token = _extract_ws_token(websocket)
    return auth_svc.authenticate_token(raw_token), (raw_token or "")


def create_app(
    *,
    max_machines: int = 25,
    broadcast_interval_seconds: float = 0.15,
    warm_up_ml: bool = True,
    db_path: str | None = None,
    bootstrap_demo: bool | None = None,
    session_ttl_seconds: int = 28800,
) -> FastAPI:
    """Create and configure the FastAPI application with lifespan-managed state & SQLite."""

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        db_mgr = DatabaseManager(db_path)
        initialize_database(db_mgr)
        should_bootstrap = (
            bootstrap_demo
            if bootstrap_demo is not None
            else os.getenv("PBL5_BOOTSTRAP_DEMO", "0") == "1"
        )
        if should_bootstrap:
            bootstrap_demo_users(db_mgr)

        users_repo = UserRepository(db_mgr)
        sessions_repo = SessionRepository(db_mgr)
        machines_repo = MachineRepository(db_mgr)
        assignments_repo = AssignmentRepository(db_mgr)
        maintenance_repo = MaintenanceRepository(db_mgr)
        notifications_repo = NotificationRepository(db_mgr)
        audit_repo = AuditRepository(db_mgr)

        manager = MachineManager()
        audit_service = AuditService(audit_repo)
        auth_service = AuthService(
            users_repo=users_repo,
            sessions_repo=sessions_repo,
            audit_service=audit_service,
            session_ttl_seconds=session_ttl_seconds,
        )
        user_service = UserService(
            users_repo=users_repo,
            sessions_repo=sessions_repo,
            audit_service=audit_service,
        )
        assignment_service = AssignmentService(
            assignments_repo=assignments_repo,
            machines_repo=machines_repo,
            users_repo=users_repo,
            audit_service=audit_service,
        )
        notification_service = NotificationService(
            notifications_repo=notifications_repo,
            users_repo=users_repo,
            assignments_repo=assignments_repo,
            maintenance_repo=maintenance_repo,
            audit_service=audit_service,
        )
        event_service = EventService(
            machines_repo=machines_repo,
            assignments_repo=assignments_repo,
            notification_service=notification_service,
            maintenance_service_getter=lambda: app_instance.state.maintenance_service,
            ws_manager_getter=lambda: app_instance.state.websocket_manager,
        )
        maintenance_service = MaintenanceService(
            maintenance_repo=maintenance_repo,
            machines_repo=machines_repo,
            assignments_repo=assignments_repo,
            users_repo=users_repo,
            machine_manager=manager,
            notification_service=notification_service,
            audit_service=audit_service,
            event_service_getter=lambda: app_instance.state.event_service,
        )
        ws_manager = WebSocketManager(
            machine_manager=manager,
            assignments_repo=assignments_repo,
            notification_service=notification_service,
            event_service_getter=lambda: app_instance.state.event_service,
            auth_service_getter=lambda: app_instance.state.auth_service,
            broadcast_interval_seconds=broadcast_interval_seconds,
        )

        app_instance.state.db_manager = db_mgr
        app_instance.state.users_repo = users_repo
        app_instance.state.sessions_repo = sessions_repo
        app_instance.state.machines_repo = machines_repo
        app_instance.state.assignments_repo = assignments_repo
        app_instance.state.maintenance_repo = maintenance_repo
        app_instance.state.notifications_repo = notifications_repo
        app_instance.state.audit_repo = audit_repo
        app_instance.state.machine_manager = manager
        app_instance.state.websocket_manager = ws_manager
        app_instance.state.audit_service = audit_service
        app_instance.state.auth_service = auth_service
        app_instance.state.user_service = user_service
        app_instance.state.assignment_service = assignment_service
        app_instance.state.notification_service = notification_service
        app_instance.state.maintenance_service = maintenance_service
        app_instance.state.event_service = event_service
        app_instance.state.max_machines = max_machines
        app_instance.state.model_loaded = False
        app_instance.state.explainer_warmed = False

        _restore_persisted_machines(
            manager=manager,
            machines_repo=machines_repo,
            maintenance_repo=maintenance_repo,
            audit_service=audit_service,
        )

        ws_manager.start()

        warmup_task: asyncio.Task[None] | None = None
        if warm_up_ml:
            async def _run_warmup() -> None:
                try:
                    loop = asyncio.get_running_loop()
                    loaded, warmed = await loop.run_in_executor(
                        _SHAP_EXECUTOR, _warm_ml_resources
                    )
                    app_instance.state.model_loaded = loaded
                    app_instance.state.explainer_warmed = warmed
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("Background ML warmup failed")

            warmup_task = asyncio.create_task(_run_warmup(), name="ml-warmup")

        try:
            yield
        finally:
            if warmup_task is not None and not warmup_task.done():
                warmup_task.cancel()
                await asyncio.gather(warmup_task, return_exceptions=True)
            await ws_manager.shutdown()
            await manager.shutdown()
            for mid in manager.list_machine_ids():
                try:
                    entry = manager._get_entry(mid)
                    event_service.sync_machine_snapshot_to_db(
                        manager.get_machine_status(mid),
                        entry.engine.scenario.value,
                    )
                except Exception:
                    logger.exception("Failed flushing machine '%s' on shutdown", mid)
            db_mgr.close()

    application = FastAPI(
        title="CNC Predictive Maintenance Digital Twin API",
        description=_API_DESCRIPTION,
        version="2.0.0",
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )

    cors_env = os.getenv(
        "PBL5_CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000,http://127.0.0.1:3000,http://localhost:4173,http://127.0.0.1:4173",
    )
    cors_origins = [o.strip() for o in cors_env.split(",") if o.strip()]
    application.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    def _error_response(
        status_code: int, detail: str, error_code: str
    ) -> JSONResponse:
        body = ErrorResponse(
            detail=detail,
            error_code=error_code,
            timestamp=datetime.now(timezone.utc).isoformat(),
        )
        return JSONResponse(status_code=status_code, content=body.model_dump())

    @application.exception_handler(MachineNotFoundError)
    async def handle_not_found(
        _request: Request, exc: MachineNotFoundError
    ) -> JSONResponse:
        return _error_response(
            status.HTTP_404_NOT_FOUND, str(exc), "MACHINE_NOT_FOUND"
        )

    @application.exception_handler(DuplicateMachineError)
    async def handle_duplicate(
        _request: Request, exc: DuplicateMachineError
    ) -> JSONResponse:
        return _error_response(
            status.HTTP_409_CONFLICT, str(exc), "DUPLICATE_MACHINE"
        )

    @application.exception_handler(InvalidStateTransitionError)
    async def handle_invalid_transition(
        _request: Request, exc: InvalidStateTransitionError
    ) -> JSONResponse:
        return _error_response(
            status.HTTP_409_CONFLICT, str(exc), "INVALID_STATE_TRANSITION"
        )

    @application.exception_handler(ValueError)
    async def handle_value_error(_request: Request, exc: ValueError) -> JSONResponse:
        return _error_response(
            status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc), "VALIDATION_ERROR"
        )

    @application.exception_handler(Exception)
    async def handle_unexpected_error(
        _request: Request, _exc: Exception
    ) -> JSONResponse:
        logger.exception("Unhandled internal error in FastAPI request")
        return _error_response(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "An unexpected internal error occurred.",
            "INTERNAL_SERVER_ERROR",
        )

    application.include_router(health_router)
    application.include_router(auth_router)
    application.include_router(users_router)
    application.include_router(assignments_router)
    application.include_router(maintenance_router)
    application.include_router(notifications_router)
    application.include_router(system_router)
    application.include_router(machines_router)
    application.include_router(predictions_router)

    @application.websocket("/ws/machines")
    async def ws_fleet(websocket: WebSocket) -> None:
        auth_svc: AuthService = websocket.app.state.auth_service
        ws_manager: WebSocketManager = websocket.app.state.websocket_manager
        try:
            user, raw_token = _authenticate_websocket(websocket, auth_svc)
        except AuthError as exc:
            await websocket.close(code=4401, reason=exc.message[:120])
            return

        client = await ws_manager.connect(
            websocket, user=user, raw_token=raw_token, machine_id=None
        )
        try:
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            await ws_manager.disconnect(client)

    @application.websocket("/ws/machines/{machine_id}")
    async def ws_single_machine(websocket: WebSocket, machine_id: str) -> None:
        auth_svc: AuthService = websocket.app.state.auth_service
        manager: MachineManager = websocket.app.state.machine_manager
        ws_manager: WebSocketManager = websocket.app.state.websocket_manager
        assignments_repo: AssignmentRepository = websocket.app.state.assignments_repo

        try:
            user, raw_token = _authenticate_websocket(websocket, auth_svc)
        except AuthError as exc:
            await websocket.close(code=4401, reason=exc.message[:120])
            return

        try:
            manager.get_machine_status(machine_id)
        except MachineNotFoundError:
            await websocket.close(code=4404, reason="Machine not found")
            return

        if user["role"] == UserRole.WORKER.value and not is_machine_assigned_to_user(
            user, machine_id, assignments_repo
        ):
            await websocket.close(code=4403, reason="Forbidden for unassigned machine")
            return

        client = await ws_manager.connect(
            websocket, user=user, raw_token=raw_token, machine_id=machine_id
        )
        try:
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            await ws_manager.disconnect(client)

    return application


app = create_app()
