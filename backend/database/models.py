"""SQLite schema definitions, domain enums, and UTC timestamp helpers."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


class UserRole(str, Enum):
    WORKER = "WORKER"
    MANAGER = "MANAGER"
    TECHNICIAN = "TECHNICIAN"


class MaintenanceRequestSource(str, Enum):
    AI_ALERT = "AI_ALERT"
    WORKER_REPORT = "WORKER_REPORT"
    MANAGER_INITIATED = "MANAGER_INITIATED"


class MaintenancePriority(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class MaintenanceStatus(str, Enum):
    OPEN = "OPEN"
    ASSIGNED = "ASSIGNED"
    ACCEPTED = "ACCEPTED"
    IN_PROGRESS = "IN_PROGRESS"
    AWAITING_RECOVERY = "AWAITING_RECOVERY"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


ALLOWED_MAINTENANCE_TRANSITIONS: dict[MaintenanceStatus, set[MaintenanceStatus]] = {
    MaintenanceStatus.OPEN: {
        MaintenanceStatus.ASSIGNED,
        MaintenanceStatus.CANCELLED,
    },
    MaintenanceStatus.ASSIGNED: {
        MaintenanceStatus.ASSIGNED,
        MaintenanceStatus.ACCEPTED,
        MaintenanceStatus.IN_PROGRESS,
        MaintenanceStatus.CANCELLED,
    },
    MaintenanceStatus.ACCEPTED: {
        MaintenanceStatus.IN_PROGRESS,
        MaintenanceStatus.ASSIGNED,
        MaintenanceStatus.CANCELLED,
    },
    MaintenanceStatus.IN_PROGRESS: {
        MaintenanceStatus.AWAITING_RECOVERY,
        MaintenanceStatus.COMPLETED,
        MaintenanceStatus.CANCELLED,
    },
    MaintenanceStatus.AWAITING_RECOVERY: {
        MaintenanceStatus.COMPLETED,
        MaintenanceStatus.IN_PROGRESS,
    },
    MaintenanceStatus.COMPLETED: set(),
    MaintenanceStatus.CANCELLED: set(),
}


class NotificationSeverity(str, Enum):
    INFO = "INFO"
    SUCCESS = "SUCCESS"
    WARNING = "WARNING"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


NOTIFICATION_PRIORITY_RANK: dict[str, int] = {
    NotificationSeverity.CRITICAL.value: 1,
    NotificationSeverity.HIGH.value: 2,
    NotificationSeverity.WARNING.value: 3,
    NotificationSeverity.SUCCESS.value: 4,
    NotificationSeverity.INFO.value: 5,
}


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,
    full_name TEXT NOT NULL,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    email TEXT UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('WORKER', 'MANAGER', 'TECHNICIAN')),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_users_role_active ON users(role, is_active);

CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    user_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    last_seen_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_token ON sessions(token_hash);

CREATE TABLE IF NOT EXISTS machines (
    machine_id TEXT PRIMARY KEY,
    machine_name TEXT NOT NULL,
    machine_type TEXT NOT NULL CHECK (machine_type IN ('L', 'M', 'H')),
    scenario TEXT NOT NULL,
    tick_interval REAL NOT NULL,
    seed INTEGER,
    max_history INTEGER NOT NULL DEFAULT 500,
    ai_enabled INTEGER NOT NULL DEFAULT 1 CHECK (ai_enabled IN (0, 1)),
    control_enabled INTEGER NOT NULL DEFAULT 1 CHECK (control_enabled IN (0, 1)),
    shap_enabled INTEGER NOT NULL DEFAULT 1 CHECK (shap_enabled IN (0, 1)),
    critical_confirm_ticks INTEGER NOT NULL DEFAULT 2,
    recovery_confirm_ticks INTEGER NOT NULL DEFAULT 3,
    current_status TEXT NOT NULL DEFAULT 'IDLE',
    emergency_lockout INTEGER NOT NULL DEFAULT 0 CHECK (emergency_lockout IN (0, 1)),
    maintenance_required INTEGER NOT NULL DEFAULT 0 CHECK (maintenance_required IN (0, 1)),
    tool_wear REAL NOT NULL DEFAULT 0.0,
    speed_factor REAL NOT NULL DEFAULT 1.0,
    mechanical_degradation REAL NOT NULL DEFAULT 0.0,
    thermal_degradation REAL NOT NULL DEFAULT 0.0,
    wear_acceleration_factor REAL NOT NULL DEFAULT 1.0,
    operating_time_seconds REAL NOT NULL DEFAULT 0.0,
    tick_count INTEGER NOT NULL DEFAULT 0,
    degradation_profile TEXT NOT NULL DEFAULT 'balanced',
    degradation_rate_multiplier REAL NOT NULL DEFAULT 1.0,
    air_temperature REAL NOT NULL DEFAULT 300.0,
    process_temperature REAL NOT NULL DEFAULT 300.0,
    current_risk_level TEXT NOT NULL DEFAULT 'NORMAL',
    failure_probability REAL,
    last_maintenance_notes TEXT,
    is_archived INTEGER NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_machines_archived ON machines(is_archived);

CREATE TABLE IF NOT EXISTS machine_assignments (
    assignment_id TEXT PRIMARY KEY,
    machine_id TEXT NOT NULL,
    worker_id TEXT,
    technician_id TEXT,
    assigned_by TEXT NOT NULL,
    assigned_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    FOREIGN KEY (machine_id) REFERENCES machines(machine_id) ON DELETE CASCADE,
    FOREIGN KEY (worker_id) REFERENCES users(user_id) ON DELETE SET NULL,
    FOREIGN KEY (technician_id) REFERENCES users(user_id) ON DELETE SET NULL,
    FOREIGN KEY (assigned_by) REFERENCES users(user_id) ON DELETE RESTRICT
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_assignments_active_machine
    ON machine_assignments(machine_id)
    WHERE is_active = 1;
CREATE INDEX IF NOT EXISTS idx_assignments_worker ON machine_assignments(worker_id, is_active);
CREATE INDEX IF NOT EXISTS idx_assignments_tech ON machine_assignments(technician_id, is_active);

CREATE TABLE IF NOT EXISTS maintenance_requests (
    request_id TEXT PRIMARY KEY,
    machine_id TEXT NOT NULL,
    incident_key TEXT,
    request_source TEXT NOT NULL CHECK (request_source IN ('AI_ALERT', 'WORKER_REPORT', 'MANAGER_INITIATED')),
    reported_by TEXT,
    issue_category TEXT NOT NULL,
    issue_description TEXT NOT NULL,
    notes TEXT,
    priority TEXT NOT NULL CHECK (priority IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
    status TEXT NOT NULL CHECK (status IN ('OPEN', 'ASSIGNED', 'ACCEPTED', 'IN_PROGRESS', 'AWAITING_RECOVERY', 'COMPLETED', 'CANCELLED')),
    assigned_technician_id TEXT,
    assigned_manager_id TEXT,
    occurrence_count INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT,
    FOREIGN KEY (machine_id) REFERENCES machines(machine_id) ON DELETE CASCADE,
    FOREIGN KEY (reported_by) REFERENCES users(user_id) ON DELETE SET NULL,
    FOREIGN KEY (assigned_technician_id) REFERENCES users(user_id) ON DELETE SET NULL,
    FOREIGN KEY (assigned_manager_id) REFERENCES users(user_id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_maint_req_machine_status ON maintenance_requests(machine_id, status);
CREATE INDEX IF NOT EXISTS idx_maint_req_tech ON maintenance_requests(assigned_technician_id, status);
CREATE INDEX IF NOT EXISTS idx_maint_req_incident ON maintenance_requests(incident_key, status);

CREATE TABLE IF NOT EXISTS maintenance_records (
    record_id TEXT PRIMARY KEY,
    maintenance_request_id TEXT NOT NULL,
    machine_id TEXT NOT NULL,
    technician_id TEXT NOT NULL,
    inspection_notes TEXT NOT NULL,
    diagnosed_issue TEXT NOT NULL,
    maintenance_performed TEXT NOT NULL,
    tool_replaced INTEGER NOT NULL DEFAULT 0 CHECK (tool_replaced IN (0, 1)),
    tool_wear_reset INTEGER NOT NULL DEFAULT 0 CHECK (tool_wear_reset IN (0, 1)),
    mechanical_repair INTEGER NOT NULL DEFAULT 0 CHECK (mechanical_repair IN (0, 1)),
    cooling_serviced INTEGER NOT NULL DEFAULT 0 CHECK (cooling_serviced IN (0, 1)),
    full_overhaul INTEGER NOT NULL DEFAULT 0 CHECK (full_overhaul IN (0, 1)),
    recovery_decision TEXT NOT NULL CHECK (recovery_decision IN ('PENDING', 'APPROVED', 'NOT_REQUIRED')),
    recovery_notes TEXT,
    created_at TEXT NOT NULL,
    recovery_timestamp TEXT,
    FOREIGN KEY (maintenance_request_id) REFERENCES maintenance_requests(request_id) ON DELETE CASCADE,
    FOREIGN KEY (machine_id) REFERENCES machines(machine_id) ON DELETE CASCADE,
    FOREIGN KEY (technician_id) REFERENCES users(user_id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_maint_rec_req ON maintenance_records(maintenance_request_id);
CREATE INDEX IF NOT EXISTS idx_maint_rec_machine ON maintenance_records(machine_id);

CREATE TABLE IF NOT EXISTS notifications (
    notification_id TEXT PRIMARY KEY,
    recipient_user_id TEXT NOT NULL,
    machine_id TEXT,
    maintenance_request_id TEXT,
    incident_id TEXT,
    event_id TEXT,
    event_type TEXT NOT NULL,
    severity TEXT NOT NULL CHECK (severity IN ('INFO', 'SUCCESS', 'WARNING', 'HIGH', 'CRITICAL')),
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    is_read INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
    read_at TEXT,
    is_acknowledged INTEGER NOT NULL DEFAULT 0 CHECK (is_acknowledged IN (0, 1)),
    acknowledged_at TEXT,
    dedup_key TEXT,
    FOREIGN KEY (recipient_user_id) REFERENCES users(user_id) ON DELETE CASCADE,
    FOREIGN KEY (machine_id) REFERENCES machines(machine_id) ON DELETE SET NULL,
    FOREIGN KEY (maintenance_request_id) REFERENCES maintenance_requests(request_id) ON DELETE SET NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_notifications_recipient_dedup
    ON notifications(recipient_user_id, dedup_key)
    WHERE dedup_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_notifications_recipient_created
    ON notifications(recipient_user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS audit_records (
    audit_id TEXT PRIMARY KEY,
    acting_user_id TEXT,
    acting_username TEXT,
    acting_role TEXT,
    machine_id TEXT,
    operation TEXT NOT NULL,
    operation_result TEXT NOT NULL CHECK (operation_result IN ('SUCCESS', 'DENIED', 'FAILED')),
    metadata_json TEXT NOT NULL DEFAULT '{}',
    timestamp TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_audit_timestamp ON audit_records(timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_audit_machine ON audit_records(machine_id, timestamp DESC);
"""
