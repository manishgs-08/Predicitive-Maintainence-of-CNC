"""Authenticated, role-aware WebSocket manager with bounded queues and incident detection."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
from typing import Any
import uuid

from fastapi import WebSocket

from backend.auth.permissions import get_authorized_machine_ids
from backend.database.models import UserRole
from backend.database.repositories import AssignmentRepository
from backend.dependencies import build_fleet_summary, build_machine_response
from simulation.machine_manager import MachineManager, MachineNotFoundError

logger = logging.getLogger(__name__)


@dataclass
class _ClientConnection:
    websocket: WebSocket
    user_id: str
    username: str
    role: str
    raw_token: str | None = None
    machine_id: str | None = None  # None means fleet-wide (/ws/machines)
    queue: asyncio.Queue[dict[str, Any]] = field(
        default_factory=lambda: asyncio.Queue(maxsize=32)
    )
    sender_task: asyncio.Task[None] | None = None


class WebSocketManager:
    """Manages authenticated, role-scoped fleet/per-machine WebSocket clients."""

    def __init__(
        self,
        machine_manager: MachineManager,
        *,
        assignments_repo: AssignmentRepository | None = None,
        notification_service: Any = None,
        event_service_getter: Any = None,
        auth_service_getter: Any = None,
        broadcast_interval_seconds: float = 0.15,
    ) -> None:
        self._machine_manager = machine_manager
        self._assignments_repo = assignments_repo
        self._notification_service = notification_service
        self._get_event_service = event_service_getter
        self._get_auth_service = auth_service_getter
        self._broadcast_interval_seconds = float(broadcast_interval_seconds)
        self._clients: dict[int, _ClientConnection] = {}
        self._broadcaster_task: asyncio.Task[None] | None = None
        self._running = False
        self._last_observed: dict[str, tuple[Any, ...]] = {}

    @property
    def client_count(self) -> int:
        return len(self._clients)

    def sync_observed_snapshot(self, machine_id: str, data: dict[str, Any]) -> None:
        """Align _last_observed after manual REST actions without masking unprocessed AI risk transitions."""
        cur_status = data.get("current_status")
        if hasattr(cur_status, "value"):
            cur_status = cur_status.value
        cur_risk = str(data.get("risk_level", "NORMAL"))
        cur_lockout = bool(data.get("emergency_lockout", False))
        existing_prev = self._last_observed.get(machine_id)
        # Preserve prior risk level unless lockout/recovery cleared it, so _poll_and_emit_deltas
        # never misses a pending NORMAL -> WARNING/CRITICAL transition when user pauses quickly.
        preserved_risk = (
            cur_risk
            if (cur_lockout or cur_risk == "NORMAL")
            else (existing_prev[2] if existing_prev is not None else "NORMAL")
        )
        self._last_observed[machine_id] = (
            int(data.get("tick_count", 0)),
            str(cur_status or "IDLE"),
            preserved_risk,
            cur_lockout,
            data.get("latest_prediction_tick"),
            data.get("latest_explanation_tick"),
            str(data.get("shap_explanation_status", "unavailable")),
            data.get("last_error"),
            str(data.get("scenario", "normal")),
        )

    def start(self) -> None:
        """Start the shared bounded snapshot broadcaster loop."""
        if self._broadcaster_task is not None and not self._broadcaster_task.done():
            return
        self._running = True
        self._broadcaster_task = asyncio.create_task(
            self._broadcast_loop(), name="ws-fleet-broadcaster"
        )

    async def shutdown(self) -> None:
        """Stop broadcaster and close all active WebSocket connections cleanly."""
        self._running = False
        if self._broadcaster_task is not None and not self._broadcaster_task.done():
            self._broadcaster_task.cancel()
            await asyncio.gather(self._broadcaster_task, return_exceptions=True)
        self._broadcaster_task = None

        clients = list(self._clients.values())
        self._clients.clear()
        for client in clients:
            if client.sender_task is not None and not client.sender_task.done():
                client.sender_task.cancel()
            try:
                await client.websocket.close(code=1001, reason="Server shutting down")
            except Exception:
                pass
        sender_tasks = [c.sender_task for c in clients if c.sender_task is not None]
        if sender_tasks:
            await asyncio.gather(*sender_tasks, return_exceptions=True)

    def _client_can_access_machine(self, client: _ClientConnection, machine_id: str | None) -> bool:
        if machine_id is None:
            return True
        if client.role in (UserRole.MANAGER.value, UserRole.TECHNICIAN.value):
            return True
        if self._assignments_repo is None:
            return False
        allowed = self._assignments_repo.list_machine_ids_for_worker(client.user_id)
        return machine_id in set(allowed)

    def _authorized_machine_ids_for_client(self, client: _ClientConnection) -> set[str] | None:
        if client.role in (UserRole.MANAGER.value, UserRole.TECHNICIAN.value):
            return None
        if self._assignments_repo is None:
            return set()
        return get_authorized_machine_ids({"user_id": client.user_id, "role": client.role}, self._assignments_repo)

    async def connect(
        self,
        websocket: WebSocket,
        *,
        user: dict[str, Any],
        raw_token: str | None = None,
        machine_id: str | None = None,
    ) -> _ClientConnection:
        """Accept an authenticated WebSocket connection and send role-scoped initial snapshot."""
        await websocket.accept()
        client = _ClientConnection(
            websocket=websocket,
            user_id=str(user["user_id"]),
            username=str(user["username"]),
            role=str(user["role"]),
            raw_token=raw_token,
            machine_id=machine_id,
        )
        self._clients[id(client)] = client
        client.sender_task = asyncio.create_task(
            self._client_sender_loop(client),
            name=f"ws-sender-{machine_id or 'fleet'}-{id(client)}",
        )
        await self._send_initial_snapshot(client)
        return client

    async def disconnect(self, client: _ClientConnection) -> None:
        """Unregister and stop a single disconnected WebSocket client."""
        removed = self._clients.pop(id(client), None)
        if removed is None:
            return
        if removed.sender_task is not None and not removed.sender_task.done():
            removed.sender_task.cancel()
            await asyncio.gather(removed.sender_task, return_exceptions=True)

    async def _send_initial_snapshot(self, client: _ClientConnection) -> None:
        ts = datetime.now(timezone.utc).isoformat()
        unread_count = 0
        unack_notifs: list[dict[str, Any]] = []
        if self._notification_service is not None:
            u_stub = {"user_id": client.user_id, "role": client.role}
            unread_count = self._notification_service.unread_count(u_stub)
            unack_notifs = self._notification_service.list_for_user(
                u_stub, unacknowledged_only=True, limit=50
            )

        if client.machine_id is None:
            allowed_ids = self._authorized_machine_ids_for_client(client)
            mids = self._machine_manager.list_machine_ids()
            if allowed_ids is not None:
                mids = [mid for mid in mids if mid in allowed_ids]
            machines = [
                build_machine_response(self._machine_manager, mid).model_dump(by_alias=True)
                for mid in mids
            ]
            summary = build_fleet_summary(
                self._machine_manager, allowed_machine_ids=allowed_ids
            ).model_dump()
            payload = {
                "event_id": str(uuid.uuid4()),
                "event": "initial_snapshot",
                "timestamp": ts,
                "machine_id": None,
                "data": {
                    "machines": machines,
                    "summary": summary,
                    "unread_notifications": unread_count,
                    "unacknowledged_notifications": unack_notifs,
                },
            }
        else:
            machine_data = build_machine_response(
                self._machine_manager, client.machine_id
            ).model_dump(by_alias=True)
            payload = {
                "event_id": str(uuid.uuid4()),
                "event": "initial_snapshot",
                "timestamp": ts,
                "machine_id": client.machine_id,
                "data": machine_data,
            }
        self._enqueue_for_client(client, payload)

    def _enqueue_for_client(
        self, client: _ClientConnection, message: dict[str, Any]
    ) -> None:
        """Apply bounded-queue backpressure: drop oldest message when a client lags."""
        if client.queue.full():
            try:
                client.queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            client.queue.put_nowait(message)
        except asyncio.QueueFull:
            pass

    async def _client_sender_loop(self, client: _ClientConnection) -> None:
        try:
            while True:
                msg = await client.queue.get()
                await asyncio.wait_for(client.websocket.send_json(msg), timeout=2.0)
        except asyncio.CancelledError:
            raise
        except Exception:
            self._clients.pop(id(client), None)
            try:
                await client.websocket.close(code=1011)
            except Exception:
                pass

    async def broadcast_authorized_event(
        self,
        envelope: dict[str, Any],
        *,
        extra_recipient_user_ids: set[str] | None = None,
    ) -> None:
        """Send an authoritative event envelope only to authorized subscribers."""
        if not self._clients:
            return
        mid = envelope.get("machine_id")
        for client in list(self._clients.values()):
            if client.machine_id is not None and client.machine_id != mid:
                continue
            if mid is not None:
                allowed = self._client_can_access_machine(client, str(mid))
                if not allowed and not (
                    extra_recipient_user_ids and client.user_id in extra_recipient_user_ids
                ):
                    continue
            self._enqueue_for_client(client, envelope)

    async def push_notification(self, notification: dict[str, Any]) -> None:
        """Push a persistent notification exclusively to its recipient user."""
        if not self._clients:
            return
        recipient_id = notification.get("recipient_user_id")
        message = {
            "event_id": str(uuid.uuid4()),
            "event": "notification_created",
            "timestamp": notification.get("created_at") or datetime.now(timezone.utc).isoformat(),
            "machine_id": notification.get("machine_id"),
            "severity": notification.get("severity"),
            "data": notification,
        }
        for client in list(self._clients.values()):
            if client.user_id == recipient_id and client.machine_id is None:
                self._enqueue_for_client(client, message)

    async def emit_event(
        self,
        event: str,
        machine_id: str | None,
        data: dict[str, Any],
    ) -> None:
        """Backward-compatible wrapper enforcing role-scoped delivery."""
        envelope = {
            "event_id": str(uuid.uuid4()),
            "event": event,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "machine_id": machine_id,
            "data": data,
        }
        await self.broadcast_authorized_event(envelope)

    async def _validate_active_sessions(self) -> None:
        auth_svc = self._get_auth_service() if self._get_auth_service else None
        if auth_svc is None or not self._clients:
            return
        for client in list(self._clients.values()):
            if not client.raw_token:
                continue
            try:
                auth_svc.authenticate_token(client.raw_token)
            except Exception:
                self._clients.pop(id(client), None)
                try:
                    await client.websocket.close(code=4401, reason="Session expired or disabled")
                except Exception:
                    pass

    async def _broadcast_loop(self) -> None:
        """Periodically inspect in-memory machine state, persist AI transitions, and emit deltas."""
        tick_counter = 0
        try:
            while self._running:
                await asyncio.sleep(self._broadcast_interval_seconds)
                tick_counter += 1
                try:
                    if tick_counter % 20 == 0:
                        await self._validate_active_sessions()
                    await self._poll_and_emit_deltas()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("Error in WebSocket broadcaster loop")
        except asyncio.CancelledError:
            raise

    async def _poll_and_emit_deltas(self) -> None:
        active_ids = set(self._machine_manager.list_machine_ids())
        for stale_id in list(self._last_observed.keys()):
            if stale_id not in active_ids:
                self._last_observed.pop(stale_id, None)

        ev_svc = self._get_event_service() if self._get_event_service else None

        for mid in active_ids:
            try:
                resp = build_machine_response(self._machine_manager, mid)
            except MachineNotFoundError:
                continue
            except Exception:
                logger.exception("Error serializing WebSocket snapshot for %s", mid)
                continue

            sig = (
                resp.tick_count,
                resp.current_status.value,
                resp.risk_level,
                resp.emergency_lockout,
                resp.latest_prediction_tick,
                resp.latest_explanation_tick,
                resp.shap_explanation_status,
                resp.last_error,
                resp.scenario,
            )
            prev = self._last_observed.get(mid)
            if prev == sig:
                continue

            self._last_observed[mid] = sig
            payload = resp.model_dump(by_alias=True)

            if prev is None:
                if ev_svc is not None and (
                    resp.emergency_lockout
                    or (resp.current_status.value == "SLOWED" and resp.ai_slowed)
                    or resp.risk_level in ("WARNING", "CRITICAL")
                    or resp.last_error
                ):
                    await ev_svc.handle_autonomous_transition(
                        machine_resp=payload,
                        prev_status="IDLE",
                        prev_risk="NORMAL",
                        prev_lockout=False,
                        prev_err=None,
                    )
                await self.emit_event("machine_update", mid, payload)
                continue

            (
                prev_tick,
                prev_status,
                prev_risk,
                prev_lockout,
                prev_pred_tick,
                prev_expl_tick,
                prev_shap_status,
                prev_err,
                _prev_scen,
            ) = prev

            if ev_svc is not None and (
                (resp.emergency_lockout and not prev_lockout)
                or (resp.current_status.value == "SLOWED" and prev_status != "SLOWED" and resp.ai_slowed)
                or (resp.risk_level in ("WARNING", "CRITICAL") and resp.risk_level != prev_risk)
                or (resp.last_error and resp.last_error != prev_err)
            ):
                await ev_svc.handle_autonomous_transition(
                    machine_resp=payload,
                    prev_status=prev_status,
                    prev_risk=prev_risk,
                    prev_lockout=prev_lockout,
                    prev_err=prev_err,
                )
            elif ev_svc is not None and resp.tick_count != prev_tick:
                # Durably sync active degradation, tool wear & operating time on every tick boundary
                # so unexpected process termination never wipes long NORMAL runs.
                ev_svc.sync_machine_snapshot_to_db(
                    self._machine_manager.get_machine_status(mid),
                    resp.scenario,
                )

            if not self._clients:
                continue

            if resp.tick_count != prev_tick:
                await self.emit_event("telemetry_update", mid, payload)

            if resp.latest_prediction_tick != prev_pred_tick:
                await self.emit_event("prediction_update", mid, payload)

            if (
                resp.latest_explanation_tick != prev_expl_tick
                or (resp.shap_explanation_status == "error" and prev_shap_status != "error")
            ):
                await self.emit_event("shap_explanation_update", mid, payload)
