"""Centralized event pipeline synchronizing MachineManager, SQLite, notifications, and WebSockets."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
from typing import Any
import uuid

from backend.database.models import NotificationSeverity
from backend.database.repositories import AssignmentRepository, MachineRepository
from backend.services.notification_service import NotificationService

logger = logging.getLogger(__name__)


class EventService:
    """Single authoritative incident and state-change dispatcher across all portals."""

    def __init__(
        self,
        *,
        machines_repo: MachineRepository,
        assignments_repo: AssignmentRepository,
        notification_service: NotificationService,
        maintenance_service_getter: Any,
        ws_manager_getter: Any,
    ) -> None:
        self.machines_repo = machines_repo
        self.assignments_repo = assignments_repo
        self.notification_service = notification_service
        self._get_maintenance_service = maintenance_service_getter
        self._get_ws_manager = ws_manager_getter
        self._state_versions: dict[str, int] = {}

    def next_state_version(self, machine_id: str) -> int:
        v = self._state_versions.get(machine_id, 0) + 1
        self._state_versions[machine_id] = v
        return v

    def sync_machine_snapshot_to_db(self, status_dict: dict[str, Any], scenario: str) -> None:
        mid = str(status_dict["machine_id"])
        existing = self.machines_repo.get(mid)
        if existing is None or existing.get("is_archived"):
            return
        self.machines_repo.sync_runtime_state(
            machine_id=mid,
            scenario=scenario,
            current_status=str(status_dict["current_status"]),
            emergency_lockout=bool(status_dict.get("emergency_lockout", False)),
            maintenance_required=bool(status_dict.get("maintenance_required", False)),
            tool_wear=float(status_dict.get("tool_wear", 0.0)),
            speed_factor=float(status_dict.get("speed_factor", 1.0)),
            last_maintenance_notes=status_dict.get("last_maintenance_notes"),
            mechanical_degradation=float(status_dict.get("mechanical_degradation", 0.0)),
            thermal_degradation=float(status_dict.get("thermal_degradation", 0.0)),
            wear_acceleration_factor=float(status_dict.get("wear_acceleration_factor", 1.0)),
            operating_time_seconds=float(status_dict.get("operating_time_seconds", 0.0)),
            tick_count=int(status_dict.get("tick_count", 0)),
            degradation_profile=str(status_dict.get("degradation_profile", "balanced")),
            degradation_rate_multiplier=float(status_dict.get("degradation_rate_multiplier", 1.0)),
            air_temperature=float(status_dict.get("air_temperature", 300.0)),
            process_temperature=float(status_dict.get("process_temperature", 300.0)),
            current_risk_level=str(status_dict.get("current_risk_level", "NORMAL")),
            failure_probability=status_dict.get("current_failure_probability"),
        )

    async def publish_event(
        self,
        *,
        event_type: str,
        machine_id: str | None,
        severity: str,
        previous_state: str | None = None,
        new_state: str | None = None,
        action_source: str = "SYSTEM",
        acting_user: dict[str, Any] | None = None,
        incident_id: str | None = None,
        maintenance_request_id: str | None = None,
        data: dict[str, Any] | None = None,
        notifications: list[dict[str, Any]] | None = None,
        extra_recipient_user_ids: set[str] | None = None,
    ) -> dict[str, Any]:
        event_id = str(uuid.uuid4())
        state_version = self.next_state_version(machine_id) if machine_id else None
        envelope = {
            "event_id": event_id,
            "event": event_type,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "machine_id": machine_id,
            "state_version": state_version,
            "incident_id": incident_id,
            "severity": severity,
            "previous_state": previous_state,
            "new_state": new_state,
            "action_source": action_source,
            "acting_user_id": acting_user["user_id"] if acting_user else None,
            "acting_username": acting_user["username"] if acting_user else None,
            "maintenance_request_id": maintenance_request_id,
            "data": data or {},
        }

        ws_mgr = self._get_ws_manager()
        if ws_mgr is not None:
            if (
                machine_id
                and isinstance(data, dict)
                and "current_status" in data
                and "tick_count" in data
                and hasattr(ws_mgr, "sync_observed_snapshot")
            ):
                ws_mgr.sync_observed_snapshot(machine_id, data)
            await ws_mgr.broadcast_authorized_event(
                envelope,
                extra_recipient_user_ids=extra_recipient_user_ids,
            )
            for notif in notifications or []:
                await ws_mgr.push_notification(notif)
        return envelope

    async def handle_autonomous_transition(
        self,
        *,
        machine_resp: dict[str, Any],
        prev_status: str | None,
        prev_risk: str | None,
        prev_lockout: bool,
        prev_err: str | None,
    ) -> None:
        """Process autonomous AI or simulation transitions from MachineManager."""
        mid = str(machine_resp["machine_id"])
        cur_status = str(machine_resp.get("current_status", "IDLE"))
        cur_risk = str(machine_resp.get("risk_level", "NORMAL"))
        cur_lockout = bool(machine_resp.get("emergency_lockout", False))
        prob = machine_resp.get("failure_probability")
        tick = machine_resp.get("tick_count", 0)
        cur_err = machine_resp.get("last_error")

        # Always keep persistent DB safety & degradation state synchronized
        readings = machine_resp.get("latest_sensor_readings") or {}
        deg = machine_resp.get("degradation_state") or {}
        self.machines_repo.sync_runtime_state(
            machine_id=mid,
            scenario=str(machine_resp.get("scenario", "normal")),
            current_status=cur_status,
            emergency_lockout=cur_lockout,
            maintenance_required=bool(machine_resp.get("maintenance_required", False)),
            tool_wear=float(readings.get("Tool wear [min]") or 0.0),
            speed_factor=float(machine_resp.get("speed_factor", 1.0)),
            last_maintenance_notes=machine_resp.get("last_maintenance_notes"),
            mechanical_degradation=float(deg.get("mechanical_degradation", 0.0)),
            thermal_degradation=float(deg.get("thermal_degradation", 0.0)),
            wear_acceleration_factor=float(deg.get("wear_acceleration_factor", 1.0)),
            operating_time_seconds=float(deg.get("operating_time_seconds", 0.0)),
            tick_count=int(tick or 0),
            degradation_profile=str(deg.get("degradation_profile", "balanced")),
            degradation_rate_multiplier=float(deg.get("degradation_rate_multiplier", 1.0)),
            air_temperature=float(readings.get("Air temperature [K]") or 300.0),
            process_temperature=float(readings.get("Process temperature [K]") or 300.0),
            current_risk_level=cur_risk,
            failure_probability=float(prob) if isinstance(prob, (int, float)) else None,
        )

        maint_svc = self._get_maintenance_service()

        # 1) Emergency shutdown & lockout
        if cur_lockout and not prev_lockout:
            existing_critical = [
                r
                for r in maint_svc.maintenance_repo.list_requests(machine_id=mid, limit=10)
                if r.get("priority") == "CRITICAL" and r.get("status") not in ("COMPLETED", "CANCELLED")
            ]
            if existing_critical:
                return

            post_recovery_relockout = False
            relock_causes: list[str] = []
            try:
                entry = maint_svc.machine_manager._get_entry(mid)
                baseline = getattr(entry.engine, "recovery_tick_baseline", None)
                if baseline is not None and (int(tick) - int(baseline)) <= 5:
                    post_recovery_relockout = True
            except Exception:
                pass
            active_scenario = str(machine_resp.get("scenario", "normal"))
            readings = machine_resp.get("latest_sensor_readings") or {}
            wear_val = float(readings.get("Tool wear [min]") or 0.0)
            if active_scenario != "normal":
                relock_causes.append(f"fault scenario '{active_scenario}' is still active")
            if wear_val >= 150.0:
                relock_causes.append(f"tool wear remains elevated ({wear_val:.1f} min)")
            cause_detail = (
                f" Underlying cause: {'; '.join(relock_causes)}."
                if relock_causes
                else ""
            )
            relock_prefix = (
                "Post-recovery re-lockout: machine entered emergency lockout again shortly after recovery approval. "
                if post_recovery_relockout
                else ""
            )

            incident_id = f"ai-emergency-{mid}"
            prob_str = f"{float(prob):.2f}%" if isinstance(prob, (int, float)) else "Unavailable"
            req, _created = maint_svc.create_or_update_ai_request(
                machine_id=mid,
                incident_key=incident_id,
                priority="CRITICAL",
                issue_category="AI_EMERGENCY_SHUTDOWN",
                issue_description=(
                    f"{relock_prefix}Autonomous AI emergency shutdown triggered on {mid} at tick #{tick} "
                    f"(failure probability {prob_str}).{cause_detail}"
                ),
            )
            event_id = str(uuid.uuid4())
            notifs = self.notification_service.dispatch_for_incident(
                event_id=event_id,
                event_type="emergency_shutdown",
                severity=NotificationSeverity.CRITICAL.value,
                machine_id=mid,
                incident_id=incident_id,
                maintenance_request_id=req["request_id"],
                dedup_prefix=f"emg:{req['request_id']}",
                title_by_role={
                    "WORKER": f"EMERGENCY — {mid}",
                    "MANAGER": f"EMERGENCY SHUTDOWN — {mid}",
                    "TECHNICIAN": f"EMERGENCY LOCKOUT — {mid}",
                },
                message_by_role={
                    "WORKER": (
                        f"{'Machine ' + mid + ' entered emergency lockout again after restart because an underlying fault condition remains unresolved. ' if post_recovery_relockout else f'Your machine {mid} has been automatically stopped due to a high failure risk. '}"
                        "Do not restart the machine. Wait for maintenance clearance."
                    ),
                    "MANAGER": (
                        f"{relock_prefix}Machine {mid} entered Emergency Lockout (Failure probability: {prob_str}).{cause_detail} "
                        "Maintenance intervention and technician assignment required."
                    ),
                    "TECHNICIAN": (
                        f"{relock_prefix}Machine {mid} entered Emergency Lockout (Failure probability: {prob_str}).{cause_detail} "
                        "Verify fault scenario, sensor conditions, and tool wear before approving recovery."
                    ),
                },
                metadata={
                    "machine_id": mid,
                    "machine_status": cur_status,
                    "emergency_lockout": True,
                    "failure_probability": prob,
                    "tick_count": tick,
                    "post_recovery_relockout": post_recovery_relockout,
                    "maintenance_request_id": req["request_id"],
                    "incident_resolved": False,
                },
            )
            await self.publish_event(
                event_type="emergency_shutdown",
                machine_id=mid,
                severity=NotificationSeverity.CRITICAL.value,
                previous_state=prev_status,
                new_state=cur_status,
                action_source="AI_CONTROLLER",
                incident_id=incident_id,
                maintenance_request_id=req["request_id"],
                data=machine_resp,
                notifications=notifs,
            )
            return

        # 2) AI automatic slowdown
        if cur_status == "SLOWED" and prev_status != "SLOWED" and machine_resp.get("ai_slowed"):
            incident_id = f"ai-critical-{mid}"
            req, _ = maint_svc.create_or_update_ai_request(
                machine_id=mid,
                incident_key=incident_id,
                priority="HIGH",
                issue_category="AI_CRITICAL_SLOWDOWN",
                issue_description=(
                    f"AI controller reduced speed on {mid} to {float(machine_resp.get('speed_factor', 0.5)):.0%} "
                    f"due to sustained critical failure risk ({prob}%)."
                ),
            )
            notifs = self.notification_service.dispatch_for_incident(
                event_id=str(uuid.uuid4()),
                event_type="ai_slowdown",
                severity=NotificationSeverity.HIGH.value,
                machine_id=mid,
                incident_id=incident_id,
                maintenance_request_id=req["request_id"],
                dedup_prefix=f"slow:{req['request_id']}:tick:{tick}",
                title_by_role={
                    "WORKER": f"Speed Reduced — {mid}",
                    "MANAGER": f"AI Automatic Slowdown — {mid}",
                    "TECHNICIAN": f"AI Automatic Slowdown — {mid}",
                },
                message_by_role={
                    "WORKER": "The AI system has reduced machine speed because of an increased failure risk.",
                    "MANAGER": f"Automatic slowdown activated for {mid}. Review machine condition.",
                    "TECHNICIAN": f"Automatic slowdown activated for {mid}. Review telemetry, prediction trends and diagnostics.",
                },
                metadata={
                    "machine_id": mid,
                    "machine_status": cur_status,
                    "failure_probability": prob,
                    "speed_factor": machine_resp.get("speed_factor"),
                    "maintenance_request_id": req["request_id"],
                },
            )
            await self.publish_event(
                event_type="machine_state_change",
                machine_id=mid,
                severity=NotificationSeverity.HIGH.value,
                previous_state=prev_status,
                new_state=cur_status,
                action_source="AI_CONTROLLER",
                incident_id=incident_id,
                maintenance_request_id=req["request_id"],
                data=machine_resp,
                notifications=notifs,
            )
            return

        # 3) Increasing risk / WARNING
        if cur_risk in ("WARNING", "CRITICAL") and cur_risk != prev_risk:
            incident_id = f"ai-warning-{mid}"
            req, _ = maint_svc.create_or_update_ai_request(
                machine_id=mid,
                incident_key=incident_id,
                priority="HIGH" if cur_risk == "CRITICAL" else "MEDIUM",
                issue_category=f"AI_{cur_risk}_RISK",
                issue_description=f"AI detected {cur_risk} failure risk on {mid} ({prob}%).",
            )
            notifs = self.notification_service.dispatch_for_incident(
                event_id=str(uuid.uuid4()),
                event_type="maintenance_warning",
                severity=NotificationSeverity.WARNING.value,
                machine_id=mid,
                incident_id=incident_id,
                maintenance_request_id=req["request_id"],
                dedup_prefix=f"warn:{mid}:{cur_risk}:{req['request_id']}",
                title_by_role={
                    "WORKER": f"Attention Required — {mid}",
                    "MANAGER": f"Increasing Failure Risk — {mid}",
                    "TECHNICIAN": f"Diagnostic Alert ({cur_risk}) — {mid}",
                },
                message_by_role={
                    "WORKER": f"Machine {mid} condition requires attention. Monitor operation and follow supervisor guidance.",
                    "MANAGER": f"Machine {mid} reached {cur_risk} risk ({prob}%). Maintenance request logged.",
                    "TECHNICIAN": f"Machine {mid} reached {cur_risk} risk ({prob}%). Review diagnostic indicators.",
                },
                metadata={
                    "machine_id": mid,
                    "risk_level": cur_risk,
                    "failure_probability": prob,
                    "maintenance_request_id": req["request_id"],
                },
            )
            await self.publish_event(
                event_type="maintenance_warning",
                machine_id=mid,
                severity=NotificationSeverity.WARNING.value,
                previous_state=prev_status,
                new_state=cur_status,
                action_source="AI_CONTROLLER",
                incident_id=incident_id,
                maintenance_request_id=req["request_id"],
                data=machine_resp,
                notifications=notifs,
            )

        # 4) Simulation error
        if cur_err and cur_err != prev_err:
            notifs = self.notification_service.dispatch_for_incident(
                event_id=str(uuid.uuid4()),
                event_type="simulation_error",
                severity=NotificationSeverity.HIGH.value,
                machine_id=mid,
                title_by_role={
                    "DEFAULT": f"Simulation Error — {mid}",
                },
                message_by_role={
                    "WORKER": f"Machine {mid} encountered an operational fault and stopped.",
                    "DEFAULT": f"Simulation error on {mid}: {cur_err}",
                },
                metadata={"machine_id": mid, "error": cur_err},
            )
            await self.publish_event(
                event_type="simulation_error",
                machine_id=mid,
                severity=NotificationSeverity.HIGH.value,
                previous_state=prev_status,
                new_state=cur_status,
                action_source="SIMULATION",
                data=machine_resp,
                notifications=notifs,
            )
