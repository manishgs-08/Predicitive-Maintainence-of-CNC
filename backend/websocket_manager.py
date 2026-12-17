"""Bounded asynchronous WebSocket manager and fleet snapshot broadcaster."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
from typing import Any

from fastapi import WebSocket

from backend.dependencies import build_fleet_summary, build_machine_response
from simulation.machine_manager import MachineManager, MachineNotFoundError

logger = logging.getLogger(__name__)


@dataclass
class _ClientConnection:
    websocket: WebSocket
    machine_id: str | None  # None means fleet-wide (/ws/machines)
    queue: asyncio.Queue[dict[str, Any]] = field(
        default_factory=lambda: asyncio.Queue(maxsize=32)
    )
    sender_task: asyncio.Task[None] | None = None


class WebSocketManager:
    """Manages fleet and per-machine WebSocket clients with bounded backpressure."""

    def __init__(
        self,
        machine_manager: MachineManager,
        broadcast_interval_seconds: float = 0.15,
    ) -> None:
        self._machine_manager = machine_manager
        self._broadcast_interval_seconds = float(broadcast_interval_seconds)
        self._clients: dict[int, _ClientConnection] = {}
        self._broadcaster_task: asyncio.Task[None] | None = None
        self._running = False
        self._last_observed: dict[str, tuple[Any, ...]] = {}

    @property
    def client_count(self) -> int:
        return len(self._clients)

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
        sender_tasks = [
            c.sender_task for c in clients if c.sender_task is not None
        ]
        if sender_tasks:
            await asyncio.gather(*sender_tasks, return_exceptions=True)

    async def connect(
        self, websocket: WebSocket, machine_id: str | None = None
    ) -> _ClientConnection:
        """Accept a WebSocket connection, start its bounded sender, and send initial snapshot."""
        await websocket.accept()
        client = _ClientConnection(websocket=websocket, machine_id=machine_id)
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
        if client.machine_id is None:
            machines = [
                build_machine_response(self._machine_manager, mid).model_dump(by_alias=True)
                for mid in self._machine_manager.list_machine_ids()
            ]
            summary = build_fleet_summary(self._machine_manager).model_dump()
            payload = {
                "event": "initial_snapshot",
                "timestamp": ts,
                "machine_id": None,
                "data": {"machines": machines, "summary": summary},
            }
        else:
            machine_data = build_machine_response(
                self._machine_manager, client.machine_id
            ).model_dump(by_alias=True)
            payload = {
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
            # Disconnect failing/slow client without affecting other clients or simulation.
            self._clients.pop(id(client), None)
            try:
                await client.websocket.close(code=1011)
            except Exception:
                pass

    async def emit_event(
        self,
        event: str,
        machine_id: str | None,
        data: dict[str, Any],
    ) -> None:
        """Broadcast a structured event envelope to matching fleet/machine subscribers."""
        if not self._clients:
            return
        message = {
            "event": event,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "machine_id": machine_id,
            "data": data,
        }
        for client in list(self._clients.values()):
            if client.machine_id is None or client.machine_id == machine_id:
                self._enqueue_for_client(client, message)

    async def _broadcast_loop(self) -> None:
        """Periodically inspect in-memory machine state and emit delta events."""
        try:
            while self._running:
                await asyncio.sleep(self._broadcast_interval_seconds)
                await self._poll_and_emit_deltas()
        except asyncio.CancelledError:
            raise

    async def _poll_and_emit_deltas(self) -> None:
        if not self._clients:
            return
        active_ids = set(self._machine_manager.list_machine_ids())
        for stale_id in list(self._last_observed.keys()):
            if stale_id not in active_ids:
                self._last_observed.pop(stale_id, None)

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

            if resp.emergency_lockout and not prev_lockout:
                await self.emit_event("emergency_shutdown", mid, payload)
            elif resp.current_status.value != prev_status:
                await self.emit_event("machine_state_change", mid, payload)

            if resp.risk_level in ("WARNING", "CRITICAL") and resp.risk_level != prev_risk:
                await self.emit_event("maintenance_warning", mid, payload)

            if resp.last_error and resp.last_error != prev_err:
                await self.emit_event("simulation_error", mid, payload)

            if resp.tick_count != prev_tick:
                await self.emit_event("telemetry_update", mid, payload)

            if resp.latest_prediction_tick != prev_pred_tick:
                await self.emit_event("prediction_update", mid, payload)

            if (
                resp.latest_explanation_tick != prev_expl_tick
                or (resp.shap_explanation_status == "error" and prev_shap_status != "error")
            ):
                await self.emit_event("shap_explanation_update", mid, payload)
