"""SQLite repository layer providing parameterized CRUD and transactional operations."""

from __future__ import annotations

import json
import sqlite3
from typing import Any
import uuid

from backend.database.connection import DatabaseManager
from backend.database.models import utc_now_iso


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return dict(row)


def _rows_to_dicts(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(r) for r in rows]


class UserRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    @staticmethod
    def _normalize(row: dict[str, Any] | None) -> dict[str, Any] | None:
        if row is None:
            return None
        row["is_active"] = bool(row["is_active"])
        return row

    def create(
        self,
        *,
        user_id: str | None = None,
        full_name: str,
        username: str,
        email: str | None,
        password_hash: str,
        role: str,
        is_active: bool = True,
    ) -> dict[str, Any]:
        uid = user_id or str(uuid.uuid4())
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO users (user_id, full_name, username, email, password_hash, role, is_active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uid,
                    full_name.strip(),
                    username.strip(),
                    email.strip() if email else None,
                    password_hash,
                    role.upper(),
                    1 if is_active else 0,
                    now,
                    now,
                ),
            )
        user = self.get_by_id(uid, include_hash=True)
        assert user is not None
        return user

    def get_by_id(self, user_id: str, *, include_hash: bool = False) -> dict[str, Any] | None:
        with self.db.read_cursor() as cur:
            cur.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
            row = self._normalize(_row_to_dict(cur.fetchone()))
        if row and not include_hash:
            row.pop("password_hash", None)
        return row

    def get_by_login(self, identifier: str, *, include_hash: bool = False) -> dict[str, Any] | None:
        clean = identifier.strip()
        with self.db.read_cursor() as cur:
            cur.execute(
                "SELECT * FROM users WHERE username = ? OR email = ? LIMIT 1",
                (clean, clean),
            )
            row = self._normalize(_row_to_dict(cur.fetchone()))
        if row and not include_hash:
            row.pop("password_hash", None)
        return row

    def list_users(self, *, role: str | None = None, active_only: bool = False) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if role:
            clauses.append("role = ?")
            params.append(role.upper())
        if active_only:
            clauses.append("is_active = 1")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.db.read_cursor() as cur:
            cur.execute(f"SELECT * FROM users {where} ORDER BY role ASC, username ASC", tuple(params))
            rows = [self._normalize(r) for r in _rows_to_dicts(cur.fetchall())]
        result: list[dict[str, Any]] = []
        for r in rows:
            if r is not None:
                r.pop("password_hash", None)
                result.append(r)
        return result

    def update_profile(
        self,
        user_id: str,
        *,
        full_name: str | None = None,
        email: str | None = None,
        is_active: bool | None = None,
    ) -> dict[str, Any]:
        updates: list[str] = []
        params: list[Any] = []
        if full_name is not None:
            updates.append("full_name = ?")
            params.append(full_name.strip())
        if email is not None:
            updates.append("email = ?")
            params.append(email.strip() or None)
        if is_active is not None:
            updates.append("is_active = ?")
            params.append(1 if is_active else 0)
        if updates:
            updates.append("updated_at = ?")
            params.append(utc_now_iso())
            params.append(user_id)
            with self.db.transaction() as conn:
                conn.execute(f"UPDATE users SET {', '.join(updates)} WHERE user_id = ?", tuple(params))
        updated = self.get_by_id(user_id, include_hash=False)
        if updated is None:
            raise LookupError(f"User '{user_id}' not found.")
        return updated


class SessionRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def create(self, *, token_hash: str, user_id: str, expires_at: str) -> dict[str, Any]:
        sid = str(uuid.uuid4())
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO sessions (session_id, token_hash, user_id, created_at, expires_at, revoked_at, last_seen_at)
                VALUES (?, ?, ?, ?, ?, NULL, ?)
                """,
                (sid, token_hash, user_id, now, expires_at, now),
            )
        return {
            "session_id": sid,
            "user_id": user_id,
            "created_at": now,
            "expires_at": expires_at,
            "revoked_at": None,
            "last_seen_at": now,
        }

    def get_by_token_hash(self, token_hash: str) -> dict[str, Any] | None:
        with self.db.read_cursor() as cur:
            cur.execute("SELECT * FROM sessions WHERE token_hash = ? LIMIT 1", (token_hash,))
            return _row_to_dict(cur.fetchone())

    def touch(self, session_id: str) -> None:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE sessions SET last_seen_at = ? WHERE session_id = ? AND revoked_at IS NULL",
                (now, session_id),
            )

    def revoke_by_token_hash(self, token_hash: str) -> None:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
                (now, token_hash),
            )

    def revoke_for_user(self, user_id: str) -> None:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
                (now, user_id),
            )


class MachineRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    @staticmethod
    def _normalize(row: dict[str, Any] | None) -> dict[str, Any] | None:
        if row is None:
            return None
        for key in ("ai_enabled", "control_enabled", "shap_enabled", "emergency_lockout", "maintenance_required", "is_archived"):
            row[key] = bool(row[key])
        return row

    def upsert_machine(
        self,
        *,
        machine_id: str,
        machine_name: str,
        machine_type: str,
        scenario: str,
        tick_interval: float,
        seed: int | None,
        max_history: int,
        ai_enabled: bool,
        control_enabled: bool,
        shap_enabled: bool,
        critical_confirm_ticks: int,
        recovery_confirm_ticks: int,
        current_status: str = "IDLE",
        emergency_lockout: bool = False,
        maintenance_required: bool = False,
        tool_wear: float = 0.0,
        speed_factor: float = 1.0,
        mechanical_degradation: float = 0.0,
        thermal_degradation: float = 0.0,
        wear_acceleration_factor: float = 1.0,
        operating_time_seconds: float = 0.0,
        tick_count: int = 0,
        degradation_profile: str = "balanced",
        degradation_rate_multiplier: float = 1.0,
        air_temperature: float = 300.0,
        process_temperature: float = 300.0,
        current_risk_level: str = "NORMAL",
        failure_probability: float | None = None,
        last_maintenance_notes: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO machines (
                    machine_id, machine_name, machine_type, scenario, tick_interval, seed,
                    max_history, ai_enabled, control_enabled, shap_enabled,
                    critical_confirm_ticks, recovery_confirm_ticks, current_status,
                    emergency_lockout, maintenance_required, tool_wear, speed_factor,
                    mechanical_degradation, thermal_degradation, wear_acceleration_factor,
                    operating_time_seconds, tick_count, degradation_profile,
                    degradation_rate_multiplier, air_temperature, process_temperature,
                    current_risk_level, failure_probability,
                    last_maintenance_notes, is_archived, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                ON CONFLICT(machine_id) DO UPDATE SET
                    machine_name = excluded.machine_name,
                    machine_type = excluded.machine_type,
                    scenario = excluded.scenario,
                    tick_interval = excluded.tick_interval,
                    seed = excluded.seed,
                    max_history = excluded.max_history,
                    ai_enabled = excluded.ai_enabled,
                    control_enabled = excluded.control_enabled,
                    shap_enabled = excluded.shap_enabled,
                    critical_confirm_ticks = excluded.critical_confirm_ticks,
                    recovery_confirm_ticks = excluded.recovery_confirm_ticks,
                    current_status = excluded.current_status,
                    emergency_lockout = excluded.emergency_lockout,
                    maintenance_required = excluded.maintenance_required,
                    tool_wear = excluded.tool_wear,
                    speed_factor = excluded.speed_factor,
                    mechanical_degradation = excluded.mechanical_degradation,
                    thermal_degradation = excluded.thermal_degradation,
                    wear_acceleration_factor = excluded.wear_acceleration_factor,
                    operating_time_seconds = excluded.operating_time_seconds,
                    tick_count = excluded.tick_count,
                    degradation_profile = excluded.degradation_profile,
                    degradation_rate_multiplier = excluded.degradation_rate_multiplier,
                    air_temperature = excluded.air_temperature,
                    process_temperature = excluded.process_temperature,
                    current_risk_level = excluded.current_risk_level,
                    failure_probability = excluded.failure_probability,
                    last_maintenance_notes = excluded.last_maintenance_notes,
                    is_archived = 0,
                    updated_at = excluded.updated_at
                """,
                (
                    machine_id,
                    machine_name,
                    machine_type,
                    scenario,
                    float(tick_interval),
                    seed,
                    int(max_history),
                    1 if ai_enabled else 0,
                    1 if control_enabled else 0,
                    1 if shap_enabled else 0,
                    int(critical_confirm_ticks),
                    int(recovery_confirm_ticks),
                    current_status,
                    1 if emergency_lockout else 0,
                    1 if maintenance_required else 0,
                    float(tool_wear),
                    float(speed_factor),
                    float(mechanical_degradation),
                    float(thermal_degradation),
                    float(wear_acceleration_factor),
                    float(operating_time_seconds),
                    int(tick_count),
                    degradation_profile,
                    float(degradation_rate_multiplier),
                    float(air_temperature),
                    float(process_temperature),
                    current_risk_level,
                    float(failure_probability) if failure_probability is not None else None,
                    last_maintenance_notes,
                    now,
                    now,
                ),
            )
        rec = self.get(machine_id)
        assert rec is not None
        return rec

    def sync_runtime_state(
        self,
        *,
        machine_id: str,
        scenario: str,
        current_status: str,
        emergency_lockout: bool,
        maintenance_required: bool,
        tool_wear: float,
        speed_factor: float,
        last_maintenance_notes: str | None,
        mechanical_degradation: float = 0.0,
        thermal_degradation: float = 0.0,
        wear_acceleration_factor: float = 1.0,
        operating_time_seconds: float = 0.0,
        tick_count: int = 0,
        degradation_profile: str = "balanced",
        degradation_rate_multiplier: float = 1.0,
        air_temperature: float = 300.0,
        process_temperature: float = 300.0,
        current_risk_level: str = "NORMAL",
        failure_probability: float | None = None,
    ) -> None:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE machines
                SET scenario = ?, current_status = ?, emergency_lockout = ?,
                    maintenance_required = ?, tool_wear = ?, speed_factor = ?,
                    mechanical_degradation = ?, thermal_degradation = ?,
                    wear_acceleration_factor = ?, operating_time_seconds = ?,
                    tick_count = ?, degradation_profile = ?,
                    degradation_rate_multiplier = ?, air_temperature = ?,
                    process_temperature = ?, current_risk_level = ?,
                    failure_probability = ?, last_maintenance_notes = ?, updated_at = ?
                WHERE machine_id = ?
                """,
                (
                    scenario,
                    current_status,
                    1 if emergency_lockout else 0,
                    1 if maintenance_required else 0,
                    float(tool_wear),
                    float(speed_factor),
                    float(mechanical_degradation),
                    float(thermal_degradation),
                    float(wear_acceleration_factor),
                    float(operating_time_seconds),
                    int(tick_count),
                    degradation_profile,
                    float(degradation_rate_multiplier),
                    float(air_temperature),
                    float(process_temperature),
                    current_risk_level,
                    float(failure_probability) if failure_probability is not None else None,
                    last_maintenance_notes,
                    now,
                    machine_id,
                ),
            )

    def get(self, machine_id: str) -> dict[str, Any] | None:
        with self.db.read_cursor() as cur:
            cur.execute("SELECT * FROM machines WHERE machine_id = ? LIMIT 1", (machine_id,))
            return self._normalize(_row_to_dict(cur.fetchone()))

    def list_active(self) -> list[dict[str, Any]]:
        with self.db.read_cursor() as cur:
            cur.execute("SELECT * FROM machines WHERE is_archived = 0 ORDER BY machine_id ASC")
            return [
                r for r in (self._normalize(row) for row in _rows_to_dicts(cur.fetchall())) if r is not None
            ]

    def delete_or_archive(self, machine_id: str) -> None:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            # Archive rather than hard-delete when historical maintenance/notifications reference it,
            # while marking assignments inactive so machine_id is safely retired.
            conn.execute(
                "UPDATE machine_assignments SET is_active = 0, updated_at = ? WHERE machine_id = ? AND is_active = 1",
                (now, machine_id),
            )
            conn.execute(
                "UPDATE machines SET is_archived = 1, updated_at = ? WHERE machine_id = ?",
                (now, machine_id),
            )


class AssignmentRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    @staticmethod
    def _normalize(row: dict[str, Any] | None) -> dict[str, Any] | None:
        if row is None:
            return None
        row["is_active"] = bool(row["is_active"])
        return row

    def upsert_active_assignment(
        self,
        *,
        machine_id: str,
        worker_id: str | None,
        technician_id: str | None,
        assigned_by: str,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE machine_assignments SET is_active = 0, updated_at = ? WHERE machine_id = ? AND is_active = 1",
                (now, machine_id),
            )
            aid = str(uuid.uuid4())
            conn.execute(
                """
                INSERT INTO machine_assignments (
                    assignment_id, machine_id, worker_id, technician_id, assigned_by, assigned_at, updated_at, is_active
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (aid, machine_id, worker_id, technician_id, assigned_by, now, now),
            )
        rec = self.get_by_id(aid)
        assert rec is not None
        return rec

    def update_assignment(
        self,
        assignment_id: str,
        *,
        worker_id: str | None,
        technician_id: str | None,
        assigned_by: str,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE machine_assignments
                SET worker_id = ?, technician_id = ?, assigned_by = ?, updated_at = ?
                WHERE assignment_id = ? AND is_active = 1
                """,
                (worker_id, technician_id, assigned_by, now, assignment_id),
            )
            if cur.rowcount == 0:
                raise LookupError(f"Active assignment '{assignment_id}' not found.")
        rec = self.get_by_id(assignment_id)
        assert rec is not None
        return rec

    def deactivate_assignment(self, assignment_id: str) -> dict[str, Any]:
        now = utc_now_iso()
        existing = self.get_by_id(assignment_id)
        if existing is None or not existing["is_active"]:
            raise LookupError(f"Active assignment '{assignment_id}' not found.")
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE machine_assignments SET is_active = 0, updated_at = ? WHERE assignment_id = ?",
                (now, assignment_id),
            )
        rec = self.get_by_id(assignment_id)
        assert rec is not None
        return rec

    def get_by_id(self, assignment_id: str) -> dict[str, Any] | None:
        with self.db.read_cursor() as cur:
            cur.execute("SELECT * FROM machine_assignments WHERE assignment_id = ? LIMIT 1", (assignment_id,))
            return self._normalize(_row_to_dict(cur.fetchone()))

    def get_active_for_machine(self, machine_id: str) -> dict[str, Any] | None:
        with self.db.read_cursor() as cur:
            cur.execute(
                "SELECT * FROM machine_assignments WHERE machine_id = ? AND is_active = 1 LIMIT 1",
                (machine_id,),
            )
            return self._normalize(_row_to_dict(cur.fetchone()))

    def list_active(self) -> list[dict[str, Any]]:
        with self.db.read_cursor() as cur:
            cur.execute(
                """
                SELECT a.*,
                       w.username AS worker_username, w.full_name AS worker_name,
                       t.username AS technician_username, t.full_name AS technician_name
                FROM machine_assignments a
                LEFT JOIN users w ON w.user_id = a.worker_id
                LEFT JOIN users t ON t.user_id = a.technician_id
                WHERE a.is_active = 1
                ORDER BY a.machine_id ASC
                """
            )
            return [
                r for r in (self._normalize(row) for row in _rows_to_dicts(cur.fetchall())) if r is not None
            ]

    def list_machine_ids_for_worker(self, worker_id: str) -> list[str]:
        with self.db.read_cursor() as cur:
            cur.execute(
                """
                SELECT a.machine_id
                FROM machine_assignments a
                JOIN machines m ON m.machine_id = a.machine_id
                WHERE a.worker_id = ? AND a.is_active = 1 AND m.is_archived = 0
                ORDER BY a.machine_id ASC
                """,
                (worker_id,),
            )
            return [str(r["machine_id"]) for r in cur.fetchall()]

    def list_machine_ids_for_technician(self, technician_id: str) -> list[str]:
        with self.db.read_cursor() as cur:
            cur.execute(
                """
                SELECT DISTINCT m.machine_id
                FROM machines m
                LEFT JOIN machine_assignments a
                    ON a.machine_id = m.machine_id AND a.is_active = 1
                LEFT JOIN maintenance_requests mr
                    ON mr.machine_id = m.machine_id
                    AND mr.status NOT IN ('COMPLETED', 'CANCELLED')
                WHERE m.is_archived = 0
                  AND (a.technician_id = ? OR mr.assigned_technician_id = ?)
                ORDER BY m.machine_id ASC
                """,
                (technician_id, technician_id),
            )
            return [str(r["machine_id"]) for r in cur.fetchall()]


class MaintenanceRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    @staticmethod
    def _normalize_record(row: dict[str, Any] | None) -> dict[str, Any] | None:
        if row is None:
            return None
        row["tool_replaced"] = bool(row["tool_replaced"])
        row["tool_wear_reset"] = bool(row["tool_wear_reset"])
        row["mechanical_repair"] = bool(row.get("mechanical_repair", 0))
        row["cooling_serviced"] = bool(row.get("cooling_serviced", 0))
        row["full_overhaul"] = bool(row.get("full_overhaul", 0))
        return row

    def find_open_by_incident_key(self, incident_key: str) -> dict[str, Any] | None:
        with self.db.read_cursor() as cur:
            cur.execute(
                """
                SELECT * FROM maintenance_requests
                WHERE incident_key = ? AND status NOT IN ('COMPLETED', 'CANCELLED')
                ORDER BY created_at DESC LIMIT 1
                """,
                (incident_key,),
            )
            return _row_to_dict(cur.fetchone())

    def create_request(
        self,
        *,
        machine_id: str,
        incident_key: str | None,
        request_source: str,
        reported_by: str | None,
        issue_category: str,
        issue_description: str,
        notes: str | None,
        priority: str,
        status: str,
        assigned_technician_id: str | None = None,
        assigned_manager_id: str | None = None,
    ) -> dict[str, Any]:
        rid = str(uuid.uuid4())
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO maintenance_requests (
                    request_id, machine_id, incident_key, request_source, reported_by,
                    issue_category, issue_description, notes, priority, status,
                    assigned_technician_id, assigned_manager_id, occurrence_count,
                    created_at, updated_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, NULL)
                """,
                (
                    rid,
                    machine_id,
                    incident_key,
                    request_source,
                    reported_by,
                    issue_category,
                    issue_description,
                    notes,
                    priority,
                    status,
                    assigned_technician_id,
                    assigned_manager_id,
                    now,
                    now,
                ),
            )
        rec = self.get_request(rid)
        assert rec is not None
        return rec

    def bump_incident_occurrence(
        self,
        request_id: str,
        *,
        priority: str | None = None,
        issue_description: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            if priority and issue_description:
                conn.execute(
                    """
                    UPDATE maintenance_requests
                    SET occurrence_count = occurrence_count + 1,
                        priority = ?,
                        issue_description = ?,
                        updated_at = ?
                    WHERE request_id = ?
                    """,
                    (priority, issue_description, now, request_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE maintenance_requests
                    SET occurrence_count = occurrence_count + 1, updated_at = ?
                    WHERE request_id = ?
                    """,
                    (now, request_id),
                )
        rec = self.get_request(request_id)
        assert rec is not None
        return rec

    def get_request(self, request_id: str) -> dict[str, Any] | None:
        with self.db.read_cursor() as cur:
            cur.execute(
                """
                SELECT mr.*,
                       rep.username AS reported_by_username, rep.full_name AS reported_by_name,
                       tech.username AS assigned_technician_username, tech.full_name AS assigned_technician_name,
                       mgr.username AS assigned_manager_username, mgr.full_name AS assigned_manager_name
                FROM maintenance_requests mr
                LEFT JOIN users rep ON rep.user_id = mr.reported_by
                LEFT JOIN users tech ON tech.user_id = mr.assigned_technician_id
                LEFT JOIN users mgr ON mgr.user_id = mr.assigned_manager_id
                WHERE mr.request_id = ? LIMIT 1
                """,
                (request_id,),
            )
            return _row_to_dict(cur.fetchone())

    def list_requests(
        self,
        *,
        machine_id: str | None = None,
        assigned_technician_id: str | None = None,
        reported_by: str | None = None,
        status: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if machine_id:
            clauses.append("mr.machine_id = ?")
            params.append(machine_id)
        if assigned_technician_id:
            clauses.append("mr.assigned_technician_id = ?")
            params.append(assigned_technician_id)
        if reported_by:
            clauses.append("mr.reported_by = ?")
            params.append(reported_by)
        if status:
            clauses.append("mr.status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limit))
        with self.db.read_cursor() as cur:
            cur.execute(
                f"""
                SELECT mr.*,
                       rep.username AS reported_by_username, rep.full_name AS reported_by_name,
                       tech.username AS assigned_technician_username, tech.full_name AS assigned_technician_name,
                       mgr.username AS assigned_manager_username, mgr.full_name AS assigned_manager_name
                FROM maintenance_requests mr
                LEFT JOIN users rep ON rep.user_id = mr.reported_by
                LEFT JOIN users tech ON tech.user_id = mr.assigned_technician_id
                LEFT JOIN users mgr ON mgr.user_id = mr.assigned_manager_id
                {where}
                ORDER BY
                    CASE mr.priority
                        WHEN 'CRITICAL' THEN 1
                        WHEN 'HIGH' THEN 2
                        WHEN 'MEDIUM' THEN 3
                        ELSE 4
                    END ASC,
                    mr.created_at DESC
                LIMIT ?
                """,
                tuple(params),
            )
            return _rows_to_dicts(cur.fetchall())

    def update_request(
        self,
        request_id: str,
        *,
        status: str | None = None,
        priority: str | None = None,
        assigned_technician_id: str | None = None,
        assigned_manager_id: str | None = None,
        notes: str | None = None,
        completed_at: str | None = None,
    ) -> dict[str, Any]:
        updates: list[str] = []
        params: list[Any] = []
        if status is not None:
            updates.append("status = ?")
            params.append(status)
        if priority is not None:
            updates.append("priority = ?")
            params.append(priority)
        if assigned_technician_id is not None:
            updates.append("assigned_technician_id = ?")
            params.append(assigned_technician_id)
        if assigned_manager_id is not None:
            updates.append("assigned_manager_id = ?")
            params.append(assigned_manager_id)
        if notes is not None:
            updates.append("notes = ?")
            params.append(notes)
        if completed_at is not None:
            updates.append("completed_at = ?")
            params.append(completed_at)
        updates.append("updated_at = ?")
        params.append(utc_now_iso())
        params.append(request_id)
        with self.db.transaction() as conn:
            conn.execute(
                f"UPDATE maintenance_requests SET {', '.join(updates)} WHERE request_id = ?",
                tuple(params),
            )
        rec = self.get_request(request_id)
        assert rec is not None
        return rec

    def create_record(
        self,
        *,
        maintenance_request_id: str,
        machine_id: str,
        technician_id: str,
        inspection_notes: str,
        diagnosed_issue: str,
        maintenance_performed: str,
        tool_replaced: bool,
        mechanical_repair: bool = False,
        cooling_serviced: bool = False,
        full_overhaul: bool = False,
        tool_wear_reset: bool = False,
        recovery_decision: str = "PENDING",
        recovery_notes: str | None = None,
        recovery_timestamp: str | None = None,
    ) -> dict[str, Any]:
        rec_id = str(uuid.uuid4())
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO maintenance_records (
                    record_id, maintenance_request_id, machine_id, technician_id,
                    inspection_notes, diagnosed_issue, maintenance_performed,
                    tool_replaced, tool_wear_reset, mechanical_repair,
                    cooling_serviced, full_overhaul, recovery_decision, recovery_notes,
                    created_at, recovery_timestamp
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec_id,
                    maintenance_request_id,
                    machine_id,
                    technician_id,
                    inspection_notes,
                    diagnosed_issue,
                    maintenance_performed,
                    1 if tool_replaced else 0,
                    1 if tool_wear_reset else 0,
                    1 if mechanical_repair else 0,
                    1 if cooling_serviced else 0,
                    1 if full_overhaul else 0,
                    recovery_decision,
                    recovery_notes,
                    now,
                    recovery_timestamp,
                ),
            )
        rec = self.get_record(rec_id)
        assert rec is not None
        return rec

    def get_record(self, record_id: str) -> dict[str, Any] | None:
        with self.db.read_cursor() as cur:
            cur.execute(
                """
                SELECT r.*, u.username AS technician_username, u.full_name AS technician_name
                FROM maintenance_records r
                LEFT JOIN users u ON u.user_id = r.technician_id
                WHERE r.record_id = ? LIMIT 1
                """,
                (record_id,),
            )
            return self._normalize_record(_row_to_dict(cur.fetchone()))

    def list_records(
        self,
        *,
        maintenance_request_id: str | None = None,
        machine_id: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if maintenance_request_id:
            clauses.append("r.maintenance_request_id = ?")
            params.append(maintenance_request_id)
        if machine_id:
            clauses.append("r.machine_id = ?")
            params.append(machine_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limit))
        with self.db.read_cursor() as cur:
            cur.execute(
                f"""
                SELECT r.*, u.username AS technician_username, u.full_name AS technician_name
                FROM maintenance_records r
                LEFT JOIN users u ON u.user_id = r.technician_id
                {where}
                ORDER BY r.created_at DESC
                LIMIT ?
                """,
                tuple(params),
            )
            return [
                x for x in (self._normalize_record(row) for row in _rows_to_dicts(cur.fetchall())) if x is not None
            ]

    def mark_latest_record_recovered(
        self,
        *,
        maintenance_request_id: str,
        tool_wear_reset: bool,
        recovery_notes: str | None,
    ) -> None:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE maintenance_records
                SET recovery_decision = 'APPROVED',
                    tool_wear_reset = ?,
                    recovery_notes = COALESCE(?, recovery_notes),
                    recovery_timestamp = ?
                WHERE record_id = (
                    SELECT record_id FROM maintenance_records
                    WHERE maintenance_request_id = ?
                    ORDER BY created_at DESC LIMIT 1
                )
                """,
                (1 if tool_wear_reset else 0, recovery_notes, now, maintenance_request_id),
            )


class NotificationRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    @staticmethod
    def _normalize(row: dict[str, Any] | None) -> dict[str, Any] | None:
        if row is None:
            return None
        row["is_read"] = bool(row["is_read"])
        row["is_acknowledged"] = bool(row["is_acknowledged"])
        try:
            row["metadata"] = json.loads(row.pop("metadata_json", "{}") or "{}")
        except ValueError:
            row["metadata"] = {}
        return row

    def create(
        self,
        *,
        recipient_user_id: str,
        machine_id: str | None,
        maintenance_request_id: str | None,
        incident_id: str | None,
        event_id: str | None,
        event_type: str,
        severity: str,
        title: str,
        message: str,
        metadata: dict[str, Any] | None = None,
        dedup_key: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Insert a notification or return existing row if dedup_key already exists for recipient."""
        nid = str(uuid.uuid4())
        now = utc_now_iso()
        meta_str = json.dumps(metadata or {})
        try:
            with self.db.transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO notifications (
                        notification_id, recipient_user_id, machine_id, maintenance_request_id,
                        incident_id, event_id, event_type, severity, title, message, metadata_json,
                        created_at, is_read, read_at, is_acknowledged, acknowledged_at, dedup_key
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, 0, NULL, ?)
                    """,
                    (
                        nid,
                        recipient_user_id,
                        machine_id,
                        maintenance_request_id,
                        incident_id,
                        event_id,
                        event_type,
                        severity,
                        title,
                        message,
                        meta_str,
                        now,
                        dedup_key,
                    ),
                )
            rec = self.get(nid)
            assert rec is not None
            return rec, True
        except sqlite3.IntegrityError:
            if dedup_key:
                existing = self.get_by_dedup(recipient_user_id, dedup_key)
                if existing is not None:
                    return existing, False
            raise

    def get(self, notification_id: str) -> dict[str, Any] | None:
        with self.db.read_cursor() as cur:
            cur.execute("SELECT * FROM notifications WHERE notification_id = ? LIMIT 1", (notification_id,))
            return self._normalize(_row_to_dict(cur.fetchone()))

    def get_by_dedup(self, recipient_user_id: str, dedup_key: str) -> dict[str, Any] | None:
        with self.db.read_cursor() as cur:
            cur.execute(
                "SELECT * FROM notifications WHERE recipient_user_id = ? AND dedup_key = ? LIMIT 1",
                (recipient_user_id, dedup_key),
            )
            return self._normalize(_row_to_dict(cur.fetchone()))

    def list_for_user(
        self,
        recipient_user_id: str,
        *,
        unread_only: bool = False,
        unacknowledged_only: bool = False,
        severity: str | None = None,
        machine_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses = ["recipient_user_id = ?"]
        params: list[Any] = [recipient_user_id]
        if unread_only:
            clauses.append("is_read = 0")
        if unacknowledged_only:
            clauses.append("is_acknowledged = 0")
        if severity:
            clauses.append("severity = ?")
            params.append(severity.upper())
        if machine_id:
            clauses.append("machine_id = ?")
            params.append(machine_id)
        params.append(int(limit))
        with self.db.read_cursor() as cur:
            cur.execute(
                f"""
                SELECT * FROM notifications
                WHERE {' AND '.join(clauses)}
                ORDER BY created_at DESC
                LIMIT ?
                """,
                tuple(params),
            )
            return [
                x for x in (self._normalize(row) for row in _rows_to_dicts(cur.fetchall())) if x is not None
            ]

    def unread_count(self, recipient_user_id: str) -> int:
        with self.db.read_cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) AS cnt FROM notifications WHERE recipient_user_id = ? AND is_read = 0",
                (recipient_user_id,),
            )
            row = cur.fetchone()
            return int(row["cnt"]) if row else 0

    def mark_read(self, notification_id: str, recipient_user_id: str) -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE notifications
                SET is_read = 1, read_at = COALESCE(read_at, ?)
                WHERE notification_id = ? AND recipient_user_id = ?
                """,
                (now, notification_id, recipient_user_id),
            )
            if cur.rowcount == 0:
                raise LookupError("Notification not found for this user.")
        rec = self.get(notification_id)
        assert rec is not None
        return rec

    def mark_acknowledged(self, notification_id: str, recipient_user_id: str) -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE notifications
                SET is_acknowledged = 1,
                    acknowledged_at = COALESCE(acknowledged_at, ?),
                    is_read = 1,
                    read_at = COALESCE(read_at, ?)
                WHERE notification_id = ? AND recipient_user_id = ?
                """,
                (now, now, notification_id, recipient_user_id),
            )
            if cur.rowcount == 0:
                raise LookupError("Notification not found for this user.")
        rec = self.get(notification_id)
        assert rec is not None
        return rec

    def mark_all_read(self, recipient_user_id: str) -> int:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE notifications
                SET is_read = 1, read_at = COALESCE(read_at, ?)
                WHERE recipient_user_id = ? AND is_read = 0
                """,
                (now, recipient_user_id),
            )
            return int(cur.rowcount)

    def resolve_incident_notifications(self, machine_id: str, resolution_note: str) -> None:
        """Annotate active emergency notifications for a machine once lockout/incident is resolved."""
        with self.db.transaction() as conn:
            rows = conn.execute(
                "SELECT notification_id, metadata_json FROM notifications WHERE machine_id = ? AND severity = 'CRITICAL'",
                (machine_id,),
            ).fetchall()
            for r in rows:
                try:
                    meta = json.loads(r["metadata_json"] or "{}")
                except ValueError:
                    meta = {}
                meta["incident_resolved"] = True
                meta["resolution_note"] = resolution_note
                conn.execute(
                    "UPDATE notifications SET metadata_json = ? WHERE notification_id = ?",
                    (json.dumps(meta), r["notification_id"]),
                )


class AuditRepository:
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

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
        aid = str(uuid.uuid4())
        now = utc_now_iso()
        safe_meta = json.dumps(metadata or {})
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO audit_records (
                    audit_id, acting_user_id, acting_username, acting_role,
                    machine_id, operation, operation_result, metadata_json, timestamp
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    aid,
                    acting_user_id,
                    acting_username,
                    acting_role,
                    machine_id,
                    operation,
                    operation_result,
                    safe_meta,
                    now,
                ),
            )
        return {
            "audit_id": aid,
            "acting_user_id": acting_user_id,
            "acting_username": acting_username,
            "acting_role": acting_role,
            "machine_id": machine_id,
            "operation": operation,
            "operation_result": operation_result,
            "metadata": metadata or {},
            "timestamp": now,
        }

    def list_recent(
        self,
        *,
        machine_id: str | None = None,
        operation: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if machine_id:
            clauses.append("machine_id = ?")
            params.append(machine_id)
        if operation:
            clauses.append("operation = ?")
            params.append(operation)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limit))
        with self.db.read_cursor() as cur:
            cur.execute(
                f"SELECT * FROM audit_records {where} ORDER BY timestamp DESC LIMIT ?",
                tuple(params),
            )
            items = []
            for row in _rows_to_dicts(cur.fetchall()):
                try:
                    row["metadata"] = json.loads(row.pop("metadata_json", "{}") or "{}")
                except ValueError:
                    row["metadata"] = {}
                items.append(row)
            return items
