"""FastAPI application entrypoint, lifespan management, exception handlers, and WebSockets."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import logging

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect, status
from fastapi.responses import JSONResponse

from backend.routers.machines import router as machines_router
from backend.routers.predictions import router as predictions_router
from backend.routers.system import health_router, system_router
from backend.schemas import ErrorResponse
from backend.websocket_manager import WebSocketManager
from simulation.cnc_machine import InvalidStateTransitionError
from simulation.machine_manager import (
    DuplicateMachineError,
    MachineManager,
    MachineNotFoundError,
)
from simulation.simulation_engine import _SHAP_EXECUTOR

logger = logging.getLogger(__name__)

_API_DESCRIPTION = """
Software Digital Twin Backend for **AI-Driven CNC Predictive Maintenance with Explainable AI and Autonomous Control**.

### Key Capabilities
- **Multi-Machine Digital Twin:** Independent concurrent CNC machine simulations calibrated to the AI4I 2020 dataset.
- **XGBoost + TreeSHAP:** Real-time failure probability predictions with asynchronous, non-blocking SHAP feature explanations in log-odds (margin) space.
- **Autonomous Closed-Loop Control:** Threshold-based risk evaluation (`NORMAL` <20%, `WARNING` 20–<50%, `CRITICAL` 50–<80%, `EMERGENCY` >=80%) with confirmation hysteresis and immediate emergency lockout.
- **Real-Time Streaming:** Bounded WebSocket fleet (`/ws/machines`) and per-machine (`/ws/machines/{machine_id}`) updates.

### Machine States
`IDLE` | `RUNNING` | `SLOWED` | `STOPPED` | `MAINTENANCE`

### Simulation Scenarios
`normal` | `increasing_tool_wear` | `high_torque` | `temperature_stress` | `combined_stress`

### Safety & Prototype Notice
> **Prototype Disclaimer:** This service controls **simulated** CNC machines for local research/development using in-memory state and a single Uvicorn worker. It is **not** a certified industrial safety controller and does not implement production authentication.
"""


def _warm_ml_resources() -> tuple[bool, bool]:
    import src.prediction  # noqa: F401
    from src.explainability import warm_up_explainer

    warm_up_explainer()
    return True, True


def create_app(
    *,
    max_machines: int = 25,
    broadcast_interval_seconds: float = 0.15,
    warm_up_ml: bool = True,
) -> FastAPI:
    """Create and configure the FastAPI application with lifespan-managed state."""

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        manager = MachineManager()
        ws_manager = WebSocketManager(
            machine_manager=manager,
            broadcast_interval_seconds=broadcast_interval_seconds,
        )
        app_instance.state.machine_manager = manager
        app_instance.state.websocket_manager = ws_manager
        app_instance.state.max_machines = max_machines
        app_instance.state.model_loaded = False
        app_instance.state.explainer_warmed = False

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

    application = FastAPI(
        title="CNC Predictive Maintenance Digital Twin API",
        description=_API_DESCRIPTION,
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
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
    application.include_router(system_router)
    application.include_router(machines_router)
    application.include_router(predictions_router)

    @application.websocket("/ws/machines")
    async def ws_fleet(websocket: WebSocket) -> None:
        ws_manager: WebSocketManager = websocket.app.state.websocket_manager
        client = await ws_manager.connect(websocket, machine_id=None)
        try:
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            await ws_manager.disconnect(client)

    @application.websocket("/ws/machines/{machine_id}")
    async def ws_single_machine(websocket: WebSocket, machine_id: str) -> None:
        manager: MachineManager = websocket.app.state.machine_manager
        ws_manager: WebSocketManager = websocket.app.state.websocket_manager
        try:
            manager.get_machine_status(machine_id)
        except MachineNotFoundError:
            await websocket.close(code=4404, reason="Machine not found")
            return

        client = await ws_manager.connect(websocket, machine_id=machine_id)
        try:
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            await ws_manager.disconnect(client)

    return application


app = create_app()
