"""Regression tests for maintenance, recovery reset, post-recovery restart, and re-lockout behavior."""

from __future__ import annotations

import time
import unittest

from fastapi.testclient import TestClient

from backend.database.initialization import bootstrap_demo_users
from backend.main import create_app

_PASSWORDS = {
    "MANAGER": "mgr-rec-secret",
    "WORKER": "wrk-rec-secret",
    "TECHNICIAN": "tech-rec-secret",
}


def _login_headers(client: TestClient, app) -> tuple[dict[str, dict[str, str]], dict[str, dict]]:
    bootstrap_demo_users(app.state.db_manager, passwords_by_role=_PASSWORDS)
    headers: dict[str, dict[str, str]] = {}
    users: dict[str, dict] = {}
    for uname, role_key in (
        ("manager1", "MANAGER"),
        ("worker1", "WORKER"),
        ("tech1", "TECHNICIAN"),
    ):
        resp = client.post("/api/v1/auth/login", json={"username": uname, "password": _PASSWORDS[role_key]})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        headers[uname] = {"Authorization": f"Bearer {body['access_token']}"}
        users[uname] = body["user"]
    return headers, users


class TestRecoveryLifecycle(unittest.TestCase):
    def test_combined_stress_autonomous_lockout_recovery_and_sustained_restart(self) -> None:
        """Real XGBoost Combined Stress lockout -> full maintenance -> IDLE -> sustained normal run."""
        app = create_app(warm_up_ml=True, db_path=":memory:", bootstrap_demo=False)
        with TestClient(app) as client:
            headers, users = _login_headers(client, app)
            mgr_h = headers["manager1"]
            tech_h = headers["tech1"]
            tech1_id = users["tech1"]["user_id"]

            reg = client.post(
                "/api/v1/machines",
                json={
                    "machine_id": "CNC-001",
                    "machine_name": "Recovery Mill 01",
                    "machine_type": "M",
                    "scenario": "combined_stress",
                    "tick_interval": 0.05,
                    "ai_enabled": True,
                    "control_enabled": True,
                    "shap_enabled": True,
                },
                headers=mgr_h,
            )
            self.assertEqual(reg.status_code, 201)
            client.post(
                "/api/v1/assignments",
                json={"machine_id": "CNC-001", "technician_id": tech1_id},
                headers=mgr_h,
            )
            client.post("/api/v1/machines/CNC-001/start", headers=mgr_h)

            locked_machine = None
            for _ in range(80):
                time.sleep(0.08)
                cur = client.get("/api/v1/machines/CNC-001", headers=mgr_h).json()
                if cur["emergency_lockout"]:
                    locked_machine = cur
                    break
            self.assertIsNotNone(locked_machine, "CNC-001 failed to reach AI emergency lockout")
            time.sleep(0.25)

            reqs = client.get("/api/v1/maintenance/requests?machine_id=CNC-001", headers=mgr_h).json()
            crit_reqs = [
                r for r in reqs if r["priority"] == "CRITICAL" and r["status"] not in ("COMPLETED", "CANCELLED")
            ]
            self.assertEqual(len(crit_reqs), 1)
            req_id = crit_reqs[0]["request_id"]

            self.assertEqual(client.post(f"/api/v1/maintenance/requests/{req_id}/accept", headers=tech_h).status_code, 200)
            self.assertEqual(client.post(f"/api/v1/maintenance/requests/{req_id}/start", headers=tech_h).status_code, 200)
            self.assertEqual(
                client.post(
                    f"/api/v1/maintenance/requests/{req_id}/records",
                    json={
                        "inspection_notes": "Checked thermal sensor drift and spindle torque spike",
                        "diagnosed_issue": "Combined torque overload and tool wear",
                        "maintenance_performed": "Replaced cutting insert and restored load profile",
                        "tool_replaced": True,
                        "awaiting_recovery": True,
                    },
                    headers=tech_h,
                ).status_code,
                201,
            )

            # Omit reset_tool_wear to verify backend defaults it from tool_replaced=True and resets fault scenario
            rec = client.post(
                f"/api/v1/maintenance/requests/{req_id}/recover",
                json={"notes": "Cleared fault and calibrated spindle", "confirm_recovery": True},
                headers=tech_h,
            )
            self.assertEqual(rec.status_code, 200, rec.text)
            rec_body = rec.json()
            self.assertEqual(rec_body["current_status"], "IDLE")
            self.assertFalse(rec_body["emergency_lockout"])
            self.assertFalse(rec_body["maintenance_required"])
            self.assertFalse(rec_body["task_running"])
            self.assertEqual(rec_body["scenario"], "normal")
            self.assertEqual(rec_body["risk_level"], "NORMAL")
            self.assertIsNone(rec_body["failure_probability"])
            self.assertEqual(rec_body["prediction_freshness"], "unavailable")
            self.assertEqual(rec_body["latest_sensor_readings"]["Tool wear [min]"], 0.0)
            self.assertEqual(rec_body["latest_sensor_readings"]["Air temperature [K]"], 300.0)
            self.assertEqual(rec_body["latest_sensor_readings"]["Process temperature [K]"], 300.0)

            # All related AI incidents (warning/slowdown/emergency) from that cycle must now be closed
            open_after = [
                r
                for r in client.get("/api/v1/maintenance/requests?machine_id=CNC-001", headers=mgr_h).json()
                if r["status"] not in ("COMPLETED", "CANCELLED")
            ]
            self.assertEqual(open_after, [])

            # Restart and verify sustained healthy operation across multiple ticks (no re-lockout)
            start_again = client.post("/api/v1/machines/CNC-001/start", headers=mgr_h)
            self.assertEqual(start_again.status_code, 200)
            time.sleep(0.9)
            healthy = client.get("/api/v1/machines/CNC-001", headers=mgr_h).json()
            self.assertEqual(healthy["current_status"], "RUNNING")
            self.assertFalse(healthy["emergency_lockout"])
            self.assertEqual(healthy["risk_level"], "NORMAL")
            self.assertIsNotNone(healthy["failure_probability"])
            self.assertLess(healthy["failure_probability"], 20.0)
            self.assertGreater(healthy["tick_count"], rec_body["tick_count"] + 3)

            client.post("/api/v1/machines/CNC-001/stop", json={"stop_task": True}, headers=mgr_h)

    def test_manual_estop_excessive_wear_consecutive_cycles_and_multi_machine_isolation(self) -> None:
        """Manual E-stop + high wear reset + multiple consecutive cycles + independent fleet machines."""
        app = create_app(warm_up_ml=False, db_path=":memory:", bootstrap_demo=False)
        with TestClient(app) as client:
            headers, users = _login_headers(client, app)
            mgr_h = headers["manager1"]
            tech_h = headers["tech1"]
            tech1_id = users["tech1"]["user_id"]

            for mid, scen in (("CNC-A", "increasing_tool_wear"), ("CNC-B", "normal")):
                client.post(
                    "/api/v1/machines",
                    json={"machine_id": mid, "machine_type": "L", "scenario": scen, "tick_interval": 0.05, "ai_enabled": False},
                    headers=mgr_h,
                )
            client.post("/api/v1/assignments", json={"machine_id": "CNC-A", "technician_id": tech1_id}, headers=mgr_h)

            client.post("/api/v1/machines/CNC-A/start", headers=mgr_h)
            client.post("/api/v1/machines/CNC-B/start", headers=mgr_h)
            # Simulate heavy wear before manual E-stop
            app.state.machine_manager.get_machine("CNC-A").tool_wear = 215.0
            time.sleep(0.15)

            # Cycle 1: Manual E-Stop on CNC-A while CNC-B stays running
            emg1 = client.post(
                "/api/v1/machines/CNC-A/stop",
                json={"emergency": True, "stop_task": True, "reason": "Cycle 1 wear hazard"},
                headers=mgr_h,
            )
            self.assertEqual(emg1.status_code, 200)
            self.assertTrue(emg1.json()["emergency_lockout"])
            self.assertEqual(client.get("/api/v1/machines/CNC-B", headers=mgr_h).json()["current_status"], "RUNNING")

            reqs1 = client.get("/api/v1/maintenance/requests?machine_id=CNC-A", headers=mgr_h).json()
            crit1 = [r for r in reqs1 if r["priority"] == "CRITICAL" and r["status"] not in ("COMPLETED", "CANCELLED")]
            self.assertEqual(len(crit1), 1)
            req1_id = crit1[0]["request_id"]

            client.post(f"/api/v1/maintenance/requests/{req1_id}/accept", headers=tech_h)
            client.post(f"/api/v1/maintenance/requests/{req1_id}/start", headers=tech_h)
            client.post(
                f"/api/v1/maintenance/requests/{req1_id}/records",
                json={
                    "inspection_notes": "Tool edge chipped at 215+ min",
                    "diagnosed_issue": "Excessive tool flank wear",
                    "maintenance_performed": "Installed fresh cutting insert",
                    "tool_replaced": True,
                    "awaiting_recovery": True,
                },
                headers=tech_h,
            )
            rec1 = client.post(
                f"/api/v1/maintenance/requests/{req1_id}/recover",
                json={"notes": "Cycle 1 cleared", "reset_tool_wear": True, "confirm_recovery": True},
                headers=tech_h,
            ).json()
            self.assertEqual(rec1["current_status"], "IDLE")
            self.assertEqual(rec1["scenario"], "normal")
            self.assertEqual(rec1["latest_sensor_readings"]["Tool wear [min]"], 0.0)
            self.assertEqual(client.get("/api/v1/machines/CNC-B", headers=mgr_h).json()["current_status"], "RUNNING")

            # Restart CNC-A cleanly and trigger Cycle 2 manual E-Stop
            self.assertEqual(client.post("/api/v1/machines/CNC-A/start", headers=mgr_h).status_code, 200)
            time.sleep(0.15)
            emg2 = client.post(
                "/api/v1/machines/CNC-A/stop",
                json={"emergency": True, "stop_task": True, "reason": "Cycle 2 test stop"},
                headers=mgr_h,
            )
            self.assertEqual(emg2.status_code, 200)
            reqs2 = [
                r
                for r in client.get("/api/v1/maintenance/requests?machine_id=CNC-A", headers=mgr_h).json()
                if r["status"] not in ("COMPLETED", "CANCELLED")
            ]
            self.assertEqual(len(reqs2), 1)
            req2_id = reqs2[0]["request_id"]
            self.assertNotEqual(req2_id, req1_id)

            client.post(f"/api/v1/maintenance/requests/{req2_id}/accept", headers=tech_h)
            client.post(f"/api/v1/maintenance/requests/{req2_id}/start", headers=tech_h)
            client.post(
                f"/api/v1/maintenance/requests/{req2_id}/records",
                json={
                    "inspection_notes": "Cycle 2 sensor check complete",
                    "diagnosed_issue": "Operator safety drill",
                    "maintenance_performed": "Verified safety interlocks",
                    "tool_replaced": False,
                    "awaiting_recovery": True,
                },
                headers=tech_h,
            )
            rec2 = client.post(
                f"/api/v1/maintenance/requests/{req2_id}/recover",
                json={"notes": "Cycle 2 cleared", "reset_tool_wear": False, "confirm_recovery": True},
                headers=tech_h,
            ).json()
            self.assertEqual(rec2["current_status"], "IDLE")
            self.assertFalse(rec2["emergency_lockout"])

            # Verify CNC-A runs cleanly and CNC-B stayed completely independent
            self.assertEqual(client.post("/api/v1/machines/CNC-A/start", headers=mgr_h).status_code, 200)
            self.assertEqual(client.get("/api/v1/machines/CNC-B", headers=mgr_h).json()["current_status"], "RUNNING")
            client.post("/api/v1/machines/CNC-A/stop", json={"stop_task": True}, headers=mgr_h)
            client.post("/api/v1/machines/CNC-B/stop", json={"stop_task": True}, headers=mgr_h)

    def test_restart_with_unresolved_fault_triggers_ai_relockout_with_explanation(self) -> None:
        """If technician clears lockout with resolve_fault_scenario=False under combined_stress, AI legitimately re-locks."""
        app = create_app(warm_up_ml=True, db_path=":memory:", bootstrap_demo=False)
        with TestClient(app) as client:
            headers, users = _login_headers(client, app)
            mgr_h = headers["manager1"]
            tech_h = headers["tech1"]
            tech1_id = users["tech1"]["user_id"]

            client.post(
                "/api/v1/machines",
                json={
                    "machine_id": "CNC-UNRES",
                    "machine_name": "Unresolved Twin",
                    "machine_type": "M",
                    "scenario": "combined_stress",
                    "tick_interval": 0.05,
                    "ai_enabled": True,
                    "control_enabled": True,
                    "shap_enabled": False,
                },
                headers=mgr_h,
            )
            client.post("/api/v1/assignments", json={"machine_id": "CNC-UNRES", "technician_id": tech1_id}, headers=mgr_h)
            client.post("/api/v1/machines/CNC-UNRES/start", headers=mgr_h)

            for _ in range(80):
                time.sleep(0.08)
                if client.get("/api/v1/machines/CNC-UNRES", headers=mgr_h).json()["emergency_lockout"]:
                    break
            time.sleep(0.25)

            reqs = client.get("/api/v1/maintenance/requests?machine_id=CNC-UNRES", headers=mgr_h).json()
            crit_req = next(r for r in reqs if r["priority"] == "CRITICAL" and r["status"] not in ("COMPLETED", "CANCELLED"))
            req_id = crit_req["request_id"]

            client.post(f"/api/v1/maintenance/requests/{req_id}/accept", headers=tech_h)
            client.post(f"/api/v1/maintenance/requests/{req_id}/start", headers=tech_h)
            client.post(
                f"/api/v1/maintenance/requests/{req_id}/records",
                json={
                    "inspection_notes": "Cleared chips only without resolving stress fault",
                    "diagnosed_issue": "Sustained combined overload",
                    "maintenance_performed": "Quick restart without load adjustment",
                    "tool_replaced": False,
                    "awaiting_recovery": True,
                },
                headers=tech_h,
            )

            # Normal recovery rejecting unresolved stress scenario without explicit override (409)
            blocked_rec = client.post(
                f"/api/v1/maintenance/requests/{req_id}/recover",
                json={
                    "notes": "Attempt without resolving stress scenario",
                    "reset_tool_wear": True,
                    "resolve_fault_scenario": False,
                    "confirm_recovery": True,
                },
                headers=tech_h,
            )
            self.assertEqual(blocked_rec.status_code, 409)

            # Explicitly keep stress fault scenario active via advanced simulation override
            rec = client.post(
                f"/api/v1/maintenance/requests/{req_id}/recover",
                json={
                    "notes": "Recovered with active stress scenario",
                    "reset_tool_wear": True,
                    "resolve_fault_scenario": False,
                    "allow_unresolved_override": True,
                    "confirm_recovery": True,
                },
                headers=tech_h,
            )
            self.assertEqual(rec.status_code, 200)
            self.assertEqual(rec.json()["scenario"], "combined_stress")

            # Recovery notification should warn that unresolved stress remains
            rec_notifs = client.get("/api/v1/notifications?machine_id=CNC-UNRES", headers=tech_h).json()
            self.assertTrue(any("Warning:" in n["message"] for n in rec_notifs))

            # Restart under unresolved combined_stress -> AI legitimately predicts high risk and re-locks
            client.post("/api/v1/machines/CNC-UNRES/start", headers=mgr_h)
            relocked = False
            for _ in range(40):
                time.sleep(0.08)
                if client.get("/api/v1/machines/CNC-UNRES", headers=mgr_h).json()["emergency_lockout"]:
                    relocked = True
                    break
            self.assertTrue(relocked, "Unresolved combined_stress machine should legitimately re-lock")
            time.sleep(0.25)

            new_crit = [
                r
                for r in client.get("/api/v1/maintenance/requests?machine_id=CNC-UNRES", headers=mgr_h).json()
                if r["priority"] == "CRITICAL" and r["status"] not in ("COMPLETED", "CANCELLED")
            ]
            self.assertEqual(len(new_crit), 1)
            self.assertIn("Post-recovery re-lockout", new_crit[0]["issue_description"])
            self.assertIn("combined_stress", new_crit[0]["issue_description"])

            client.post("/api/v1/machines/CNC-UNRES/stop", json={"stop_task": True}, headers=mgr_h)
