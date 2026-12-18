"""Persistent maintenance request, inspection record, and exclusive technician recovery service."""

from __future__ import annotations

from typing import Any
import uuid

from fastapi import HTTPException, status

from backend.auth.permissions import is_machine_assigned_to_user, require_roles
from backend.database.models import (
    ALLOWED_MAINTENANCE_TRANSITIONS,
    MaintenancePriority,
    MaintenanceRequestSource,
    MaintenanceStatus,
    NotificationSeverity,
    UserRole,
    utc_now_iso,
)
from backend.database.repositories import (
    AssignmentRepository,
    MachineRepository,
    MaintenanceRepository,
    UserRepository,
)
from backend.services.audit_service import AuditService
from backend.services.notification_service import NotificationService
from simulation.cnc_machine import MachineState
from simulation.machine_manager import MachineManager


class MaintenanceService:
    """Orchestrates maintenance requests, inspection records, and technician-only recovery."""

    def __init__(
        self,
        *,
        maintenance_repo: MaintenanceRepository,
        machines_repo: MachineRepository,
        assignments_repo: AssignmentRepository,
        users_repo: UserRepository,
        machine_manager: MachineManager,
        notification_service: NotificationService,
        audit_service: AuditService,
        event_service_getter: Any,
    ) -> None:
        self.maintenance_repo = maintenance_repo
        self.machines_repo = machines_repo
        self.assignments_repo = assignments_repo
        self.users_repo = users_repo
        self.machine_manager = machine_manager
        self.notification_service = notification_service
        self.audit_service = audit_service
        self._get_event_service = event_service_getter

    def _validate_transition(self, current_status: str, target_status: MaintenanceStatus) -> None:
        cur = MaintenanceStatus(current_status)
        if target_status not in ALLOWED_MAINTENANCE_TRANSITIONS.get(cur, set()):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot transition maintenance request from {cur.value} to {target_status.value}.",
            )

    def create_or_update_ai_request(
        self,
        *,
        machine_id: str,
        incident_key: str,
        priority: str,
        issue_category: str,
        issue_description: str,
    ) -> tuple[dict[str, Any], bool]:
        """Create or deduplicate an open AI-generated maintenance request."""
        existing = self.maintenance_repo.find_open_by_incident_key(incident_key)
        if existing is not None:
            updated = self.maintenance_repo.bump_incident_occurrence(
                existing["request_id"],
                priority=priority if existing["priority"] != "CRITICAL" else None,
                issue_description=issue_description if existing["priority"] != "CRITICAL" else None,
            )
            return updated, False

        assignment = self.assignments_repo.get_active_for_machine(machine_id)
        tech_id = assignment.get("technician_id") if assignment else None
        initial_status = MaintenanceStatus.ASSIGNED.value if tech_id else MaintenanceStatus.OPEN.value

        created = self.maintenance_repo.create_request(
            machine_id=machine_id,
            incident_key=incident_key,
            request_source=MaintenanceRequestSource.AI_ALERT.value,
            reported_by=None,
            issue_category=issue_category,
            issue_description=issue_description,
            notes=None,
            priority=priority,
            status=initial_status,
            assigned_technician_id=tech_id,
            assigned_manager_id=None,
        )
        self.audit_service.record(
            acting_user_id=None,
            acting_username="AI_CONTROLLER",
            acting_role="SYSTEM",
            machine_id=machine_id,
            operation="MAINTENANCE_REQUEST_AI_CREATE",
            operation_result="SUCCESS",
            metadata={"request_id": created["request_id"], "priority": priority, "incident_key": incident_key},
        )
        return created, True

    async def create_user_request(
        self,
        *,
        actor: dict[str, Any],
        machine_id: str,
        issue_category: str,
        issue_description: str,
        notes: str | None = None,
        priority: str = MaintenancePriority.MEDIUM.value,
    ) -> dict[str, Any]:
        """Worker/Manager/Technician reports an issue without automatically halting the machine."""
        machine = self.machines_repo.get(machine_id)
        if machine is None or machine.get("is_archived"):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Machine '{machine_id}' not found.")

        if actor["role"] == UserRole.WORKER.value:
            if not is_machine_assigned_to_user(actor, machine_id, self.assignments_repo):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Worker is not assigned to machine '{machine_id}'.",
                )
            source = MaintenanceRequestSource.WORKER_REPORT.value
        elif actor["role"] == UserRole.MANAGER.value:
            source = MaintenanceRequestSource.MANAGER_INITIATED.value
        else:
            if not is_machine_assigned_to_user(actor, machine_id, self.assignments_repo):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Technician is not assigned to machine '{machine_id}'.",
                )
            source = MaintenanceRequestSource.MANAGER_INITIATED.value

        req = self.maintenance_repo.create_request(
            machine_id=machine_id,
            incident_key=None,
            request_source=source,
            reported_by=actor["user_id"],
            issue_category=issue_category.strip(),
            issue_description=issue_description.strip(),
            notes=notes.strip() if notes else None,
            priority=priority.upper(),
            status=MaintenanceStatus.OPEN.value,
        )
        self.audit_service.record(
            acting_user_id=actor["user_id"],
            acting_username=actor["username"],
            acting_role=actor["role"],
            machine_id=machine_id,
            operation="MAINTENANCE_REQUEST_CREATE",
            operation_result="SUCCESS",
            metadata={"request_id": req["request_id"], "source": source, "priority": priority.upper()},
        )

        notifs = self.notification_service.dispatch_for_incident(
            event_id=str(uuid.uuid4()),
            event_type="worker_issue_reported" if source == MaintenanceRequestSource.WORKER_REPORT.value else "maintenance_request_created",
            severity=NotificationSeverity.HIGH.value if priority.upper() in ("HIGH", "CRITICAL") else NotificationSeverity.WARNING.value,
            machine_id=machine_id,
            maintenance_request_id=req["request_id"],
            title_by_role={
                "MANAGER": f"Issue Reported — {machine_id}",
                "WORKER": f"Issue Submitted — {machine_id}",
                "DEFAULT": f"Maintenance Request — {machine_id}",
            },
            message_by_role={
                "MANAGER": f"{actor['full_name']} ({actor['username']}) reported '{issue_category}' on {machine_id}: {issue_description}",
                "WORKER": f"Your issue report for {machine_id} ('{issue_category}') was logged for supervisor review.",
                "DEFAULT": f"Maintenance request logged for {machine_id}: {issue_description}",
            },
            metadata={"machine_id": machine_id, "request_id": req["request_id"], "priority": priority.upper()},
            include_workers=False,
            extra_user_ids={actor["user_id"]},
        )

        ev_svc = self._get_event_service()
        if ev_svc is not None:
            await ev_svc.publish_event(
                event_type="maintenance_request_created",
                machine_id=machine_id,
                severity=NotificationSeverity.WARNING.value,
                action_source=actor["role"],
                acting_user=actor,
                maintenance_request_id=req["request_id"],
                data=req,
                notifications=notifs,
            )
        return req

    def list_requests(
        self,
        *,
        actor: dict[str, Any],
        machine_id: str | None = None,
        status_filter: str | None = None,
    ) -> list[dict[str, Any]]:
        role = actor["role"]
        if role == UserRole.MANAGER.value:
            return self.maintenance_repo.list_requests(machine_id=machine_id, status=status_filter)
        if role == UserRole.TECHNICIAN.value:
            # Technicians see assigned tasks + requests for their assigned machines
            assigned_mids = set(self.assignments_repo.list_machine_ids_for_technician(actor["user_id"]))
            all_reqs = self.maintenance_repo.list_requests(machine_id=machine_id, status=status_filter)
            return [
                r
                for r in all_reqs
                if r.get("assigned_technician_id") == actor["user_id"] or r.get("machine_id") in assigned_mids
            ]
        # Worker: only requests on their assigned machines or reported by them
        worker_mids = set(self.assignments_repo.list_machine_ids_for_worker(actor["user_id"]))
        all_reqs = self.maintenance_repo.list_requests(machine_id=machine_id, status=status_filter)
        return [
            r
            for r in all_reqs
            if r.get("reported_by") == actor["user_id"] or r.get("machine_id") in worker_mids
        ]

    def get_request(self, *, actor: dict[str, Any], request_id: str) -> dict[str, Any]:
        req = self.maintenance_repo.get_request(request_id)
        if req is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Maintenance request not found.")
        role = actor["role"]
        if role == UserRole.MANAGER.value:
            return req
        if role == UserRole.TECHNICIAN.value:
            assigned_mids = set(self.assignments_repo.list_machine_ids_for_technician(actor["user_id"]))
            if req.get("assigned_technician_id") == actor["user_id"] or req.get("machine_id") in assigned_mids:
                return req
        if role == UserRole.WORKER.value:
            worker_mids = set(self.assignments_repo.list_machine_ids_for_worker(actor["user_id"]))
            if req.get("reported_by") == actor["user_id"] or req.get("machine_id") in worker_mids:
                return req
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to view this maintenance request.")

    def list_records(self, *, actor: dict[str, Any], machine_id: str | None = None) -> list[dict[str, Any]]:
        require_roles(actor, UserRole.MANAGER, UserRole.TECHNICIAN)
        return self.maintenance_repo.list_records(machine_id=machine_id)

    async def assign_technician(
        self,
        *,
        actor: dict[str, Any],
        request_id: str,
        technician_id: str,
        priority: str | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        require_roles(actor, UserRole.MANAGER)
        req = self.maintenance_repo.get_request(request_id)
        if req is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Maintenance request not found.")
        self._validate_transition(req["status"], MaintenanceStatus.ASSIGNED)

        tech = self.users_repo.get_by_id(technician_id, include_hash=False)
        if tech is None or not tech.get("is_active") or tech["role"] != UserRole.TECHNICIAN.value:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Assignee must be an active TECHNICIAN account.",
            )

        updated = self.maintenance_repo.update_request(
            request_id,
            status=MaintenanceStatus.ASSIGNED.value,
            priority=priority.upper() if priority else None,
            assigned_technician_id=technician_id,
            assigned_manager_id=actor["user_id"],
            notes=notes,
        )

        # Ensure active machine assignment links this technician while preserving any worker assignment
        cur_assign = self.assignments_repo.get_active_for_machine(req["machine_id"])
        self.assignments_repo.upsert_active_assignment(
            machine_id=req["machine_id"],
            worker_id=cur_assign.get("worker_id") if cur_assign else None,
            technician_id=technician_id,
            assigned_by=actor["user_id"],
        )

        self.audit_service.record(
            acting_user_id=actor["user_id"],
            acting_username=actor["username"],
            acting_role=actor["role"],
            machine_id=req["machine_id"],
            operation="MAINTENANCE_ASSIGN_TECHNICIAN",
            operation_result="SUCCESS",
            metadata={"request_id": request_id, "technician_id": technician_id, "priority": updated["priority"]},
        )

        notifs = self.notification_service.dispatch_for_incident(
            event_id=str(uuid.uuid4()),
            event_type="technician_assigned",
            severity=(
                NotificationSeverity.HIGH.value
                if updated["priority"] in ("HIGH", "CRITICAL")
                else NotificationSeverity.INFO.value
            ),
            machine_id=req["machine_id"],
            maintenance_request_id=request_id,
            specific_technician_id=technician_id,
            title_by_role={
                "TECHNICIAN": f"NEW MAINTENANCE ASSIGNMENT — {req['machine_id']}",
                "WORKER": f"Technician Assigned — {req['machine_id']}",
                "MANAGER": f"Technician Assigned — {req['machine_id']}",
            },
            message_by_role={
                "TECHNICIAN": (
                    f"Machine {req['machine_id']} | Priority: {updated['priority']} | "
                    f"Assigned by: {actor['full_name']} ({actor['username']})."
                ),
                "WORKER": f"Technician {tech['full_name']} has been assigned to inspect {req['machine_id']}.",
                "MANAGER": f"Assigned {tech['full_name']} to maintenance request on {req['machine_id']}.",
            },
            metadata={
                "machine_id": req["machine_id"],
                "request_id": request_id,
                "priority": updated["priority"],
                "assigned_by": actor["username"],
                "technician_id": technician_id,
            },
            extra_user_ids={req["reported_by"]} if req.get("reported_by") else None,
        )

        ev_svc = self._get_event_service()
        if ev_svc is not None:
            await ev_svc.publish_event(
                event_type="maintenance_assigned",
                machine_id=req["machine_id"],
                severity=NotificationSeverity.HIGH.value,
                action_source="MANAGER",
                acting_user=actor,
                maintenance_request_id=request_id,
                data=updated,
                notifications=notifs,
            )
        return updated

    async def accept_task(self, *, actor: dict[str, Any], request_id: str) -> dict[str, Any]:
        require_roles(actor, UserRole.TECHNICIAN)
        req = self.maintenance_repo.get_request(request_id)
        if req is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Maintenance request not found.")
        if req.get("assigned_technician_id") != actor["user_id"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only the assigned technician may accept this maintenance task.",
            )
        self._validate_transition(req["status"], MaintenanceStatus.ACCEPTED)
        updated = self.maintenance_repo.update_request(request_id, status=MaintenanceStatus.ACCEPTED.value)

        self.audit_service.record(
            acting_user_id=actor["user_id"],
            acting_username=actor["username"],
            acting_role=actor["role"],
            machine_id=req["machine_id"],
            operation="MAINTENANCE_ACCEPT",
            operation_result="SUCCESS",
            metadata={"request_id": request_id},
        )
        ev_svc = self._get_event_service()
        if ev_svc is not None:
            await ev_svc.publish_event(
                event_type="maintenance_accepted",
                machine_id=req["machine_id"],
                severity=NotificationSeverity.INFO.value,
                action_source="TECHNICIAN",
                acting_user=actor,
                maintenance_request_id=request_id,
                data=updated,
            )
        return updated

    async def start_maintenance(
        self,
        *,
        actor: dict[str, Any],
        request_id: str,
        build_machine_fn: Any,
    ) -> dict[str, Any]:
        require_roles(actor, UserRole.TECHNICIAN, UserRole.MANAGER)
        req = self.maintenance_repo.get_request(request_id)
        if req is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Maintenance request not found.")
        if actor["role"] == UserRole.TECHNICIAN.value and not is_machine_assigned_to_user(
            actor, req["machine_id"], self.assignments_repo
        ):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Technician is not assigned to this machine.")
        if req["status"] in (MaintenanceStatus.OPEN.value, MaintenanceStatus.ASSIGNED.value, MaintenanceStatus.ACCEPTED.value):
            self._validate_transition(req["status"], MaintenanceStatus.IN_PROGRESS)

        mid = req["machine_id"]
        machine_obj = self.machine_manager.get_machine(mid)
        prev_status = machine_obj.current_status.value
        if machine_obj.current_status in (MachineState.IDLE, MachineState.STOPPED):
            await self.machine_manager.enter_maintenance(mid)
        elif machine_obj.current_status != MachineState.MAINTENANCE:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Machine '{mid}' must be STOPPED or IDLE before entering MAINTENANCE (currently {machine_obj.current_status.value}).",
            )

        updated = self.maintenance_repo.update_request(request_id, status=MaintenanceStatus.IN_PROGRESS.value)
        machine_resp = build_machine_fn(self.machine_manager, mid).model_dump(by_alias=True)
        ev_svc = self._get_event_service()
        if ev_svc is not None:
            ev_svc.sync_machine_snapshot_to_db(self.machine_manager.get_machine_status(mid), machine_resp["scenario"])

        self.audit_service.record(
            acting_user_id=actor["user_id"],
            acting_username=actor["username"],
            acting_role=actor["role"],
            machine_id=mid,
            operation="MAINTENANCE_START",
            operation_result="SUCCESS",
            metadata={"request_id": request_id},
        )
        notifs = self.notification_service.dispatch_for_incident(
            event_id=str(uuid.uuid4()),
            event_type="maintenance_started",
            severity=NotificationSeverity.INFO.value,
            machine_id=mid,
            maintenance_request_id=request_id,
            title_by_role={
                "WORKER": f"Maintenance In Progress — {mid}",
                "DEFAULT": f"Maintenance Started — {mid}",
            },
            message_by_role={
                "WORKER": f"Maintenance is now in progress on {mid}.",
                "DEFAULT": f"{actor['full_name']} began maintenance on {mid}.",
            },
            metadata={"machine_id": mid, "request_id": request_id},
        )
        if ev_svc is not None:
            await ev_svc.publish_event(
                event_type="machine_state_change",
                machine_id=mid,
                severity=NotificationSeverity.INFO.value,
                previous_state=prev_status,
                new_state=MachineState.MAINTENANCE.value,
                action_source=actor["role"],
                acting_user=actor,
                maintenance_request_id=request_id,
                data=machine_resp,
                notifications=notifs,
            )
        return updated

    async def record_activity(
        self,
        *,
        actor: dict[str, Any],
        request_id: str,
        inspection_notes: str,
        diagnosed_issue: str,
        maintenance_performed: str,
        tool_replaced: bool,
        mechanical_repair: bool = False,
        cooling_serviced: bool = False,
        full_overhaul: bool = False,
        awaiting_recovery: bool = True,
    ) -> dict[str, Any]:
        require_roles(actor, UserRole.TECHNICIAN, UserRole.MANAGER)
        req = self.maintenance_repo.get_request(request_id)
        if req is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Maintenance request not found.")
        if actor["role"] == UserRole.TECHNICIAN.value and not is_machine_assigned_to_user(
            actor, req["machine_id"], self.assignments_repo
        ):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Technician is not assigned to this machine.")
        if req["status"] in (MaintenanceStatus.COMPLETED.value, MaintenanceStatus.CANCELLED.value):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cannot record activity on a closed request.")

        record = self.maintenance_repo.create_record(
            maintenance_request_id=request_id,
            machine_id=req["machine_id"],
            technician_id=actor["user_id"],
            inspection_notes=inspection_notes.strip(),
            diagnosed_issue=diagnosed_issue.strip(),
            maintenance_performed=maintenance_performed.strip(),
            tool_replaced=tool_replaced or full_overhaul,
            mechanical_repair=mechanical_repair or full_overhaul,
            cooling_serviced=cooling_serviced or full_overhaul,
            full_overhaul=full_overhaul,
            recovery_decision="PENDING",
        )
        next_status = (
            MaintenanceStatus.AWAITING_RECOVERY.value
            if awaiting_recovery
            else MaintenanceStatus.IN_PROGRESS.value
        )
        updated_req = self.maintenance_repo.update_request(request_id, status=next_status)

        self.audit_service.record(
            acting_user_id=actor["user_id"],
            acting_username=actor["username"],
            acting_role=actor["role"],
            machine_id=req["machine_id"],
            operation="MAINTENANCE_INSPECTION_RECORDED",
            operation_result="SUCCESS",
            metadata={
                "request_id": request_id,
                "record_id": record["record_id"],
                "tool_replaced": tool_replaced,
            },
        )
        ev_svc = self._get_event_service()
        if ev_svc is not None:
            await ev_svc.publish_event(
                event_type="maintenance_progress",
                machine_id=req["machine_id"],
                severity=NotificationSeverity.INFO.value,
                action_source=actor["role"],
                acting_user=actor,
                maintenance_request_id=request_id,
                data={"request": updated_req, "record": record},
            )
        return {"request": updated_req, "record": record}

    async def complete_non_recovery_request(
        self,
        *,
        actor: dict[str, Any],
        request_id: str,
        notes: str | None = None,
    ) -> dict[str, Any]:
        require_roles(actor, UserRole.TECHNICIAN, UserRole.MANAGER)
        req = self.maintenance_repo.get_request(request_id)
        if req is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Maintenance request not found.")
        if actor["role"] == UserRole.TECHNICIAN.value and not is_machine_assigned_to_user(
            actor, req["machine_id"], self.assignments_repo
        ):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Technician is not assigned to this machine.")

        machine = self.machine_manager.get_machine(req["machine_id"])
        if machine.emergency_lockout or machine.current_status == MachineState.MAINTENANCE:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Machine requires authorized technician recovery before this request can be completed.",
            )
        self._validate_transition(req["status"], MaintenanceStatus.COMPLETED)
        updated = self.maintenance_repo.update_request(
            request_id,
            status=MaintenanceStatus.COMPLETED.value,
            notes=notes,
            completed_at=utc_now_iso(),
        )
        self.audit_service.record(
            acting_user_id=actor["user_id"],
            acting_username=actor["username"],
            acting_role=actor["role"],
            machine_id=req["machine_id"],
            operation="MAINTENANCE_COMPLETE",
            operation_result="SUCCESS",
            metadata={"request_id": request_id},
        )
        ev_svc = self._get_event_service()
        if ev_svc is not None:
            await ev_svc.publish_event(
                event_type="maintenance_progress",
                machine_id=req["machine_id"],
                severity=NotificationSeverity.SUCCESS.value,
                action_source=actor["role"],
                acting_user=actor,
                maintenance_request_id=request_id,
                data={"request": updated},
            )
        return updated

    async def approve_recovery(
        self,
        *,
        actor: dict[str, Any],
        machine_id: str,
        request_id: str | None,
        notes: str | None,
        reset_tool_wear: bool | None,
        resolve_fault_scenario: bool = True,
        allow_unresolved_override: bool = False,
        confirm_recovery: bool,
        build_machine_fn: Any,
    ) -> dict[str, Any]:
        """Execute exclusive technician recovery with strict authorization and inspection prerequisites."""
        # 1) Exclusive technician role check (Managers strictly rejected and audited)
        if actor["role"] != UserRole.TECHNICIAN.value:
            self.audit_service.record(
                acting_user_id=actor["user_id"],
                acting_username=actor["username"],
                acting_role=actor["role"],
                machine_id=machine_id,
                operation="UNAUTHORIZED_RECOVERY_ATTEMPT",
                operation_result="DENIED",
                metadata={"reason": "role_not_technician"},
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only an authorized assigned technician may approve maintenance recovery.",
            )

        # 2) Assignment check
        if not is_machine_assigned_to_user(actor, machine_id, self.assignments_repo):
            self.audit_service.record(
                acting_user_id=actor["user_id"],
                acting_username=actor["username"],
                acting_role=actor["role"],
                machine_id=machine_id,
                operation="UNAUTHORIZED_RECOVERY_ATTEMPT",
                operation_result="DENIED",
                metadata={"reason": "technician_not_assigned"},
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Technician '{actor['username']}' is not assigned to machine '{machine_id}'.",
            )

        if not confirm_recovery:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Explicit recovery confirmation is required.",
            )

        # 3) Resolve maintenance request & verify required inspection record
        target_req: dict[str, Any] | None = None
        if request_id:
            target_req = self.maintenance_repo.get_request(request_id)
            if target_req is None or target_req["machine_id"] != machine_id:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Maintenance request not found for machine.")
        else:
            open_reqs = [
                r
                for r in self.maintenance_repo.list_requests(machine_id=machine_id, limit=25)
                if r["status"] not in (MaintenanceStatus.COMPLETED.value, MaintenanceStatus.CANCELLED.value)
            ]
            target_req = open_reqs[0] if open_reqs else None

        existing_records = (
            self.maintenance_repo.list_records(maintenance_request_id=target_req["request_id"], limit=5)
            if target_req
            else self.maintenance_repo.list_records(machine_id=machine_id, limit=5)
        )
        if not existing_records:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "A maintenance inspection record must be logged before recovery approval. "
                    "Record inspection notes, diagnosis, and maintenance performed first."
                ),
            )

        # 4) Execute authorized recovery on shared MachineManager (authenticated technician identity ONLY)
        machine_obj = self.machine_manager.get_machine(machine_id)
        prev_status = machine_obj.current_status.value
        prior_status_dict = self.machine_manager.get_machine_status(machine_id)
        prior_scenario = str(prior_status_dict.get("scenario", "normal"))
        prior_wear = float(machine_obj.tool_wear)
        prior_mech = float(getattr(machine_obj, "mechanical_degradation", 0.0))
        prior_therm = float(getattr(machine_obj, "thermal_degradation", 0.0))

        any_tool_replaced = any(bool(r.get("tool_replaced")) for r in existing_records)
        any_mech_repair = any(bool(r.get("mechanical_repair")) for r in existing_records)
        any_cooling_serviced = any(bool(r.get("cooling_serviced")) for r in existing_records)
        any_full_overhaul = any(bool(r.get("full_overhaul")) for r in existing_records)

        effective_reset_wear = (
            bool(reset_tool_wear)
            if reset_tool_wear is not None
            else (any_tool_replaced or any_full_overhaul)
        )
        effective_mech_repair = any_mech_repair or any_full_overhaul
        effective_cooling_repair = any_cooling_serviced or any_full_overhaul

        missing_repairs: list[str] = []
        if prior_wear >= 150.0 and not effective_reset_wear:
            missing_repairs.append(
                f"High tool wear ({prior_wear:.1f} min) requires Tool Replacement / Reset"
            )
        if prior_mech >= 0.40 and not effective_mech_repair:
            missing_repairs.append(
                f"Mechanical degradation ({prior_mech * 100:.0f}%) requires Mechanical Repair or Complete Overhaul"
            )
        if prior_therm >= 0.40 and not effective_cooling_repair:
            missing_repairs.append(
                f"Thermal/cooling degradation ({prior_therm * 100:.0f}%) requires Cooling System Servicing or Complete Overhaul"
            )
        if prior_scenario != "normal" and not resolve_fault_scenario:
            missing_repairs.append(
                f"Stress scenario '{prior_scenario}' remains active without resolution"
            )

        if missing_repairs and not allow_unresolved_override:
            self.audit_service.record(
                acting_user_id=actor["user_id"],
                acting_username=actor["username"],
                acting_role=actor["role"],
                machine_id=machine_id,
                operation="RECOVERY_REJECTED_UNRESOLVED_FAULT",
                operation_result="DENIED",
                metadata={"missing_repairs": missing_repairs},
            )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Cannot approve normal recovery while unresolved fault conditions remain: "
                    + "; ".join(missing_repairs)
                    + ". Log the required repair action(s) in an inspection record or enable tool wear reset before approving recovery."
                ),
            )

        unresolved_warnings = list(missing_repairs)

        await self.machine_manager.approve_recovery(
            machine_id,
            notes=notes,
            reset_tool_wear=effective_reset_wear,
            authorized_by=actor["username"],  # NEVER trust client-supplied authorized_by
            resolve_fault_scenario=resolve_fault_scenario,
            repair_mechanical=effective_mech_repair,
            repair_cooling=effective_cooling_repair,
            resolve_degradation=any_full_overhaul,
            cool_temperatures=(
                effective_cooling_repair
                or any_full_overhaul
                or (prior_scenario != "normal" and resolve_fault_scenario)
            ),
        )

        # 5) Persist DB safety state, maintenance record/request completion, and audit
        machine_resp = build_machine_fn(self.machine_manager, machine_id).model_dump(by_alias=True)
        ev_svc = self._get_event_service()
        if ev_svc is not None:
            ev_svc.sync_machine_snapshot_to_db(
                self.machine_manager.get_machine_status(machine_id), machine_resp["scenario"]
            )

        if target_req is not None:
            self.maintenance_repo.mark_latest_record_recovered(
                maintenance_request_id=target_req["request_id"],
                tool_wear_reset=effective_reset_wear,
                recovery_notes=notes,
            )
            self.maintenance_repo.update_request(
                target_req["request_id"],
                status=MaintenanceStatus.COMPLETED.value,
                notes=notes,
                completed_at=utc_now_iso(),
            )

        # Close any related open system/AI risk incidents from the same resolved fault cycle
        system_categories = {
            "AI_WARNING_RISK",
            "AI_CRITICAL_RISK",
            "AI_CRITICAL_SLOWDOWN",
            "AI_EMERGENCY_SHUTDOWN",
            "MANUAL_EMERGENCY_STOP",
            "PLANNED_MAINTENANCE",
        }
        for open_req in self.maintenance_repo.list_requests(machine_id=machine_id, limit=50):
            if open_req["status"] in (MaintenanceStatus.COMPLETED.value, MaintenanceStatus.CANCELLED.value):
                continue
            if target_req is not None and open_req["request_id"] == target_req["request_id"]:
                continue
            if (
                open_req.get("request_source") == MaintenanceRequestSource.AI_ALERT.value
                or open_req.get("issue_category") in system_categories
            ):
                self.maintenance_repo.update_request(
                    open_req["request_id"],
                    status=MaintenanceStatus.COMPLETED.value,
                    notes=f"Closed upon recovery approval by {actor['username']}",
                    completed_at=utc_now_iso(),
                )

        self.notification_service.resolve_machine_critical_notifications(
            machine_id,
            f"Resolved via recovery approval by {actor['username']}",
        )

        self.audit_service.record(
            acting_user_id=actor["user_id"],
            acting_username=actor["username"],
            acting_role=actor["role"],
            machine_id=machine_id,
            operation="RECOVERY_APPROVED",
            operation_result="SUCCESS",
            metadata={
                "request_id": target_req["request_id"] if target_req else None,
                "reset_tool_wear": effective_reset_wear,
                "resolve_fault_scenario": resolve_fault_scenario,
                "previous_scenario": prior_scenario,
                "new_scenario": machine_resp["scenario"],
                "unresolved_warnings": unresolved_warnings,
                "previous_state": prev_status,
                "new_state": machine_resp["current_status"],
            },
        )

        scenario_note = (
            f" Fault scenario '{prior_scenario}' restored to normal."
            if resolve_fault_scenario and prior_scenario != "normal"
            else ""
        )
        caution_note = f" Warning: {' '.join(unresolved_warnings)}" if unresolved_warnings else ""
        notif_severity = (
            NotificationSeverity.WARNING.value if unresolved_warnings else NotificationSeverity.SUCCESS.value
        )

        notifs = self.notification_service.dispatch_for_incident(
            event_id=str(uuid.uuid4()),
            event_type="recovery_approval",
            severity=notif_severity,
            machine_id=machine_id,
            maintenance_request_id=target_req["request_id"] if target_req else None,
            title_by_role={
                "WORKER": f"MACHINE READY — {machine_id}",
                "MANAGER": f"Recovery Approved — {machine_id}",
                "TECHNICIAN": f"Recovery Confirmed — {machine_id}",
            },
            message_by_role={
                "WORKER": (
                    f"Maintenance has been completed for {machine_id}. Recovery has been approved by "
                    f"authorized technician {actor['full_name']}. The machine is ready for manual start."
                    f"{caution_note}"
                ),
                "MANAGER": (
                    f"Technician {actor['full_name']} ({actor['username']}) approved recovery for {machine_id}. "
                    f"Machine returned to IDLE (manual start required).{scenario_note}{caution_note}"
                ),
                "TECHNICIAN": (
                    f"Recovery completed for {machine_id}. Lockout cleared and machine returned to IDLE."
                    f"{scenario_note}{caution_note}"
                ),
            },
            metadata={
                "machine_id": machine_id,
                "machine_status": machine_resp["current_status"],
                "emergency_lockout": False,
                "reset_tool_wear": effective_reset_wear,
                "resolve_fault_scenario": resolve_fault_scenario,
                "unresolved_warnings": unresolved_warnings,
                "approved_by": actor["username"],
                "maintenance_request_id": target_req["request_id"] if target_req else None,
            },
        )

        if ev_svc is not None:
            await ev_svc.publish_event(
                event_type="recovery_approval",
                machine_id=machine_id,
                severity=notif_severity,
                previous_state=prev_status,
                new_state=machine_resp["current_status"],
                action_source="TECHNICIAN",
                acting_user=actor,
                maintenance_request_id=target_req["request_id"] if target_req else None,
                data=machine_resp,
                notifications=notifs,
            )
        return machine_resp
