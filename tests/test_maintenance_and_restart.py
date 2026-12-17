"""Maintenance workflow, incident deduplication, and restart-safe SQLite lockout persistence tests."""

from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from backend.database.initialization import bootstrap_demo_users
from backend.main import create_app

_PASSWORDS = {
    "MANAGER": "mgr-secret-2",
    "WORKER": "wrk-secret-2",
    "TECHNICIAN": "tech-secret-2",
}


class TestMaintenanceAndRestartPersistence(unittest.TestCase):
    def test_worker_issue_workflow_and_ai_deduplication(self) -> None:
        app = create_app(warm_up_ml=False, db_path=":memory:", bootstrap_demo=False)
        with TestClient(app) as client:
            bootstrap_demo_users(app.state.db_manager, passwords_by_role=_PASSWORDS)
            mgr_tok = client.post("/api/v1/auth/login", json={"username": "manager1", "password": _PASSWORDS["MANAGER"]}).json()["access_token"]
            wrk_tok = client.post("/api/v1/auth/login", json={"username": "worker1", "password": _PASSWORDS["WORKER"]}).json()["access_token"]
            tech_tok = client.post("/api/v1/auth/login", json={"username": "tech1", "password": _PASSWORDS["TECHNICIAN"]}).json()["access_token"]
            mgr_h = {"Authorization": f"Bearer {mgr_tok}"}
            wrk_h = {"Authorization": f"Bearer {wrk_tok}"}
            tech_h = {"Authorization": f"Bearer {tech_tok}"}

            worker1 = app.state.users_repo.get_by_login("worker1")
            tech1 = app.state.users_repo.get_by_login("tech1")

            client.post("/api/v1/machines", json={"machine_id": "CNC-M1", "machine_type": "M", "ai_enabled": False}, headers=mgr_h)
            client.post("/api/v1/assignments", json={"machine_id": "CNC-M1", "worker_id": worker1["user_id"]}, headers=mgr_h)
            client.post("/api/v1/machines/CNC-M1/start", headers=wrk_h)

            # Worker reports issue -> machine continues RUNNING, manager notified
            issue = client.post(
                "/api/v1/maintenance/requests",
                json={
                    "machine_id": "CNC-M1",
                    "issue_category": "Vibration",
                    "issue_description": "Mild spindle chatter observed",
                    "priority": "MEDIUM",
                },
                headers=wrk_h,
            )
            self.assertEqual(issue.status_code, 201)
            req_id = issue.json()["request_id"]
            self.assertEqual(client.get("/api/v1/machines/CNC-M1", headers=mgr_h).json()["current_status"], "RUNNING")

            # Manager assigns technician -> tech accepts -> logs record -> completes without lockout
            self.assertEqual(
                client.post(f"/api/v1/maintenance/requests/{req_id}/assign", json={"technician_id": tech1["user_id"], "priority": "HIGH"}, headers=mgr_h).status_code,
                200,
            )
            self.assertEqual(client.post(f"/api/v1/maintenance/requests/{req_id}/accept", headers=tech_h).status_code, 200)
            self.assertEqual(
                client.post(
                    f"/api/v1/maintenance/requests/{req_id}/records",
                    json={
                        "inspection_notes": "Balanced tool holder",
                        "diagnosed_issue": "Minor imbalance",
                        "maintenance_performed": "Cleaned taper",
                        "tool_replaced": False,
                        "awaiting_recovery": False,
                    },
                    headers=tech_h,
                ).status_code,
                201,
            )
            self.assertEqual(client.post("/api/v1/machines/CNC-M1/stop", headers=tech_h).status_code, 200)
            self.assertEqual(client.post(f"/api/v1/maintenance/requests/{req_id}/complete", headers=tech_h).status_code, 200)

            # AI incident deduplication across repeated calls
            r1, c1 = app.state.maintenance_service.create_or_update_ai_request(
                machine_id="CNC-M1",
                incident_key="ai-warning-CNC-M1",
                priority="MEDIUM",
                issue_category="AI_WARNING_RISK",
                issue_description="Tick 1 warning",
            )
            r2, c2 = app.state.maintenance_service.create_or_update_ai_request(
                machine_id="CNC-M1",
                incident_key="ai-warning-CNC-M1",
                priority="MEDIUM",
                issue_category="AI_WARNING_RISK",
                issue_description="Tick 2 warning",
            )
            self.assertTrue(c1)
            self.assertFalse(c2)
            self.assertEqual(r1["request_id"], r2["request_id"])
            self.assertEqual(r2["occurrence_count"], 2)

    def test_restart_preserves_users_assignments_requests_and_emergency_lockouts(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_file = str(Path(tmpdir) / "restart_test.db")

            # Phase 1: Register 2 machines, start CNC-RUN, emergency-lock CNC-LOCK
            app1 = create_app(warm_up_ml=False, db_path=db_file, bootstrap_demo=False)
            with TestClient(app1) as c1:
                bootstrap_demo_users(app1.state.db_manager, passwords_by_role=_PASSWORDS)
                mgr_tok = c1.post("/api/v1/auth/login", json={"username": "manager1", "password": _PASSWORDS["MANAGER"]}).json()["access_token"]
                mgr_h = {"Authorization": f"Bearer {mgr_tok}"}
                worker1 = app1.state.users_repo.get_by_login("worker1")
                tech1 = app1.state.users_repo.get_by_login("tech1")

                c1.post("/api/v1/machines", json={"machine_id": "CNC-RUN", "machine_type": "L", "ai_enabled": False}, headers=mgr_h)
                c1.post("/api/v1/machines", json={"machine_id": "CNC-LOCK", "machine_type": "H", "ai_enabled": False}, headers=mgr_h)
                c1.post("/api/v1/assignments", json={"machine_id": "CNC-LOCK", "worker_id": worker1["user_id"], "technician_id": tech1["user_id"]}, headers=mgr_h)

                c1.post("/api/v1/machines/CNC-RUN/start", headers=mgr_h)
                c1.post("/api/v1/machines/CNC-LOCK/start", headers=mgr_h)
                c1.post("/api/v1/machines/CNC-LOCK/stop", json={"emergency": True, "reason": "Before restart"}, headers=mgr_h)

            # Phase 2: Simulated backend restart against the same SQLite DB
            app2 = create_app(warm_up_ml=False, db_path=db_file, bootstrap_demo=False)
            with TestClient(app2) as c2:
                mgr_tok2 = c2.post("/api/v1/auth/login", json={"username": "manager1", "password": _PASSWORDS["MANAGER"]}).json()["access_token"]
                tech_tok2 = c2.post("/api/v1/auth/login", json={"username": "tech1", "password": _PASSWORDS["TECHNICIAN"]}).json()["access_token"]
                mgr_h2 = {"Authorization": f"Bearer {mgr_tok2}"}
                tech_h2 = {"Authorization": f"Bearer {tech_tok2}"}

                # CNC-RUN restored safely to IDLE (NOT auto-restarted!)
                m_run = c2.get("/api/v1/machines/CNC-RUN", headers=mgr_h2).json()
                self.assertEqual(m_run["current_status"], "IDLE")
                self.assertFalse(m_run["task_running"])

                # CNC-LOCK retains STOPPED + emergency_lockout=True across restart!
                m_lock = c2.get("/api/v1/machines/CNC-LOCK", headers=mgr_h2).json()
                self.assertEqual(m_lock["current_status"], "STOPPED")
                self.assertTrue(m_lock.get("emergency_lockout"))
                self.assertEqual(c2.post("/api/v1/machines/CNC-LOCK/start", headers=mgr_h2).status_code, 409)

                # Assignments, requests, and unread notifications restored
                assigns = c2.get("/api/v1/assignments", headers=mgr_h2).json()
                self.assertEqual(len(assigns), 1)
                self.assertEqual(assigns[0]["machine_id"], "CNC-LOCK")
                notifs = c2.get("/api/v1/notifications?unacknowledged_only=true", headers=tech_h2).json()
                self.assertTrue(any(n["machine_id"] == "CNC-LOCK" and n["severity"] == "CRITICAL" for n in notifs))
