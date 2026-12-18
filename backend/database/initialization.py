"""Database schema initialization and explicit development demo-account bootstrap."""

from __future__ import annotations

import argparse
import os
import secrets
from typing import Any

from backend.auth.security import hash_password
from backend.database.connection import DatabaseManager
from backend.database.models import SCHEMA_SQL, UserRole
from backend.database.repositories import UserRepository

DEMO_ACCOUNT_DEFINITIONS = (
    {
        "username": "manager1",
        "full_name": "Elena Vance (Plant Manager)",
        "email": "manager1@cnc-twin.local",
        "role": UserRole.MANAGER.value,
        "env_var": "PBL5_DEMO_MANAGER_PASS",
    },
    {
        "username": "worker1",
        "full_name": "Alex Rivera (CNC Operator)",
        "email": "worker1@cnc-twin.local",
        "role": UserRole.WORKER.value,
        "env_var": "PBL5_DEMO_WORKER_PASS",
    },
    {
        "username": "worker2",
        "full_name": "Sam Patel (CNC Operator)",
        "email": "worker2@cnc-twin.local",
        "role": UserRole.WORKER.value,
        "env_var": "PBL5_DEMO_WORKER_PASS",
    },
    {
        "username": "tech1",
        "full_name": "Marcus Chen (Lead Technician)",
        "email": "tech1@cnc-twin.local",
        "role": UserRole.TECHNICIAN.value,
        "env_var": "PBL5_DEMO_TECH_PASS",
    },
    {
        "username": "tech2",
        "full_name": "Priya Nair (Maintenance Technician)",
        "email": "tech2@cnc-twin.local",
        "role": UserRole.TECHNICIAN.value,
        "env_var": "PBL5_DEMO_TECH_PASS",
    },
)


_MACHINE_MIGRATION_COLUMNS: tuple[tuple[str, str], ...] = (
    ("mechanical_degradation", "REAL NOT NULL DEFAULT 0.0"),
    ("thermal_degradation", "REAL NOT NULL DEFAULT 0.0"),
    ("wear_acceleration_factor", "REAL NOT NULL DEFAULT 1.0"),
    ("operating_time_seconds", "REAL NOT NULL DEFAULT 0.0"),
    ("tick_count", "INTEGER NOT NULL DEFAULT 0"),
    ("degradation_profile", "TEXT NOT NULL DEFAULT 'balanced'"),
    ("degradation_rate_multiplier", "REAL NOT NULL DEFAULT 1.0"),
    ("air_temperature", "REAL NOT NULL DEFAULT 300.0"),
    ("process_temperature", "REAL NOT NULL DEFAULT 300.0"),
    ("current_risk_level", "TEXT NOT NULL DEFAULT 'NORMAL'"),
    ("failure_probability", "REAL"),
)

_MAINTENANCE_RECORD_MIGRATION_COLUMNS: tuple[tuple[str, str], ...] = (
    ("mechanical_repair", "INTEGER NOT NULL DEFAULT 0"),
    ("cooling_serviced", "INTEGER NOT NULL DEFAULT 0"),
    ("full_overhaul", "INTEGER NOT NULL DEFAULT 0"),
)


def _ensure_columns(conn: Any, table_name: str, columns: tuple[tuple[str, str], ...]) -> None:
    existing = {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()}
    for col_name, col_def in columns:
        if col_name not in existing:
            conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}")


def initialize_database(db: DatabaseManager) -> None:
    """Create all SQLite tables/indexes and apply additive compatibility migrations idempotently."""
    with db._lock:
        conn = db.get_connection()
        conn.executescript(SCHEMA_SQL)
        _ensure_columns(conn, "machines", _MACHINE_MIGRATION_COLUMNS)
        _ensure_columns(conn, "maintenance_records", _MAINTENANCE_RECORD_MIGRATION_COLUMNS)
        conn.commit()


def bootstrap_demo_users(
    db: DatabaseManager,
    *,
    passwords_by_role: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Explicitly create development/demo user accounts if they do not already exist.

    Credentials are never hardcoded as silent production defaults: callers must supply
    explicit passwords, configure environment variables, or accept freshly generated
    one-time development passwords returned to the CLI caller.
    """
    initialize_database(db)
    users_repo = UserRepository(db)
    created_or_existing: list[dict[str, Any]] = []

    for spec in DEMO_ACCOUNT_DEFINITIONS:
        existing = users_repo.get_by_login(spec["username"], include_hash=False)
        if existing is not None:
            created_or_existing.append(
                {
                    "username": existing["username"],
                    "role": existing["role"],
                    "status": "already_exists",
                }
            )
            continue

        raw_pass = None
        if passwords_by_role and spec["role"] in passwords_by_role:
            raw_pass = passwords_by_role[spec["role"]]
        elif os.getenv(spec["env_var"]):
            raw_pass = os.getenv(spec["env_var"])
        else:
            raw_pass = secrets.token_urlsafe(12)

        users_repo.create(
            full_name=spec["full_name"],
            username=spec["username"],
            email=spec["email"],
            password_hash=hash_password(raw_pass),
            role=spec["role"],
            is_active=True,
        )
        created_or_existing.append(
            {
                "username": spec["username"],
                "role": spec["role"],
                "status": "created",
                "initial_password": raw_pass,
            }
        )

    return created_or_existing


def _main() -> None:
    parser = argparse.ArgumentParser(
        description="Initialize SQLite database and optionally bootstrap development demo users."
    )
    parser.add_argument("--db-path", default=None, help="Override SQLite database file path.")
    parser.add_argument(
        "--demo-users",
        action="store_true",
        help="Explicitly bootstrap development demo accounts (1 manager, 2 workers, 2 technicians).",
    )
    args = parser.parse_args()

    db = DatabaseManager(args.db_path)
    try:
        initialize_database(db)
        print(f"Initialized SQLite schema at: {db.db_path}")
        if args.demo_users:
            results = bootstrap_demo_users(db)
            for item in results:
                if item["status"] == "created":
                    print(
                        f"  Created {item['role']:10s} username={item['username']:10s} "
                        f"initial_password={item['initial_password']}"
                    )
                else:
                    print(f"  Exists  {item['role']:10s} username={item['username']:10s}")
    finally:
        db.close()


if __name__ == "__main__":
    _main()
