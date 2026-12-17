"""Authentication, Argon2id hashing, and backend-enforced RBAC anti-bypass tests."""

from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from backend.auth.security import hash_password, verify_password
from backend.database.initialization import bootstrap_demo_users
from backend.main import create_app

_PASSWORDS = {
    "MANAGER": "mgr-secret-1",
    "WORKER": "wrk-secret-1",
    "TECHNICIAN": "tech-secret-1",
}


class TestAuthAndRBAC(unittest.TestCase):
    def setUp(self) -> None:
        self.app = create_app(
            warm_up_ml=False,
            max_machines=10,
            db_path=":memory:",
            bootstrap_demo=False,
            session_ttl_seconds=3600,
        )
        self.client_cm = TestClient(self.app)
        self.client = self.client_cm.__enter__()
        bootstrap_demo_users(self.app.state.db_manager, passwords_by_role=_PASSWORDS)

        self.tokens: dict[str, str] = {}
        self.users: dict[str, dict] = {}
        for uname, pwd in (
            ("manager1", _PASSWORDS["MANAGER"]),
            ("worker1", _PASSWORDS["WORKER"]),
            ("worker2", _PASSWORDS["WORKER"]),
            ("tech1", _PASSWORDS["TECHNICIAN"]),
            ("tech2", _PASSWORDS["TECHNICIAN"]),
        ):
            r = self.client.post("/api/v1/auth/login", json={"username": uname, "password": pwd})
            self.assertEqual(r.status_code, 200, r.text)
            self.tokens[uname] = r.json()["access_token"]
            self.users[uname] = r.json()["user"]

    def tearDown(self) -> None:
        self.client_cm.__exit__(None, None, None)

    def _h(self, uname: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.tokens[uname]}"}

    def test_argon2id_hashing_login_logout_disabled_and_expired_session(self) -> None:
        pw_hash = hash_password("TopSecret123!")
        self.assertTrue(pw_hash.startswith("$argon2id$"))
        self.assertTrue(verify_password("TopSecret123!", pw_hash))
        self.assertFalse(verify_password("WrongPass", pw_hash))

        # Unauthenticated request rejected
        self.assertEqual(self.client.get("/api/v1/machines").status_code, 401)

        # Invalid login rejected
        bad = self.client.post("/api/v1/auth/login", json={"username": "worker1", "password": "bad"})
        self.assertEqual(bad.status_code, 401)

        # Disabled account rejected
        self.app.state.users_repo.update_profile(self.users["worker2"]["user_id"], is_active=False)
        dis = self.client.post("/api/v1/auth/login", json={"username": "worker2", "password": _PASSWORDS["WORKER"]})
        self.assertEqual(dis.status_code, 403)
        self.assertEqual(
            self.client.get("/api/v1/auth/me", headers=self._h("worker2")).status_code, 403
        )

        # Expired session rejected
        exp_app = create_app(warm_up_ml=False, db_path=":memory:", bootstrap_demo=False, session_ttl_seconds=60)
        with TestClient(exp_app) as exp_client:
            bootstrap_demo_users(exp_app.state.db_manager, passwords_by_role=_PASSWORDS)
            login_res = exp_client.post("/api/v1/auth/login", json={"username": "worker1", "password": _PASSWORDS["WORKER"]})
            tok = login_res.json()["access_token"]
            sid = login_res.json()["session_id"]
            with exp_app.state.db_manager.transaction() as conn:
                conn.execute("UPDATE sessions SET expires_at = '2020-01-01T00:00:00+00:00' WHERE session_id = ?", (sid,))
            self.assertEqual(
                exp_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok}"}).status_code,
                401,
            )

        # Logout revokes token
        self.assertEqual(self.client.post("/api/v1/auth/logout", headers=self._h("worker1")).status_code, 204)
        self.assertEqual(self.client.get("/api/v1/auth/me", headers=self._h("worker1")).status_code, 401)

    def test_role_permission_matrix_and_anti_bypass_controls(self) -> None:
        # Manager registers two machines and assigns CNC-A to worker1 + tech1 only
        for mid in ("CNC-A", "CNC-B"):
            res = self.client.post(
                "/api/v1/machines",
                json={"machine_id": mid, "machine_type": "M", "ai_enabled": False},
                headers=self._h("manager1"),
            )
            self.assertEqual(res.status_code, 201)

        self.assertEqual(
            self.client.post(
                "/api/v1/assignments",
                json={
                    "machine_id": "CNC-A",
                    "worker_id": self.users["worker1"]["user_id"],
                    "technician_id": self.users["tech1"]["user_id"],
                },
                headers=self._h("manager1"),
            ).status_code,
            201,
        )

        # Worker1 sees ONLY CNC-A, cannot register, cannot access SHAP/telemetry history/what-if, cannot start CNC-B
        w1_list = self.client.get("/api/v1/machines", headers=self._h("worker1")).json()
        self.assertEqual([m["machine_id"] for m in w1_list], ["CNC-A"])
        self.assertEqual(self.client.get("/api/v1/machines/CNC-B", headers=self._h("worker1")).status_code, 403)
        self.assertEqual(self.client.post("/api/v1/machines/CNC-B/start", headers=self._h("worker1")).status_code, 403)
        self.assertEqual(
            self.client.post(
                "/api/v1/machines", json={"machine_id": "CNC-X", "machine_type": "M"}, headers=self._h("worker1")
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get("/api/v1/machines/CNC-A/explanation", headers=self._h("worker1")).status_code, 403
        )
        self.assertEqual(
            self.client.get("/api/v1/machines/CNC-A/telemetry/history", headers=self._h("worker1")).status_code, 403
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/predict",
                json={
                    "Type": "M",
                    "Air temperature [K]": 300.0,
                    "Process temperature [K]": 310.0,
                    "Rotational speed [rpm]": 1500.0,
                    "Torque [Nm]": 40.0,
                    "Tool wear [min]": 20.0,
                },
                headers=self._h("worker1"),
            ).status_code,
            403,
        )

        # Worker1 CAN start and stop assigned CNC-A
        self.assertEqual(self.client.post("/api/v1/machines/CNC-A/start", headers=self._h("worker1")).status_code, 200)
        self.assertEqual(
            self.client.post("/api/v1/machines/CNC-A/slow", json={"speed_factor": 0.5}, headers=self._h("worker1")).status_code,
            403,
        )
        self.assertEqual(self.client.post("/api/v1/machines/CNC-A/stop", headers=self._h("worker1")).status_code, 200)

        # Stopping an already STOPPED machine -> 409
        self.assertEqual(
            self.client.post(
                "/api/v1/machines/CNC-A/stop",
                json={"emergency": True, "reason": "Test lockout"},
                headers=self._h("manager1"),
            ).status_code,
            409,
        )
        self.assertEqual(self.client.post("/api/v1/machines/CNC-A/start", headers=self._h("manager1")).status_code, 200)
        self.assertEqual(
            self.client.post(
                "/api/v1/machines/CNC-A/stop",
                json={"emergency": True, "reason": "Test lockout"},
                headers=self._h("manager1"),
            ).status_code,
            200,
        )

        # Manager CANNOT approve recovery (403), CANNOT bypass by deleting locked-out machine (409),
        # CANNOT change scenario during lockout (409), CANNOT create technician account (403), CANNOT promote self (403)
        self.assertEqual(
            self.client.post(
                "/api/v1/machines/CNC-A/recover",
                json={"authorized_by": "tech1", "reset_tool_wear": True},
                headers=self._h("manager1"),
            ).status_code,
            403,
        )
        self.assertEqual(self.client.delete("/api/v1/machines/CNC-A", headers=self._h("manager1")).status_code, 409)
        self.assertEqual(
            self.client.patch(
                "/api/v1/machines/CNC-A/scenario", json={"scenario": "normal"}, headers=self._h("manager1")
            ).status_code,
            409,
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/users",
                json={"full_name": "Fake Tech", "username": "faketech", "password": "pw1234", "role": "TECHNICIAN"},
                headers=self._h("manager1"),
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.patch(
                f"/api/v1/users/{self.users['worker1']['user_id']}",
                json={"role": "TECHNICIAN"},
                headers=self._h("manager1"),
            ).status_code,
            403,
        )

        # Unassigned tech2 CAN inspect diagnostics, CANNOT recover or control CNC-A
        self.assertEqual(self.client.get("/api/v1/machines/CNC-A/telemetry", headers=self._h("tech2")).status_code, 200)
        self.assertEqual(self.client.post("/api/v1/machines/CNC-A/recover", json={}, headers=self._h("tech2")).status_code, 403)
        self.assertEqual(self.client.post("/api/v1/machines/CNC-A/maintenance", headers=self._h("tech2")).status_code, 403)

        # Assigned tech1 cannot recover without inspection record (409), succeeds after inspection record
        self.assertEqual(self.client.post("/api/v1/machines/CNC-A/recover", json={}, headers=self._h("tech1")).status_code, 409)
        reqs = self.client.get("/api/v1/maintenance/requests?machine_id=CNC-A", headers=self._h("tech1")).json()
        req_id = reqs[0]["request_id"]
        self.client.post(
            f"/api/v1/maintenance/requests/{req_id}/records",
            json={
                "inspection_notes": "Checked spindle",
                "diagnosed_issue": "Wear",
                "maintenance_performed": "Replaced insert",
                "tool_replaced": True,
            },
            headers=self._h("tech1"),
        )
        rec = self.client.post(
            f"/api/v1/maintenance/requests/{req_id}/recover",
            json={"authorized_by": "spoofed_name", "reset_tool_wear": True, "confirm_recovery": True},
            headers=self._h("tech1"),
        )
        self.assertEqual(rec.status_code, 200)
        self.assertEqual(rec.json()["current_status"], "IDLE")
        self.assertFalse(rec.json()["emergency_lockout"])
        # Verified audit uses authenticated tech1 username, never spoofed_name
        audits = self.client.get("/api/v1/system/audit?operation=RECOVERY_APPROVED", headers=self._h("manager1")).json()
        self.assertEqual(audits[0]["acting_username"], "tech1")

    def test_enter_maintenance_creates_open_request_and_cors_preflight(self) -> None:
        # CORS preflight works for frontend dev origin
        preflight = self.client.options(
            "/api/v1/auth/login",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "POST",
            },
        )
        self.assertEqual(preflight.status_code, 200)
        self.assertEqual(preflight.headers.get("access-control-allow-origin"), "http://localhost:5173")

        # Placing an IDLE machine into MAINTENANCE auto-creates an open request if none existed
        self.client.post(
            "/api/v1/machines",
            json={"machine_id": "CNC-MAINT-1", "machine_type": "M", "ai_enabled": False},
            headers=self._h("manager1"),
        )
        self.client.post(
            "/api/v1/assignments",
            json={"machine_id": "CNC-MAINT-1", "technician_id": self.users["tech1"]["user_id"]},
            headers=self._h("manager1"),
        )
        res = self.client.post("/api/v1/machines/CNC-MAINT-1/maintenance", headers=self._h("manager1"))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["current_status"], "MAINTENANCE")
        reqs = self.client.get("/api/v1/maintenance/requests?machine_id=CNC-MAINT-1", headers=self._h("tech1")).json()
        self.assertEqual(len(reqs), 1)
        self.assertEqual(reqs[0]["issue_category"], "PLANNED_MAINTENANCE")
