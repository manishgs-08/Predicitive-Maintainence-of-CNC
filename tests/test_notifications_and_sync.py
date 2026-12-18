"""Notification recipient scoping, independent acknowledgment, and role-aware WebSocket sync tests."""

from __future__ import annotations

import asyncio
import time
import unittest

from fastapi.testclient import TestClient

from backend.database.initialization import bootstrap_demo_users
from backend.main import create_app

_PASSWORDS = {
    "MANAGER": "mgr-secret-3",
    "WORKER": "wrk-secret-3",
    "TECHNICIAN": "tech-secret-3",
}


class TestNotificationsAndCrossPortalSync(unittest.TestCase):
    def test_recipient_scoping_independent_acknowledgment_and_ws_sync(self) -> None:
        app = create_app(
            warm_up_ml=False,
            broadcast_interval_seconds=0.02,
            db_path=":memory:",
            bootstrap_demo=False,
        )
        with TestClient(app) as client:
            bootstrap_demo_users(app.state.db_manager, passwords_by_role=_PASSWORDS)

            tokens = {}
            users = {}
            for uname, pwd in (
                ("manager1", _PASSWORDS["MANAGER"]),
                ("worker1", _PASSWORDS["WORKER"]),
                ("worker2", _PASSWORDS["WORKER"]),
                ("tech1", _PASSWORDS["TECHNICIAN"]),
            ):
                r = client.post("/api/v1/auth/login", json={"username": uname, "password": pwd}).json()
                tokens[uname] = r["access_token"]
                users[uname] = r["user"]

            mgr_h = {"Authorization": f"Bearer {tokens['manager1']}"}
            wrk1_h = {"Authorization": f"Bearer {tokens['worker1']}"}
            wrk2_h = {"Authorization": f"Bearer {tokens['worker2']}"}
            tech_h = {"Authorization": f"Bearer {tokens['tech1']}"}

            # Register CNC-SYNC with mock AI predictor that triggers emergency on tick 2
            def _pred(_r):
                return {"prediction": 1, "failure_probability": 92.0, "status": "FAILURE DETECTED"}

            app.state.machines_repo.upsert_machine(
                machine_id="CNC-SYNC",
                machine_name="Sync Mill",
                machine_type="M",
                scenario="normal",
                tick_interval=0.03,
                seed=42,
                max_history=500,
                ai_enabled=True,
                control_enabled=True,
                shap_enabled=False,
                critical_confirm_ticks=2,
                recovery_confirm_ticks=3,
            )
            app.state.machine_manager.register_machine(
                "CNC-SYNC",
                "Sync Mill",
                tick_interval_seconds=0.03,
                predictor_fn=_pred,
                shap_enabled=False,
            )
            client.post(
                "/api/v1/assignments",
                json={
                    "machine_id": "CNC-SYNC",
                    "worker_id": users["worker1"]["user_id"],
                    "technician_id": users["tech1"]["user_id"],
                },
                headers=mgr_h,
            )

            # Open 4 simultaneous WebSocket sessions (Manager, Assigned Worker1, Unassigned Worker2, Assigned Tech1)
            with (
                client.websocket_connect(f"/ws/machines?token={tokens['manager1']}") as ws_mgr,
                client.websocket_connect(f"/ws/machines?token={tokens['worker1']}") as ws_w1,
                client.websocket_connect(f"/ws/machines?token={tokens['worker2']}") as ws_w2,
                client.websocket_connect(f"/ws/machines?token={tokens['tech1']}") as ws_tech,
            ):
                init_mgr = ws_mgr.receive_json()
                init_w1 = ws_w1.receive_json()
                init_w2 = ws_w2.receive_json()
                init_tech = ws_tech.receive_json()
                self.assertEqual(len(init_mgr["data"]["machines"]), 1)
                self.assertEqual(len(init_w1["data"]["machines"]), 1)
                self.assertEqual(len(init_w2["data"]["machines"]), 0)  # Unassigned worker2 sees ZERO machines!
                self.assertEqual(len(init_tech["data"]["machines"]), 1)

                t0 = time.monotonic()
                async def _run_emg():
                    await app.state.machine_manager.start_machine("CNC-SYNC", max_ticks=2)
                    while app.state.machine_manager.is_task_running("CNC-SYNC"):
                        await asyncio.sleep(0.01)
                    await app.state.machine_manager._get_entry("CNC-SYNC").engine.cleanup_async(wait_timeout=1.0)

                client.portal.call(_run_emg)

                # Verify Manager, Worker1, and Tech1 receive emergency_shutdown within bounded sync window
                def _drain_until_event(ws, target: str) -> dict:
                    for _ in range(30):
                        msg = ws.receive_json()
                        if msg.get("event") == target:
                            return msg
                    raise AssertionError(f"Did not receive {target}")

                ev_mgr = _drain_until_event(ws_mgr, "emergency_shutdown")
                ev_w1 = _drain_until_event(ws_w1, "emergency_shutdown")
                ev_tech = _drain_until_event(ws_tech, "emergency_shutdown")
                latency = time.monotonic() - t0
                self.assertLess(latency, 3.0)
                self.assertTrue(ev_mgr["data"]["emergency_lockout"])
                self.assertTrue(ev_w1["data"]["emergency_lockout"])
                self.assertTrue(ev_tech["data"]["emergency_lockout"])

            # Verify persistent notifications: worker1, manager1, tech1 received CRITICAL notification; worker2 received NONE
            n_w1 = client.get("/api/v1/notifications?severity=CRITICAL", headers=wrk1_h).json()
            n_w2 = client.get("/api/v1/notifications", headers=wrk2_h).json()
            n_mgr = client.get("/api/v1/notifications?severity=CRITICAL", headers=mgr_h).json()
            n_tech = client.get("/api/v1/notifications?severity=CRITICAL", headers=tech_h).json()
            self.assertEqual(len(n_w1), 1)
            self.assertEqual(len(n_w2), 0)
            self.assertEqual(len(n_mgr), 1)
            self.assertEqual(len(n_tech), 1)

            # Worker2 cannot acknowledge worker1's notification (404)
            self.assertEqual(
                client.post(f"/api/v1/notifications/{n_w1[0]['notification_id']}/acknowledge", headers=wrk2_h).status_code,
                404,
            )

            # Independent acknowledgment: Worker1 acks -> Manager & Tech1 stay unacknowledged; lockout stays active!
            client.post(f"/api/v1/notifications/{n_w1[0]['notification_id']}/acknowledge", headers=wrk1_h)
            self.assertTrue(client.get("/api/v1/notifications", headers=wrk1_h).json()[0]["is_acknowledged"])
            self.assertFalse(client.get("/api/v1/notifications", headers=mgr_h).json()[0]["is_acknowledged"])
            self.assertFalse(client.get("/api/v1/notifications", headers=tech_h).json()[0]["is_acknowledged"])
            self.assertTrue(client.get("/api/v1/machines/CNC-SYNC", headers=mgr_h).json()["emergency_lockout"])

    def test_assignment_update_broadcasts_realtime_ws_event(self) -> None:
        app = create_app(warm_up_ml=False, broadcast_interval_seconds=0.05, db_path=":memory:", bootstrap_demo=False)
        with TestClient(app) as client:
            bootstrap_demo_users(app.state.db_manager, passwords_by_role=_PASSWORDS)
            mgr = client.post("/api/v1/auth/login", json={"username": "manager1", "password": _PASSWORDS["MANAGER"]}).json()
            w1 = client.post("/api/v1/auth/login", json={"username": "worker1", "password": _PASSWORDS["WORKER"]}).json()
            mgr_h = {"Authorization": f"Bearer {mgr['access_token']}"}
            client.post("/api/v1/machines", json={"machine_id": "CNC-ASGN", "machine_type": "M", "ai_enabled": False}, headers=mgr_h)

            with client.websocket_connect(f"/ws/machines?token={w1['access_token']}") as ws_w1:
                init_snap = ws_w1.receive_json()
                self.assertEqual(init_snap["data"]["machines"], [])

                res = client.post(
                    "/api/v1/assignments",
                    json={"machine_id": "CNC-ASGN", "worker_id": w1["user"]["user_id"]},
                    headers=mgr_h,
                )
                self.assertEqual(res.status_code, 201)
                ev = ws_w1.receive_json()
                self.assertEqual(ev["event"], "assignment_updated")
                self.assertEqual(ev["machine_id"], "CNC-ASGN")

    def test_manual_emergency_stop_does_not_create_duplicate_ai_incident_or_alert(self) -> None:
        app = create_app(warm_up_ml=False, broadcast_interval_seconds=0.02, db_path=":memory:", bootstrap_demo=False)
        with TestClient(app) as client:
            bootstrap_demo_users(app.state.db_manager, passwords_by_role=_PASSWORDS)
            mgr = client.post("/api/v1/auth/login", json={"username": "manager1", "password": _PASSWORDS["MANAGER"]}).json()
            mgr_h = {"Authorization": f"Bearer {mgr['access_token']}"}
            client.post("/api/v1/machines", json={"machine_id": "CNC-DUP", "machine_type": "M", "ai_enabled": False}, headers=mgr_h)
            client.post("/api/v1/machines/CNC-DUP/start", headers=mgr_h)
            emg = client.post("/api/v1/machines/CNC-DUP/stop", json={"emergency": True, "stop_task": True, "reason": "Drill"}, headers=mgr_h)
            self.assertEqual(emg.status_code, 200)

            # Give broadcaster several cycles to ensure no duplicate AI request/alert is created
            async def _wait_poll():
                await asyncio.sleep(0.12)

            client.portal.call(_wait_poll)
            reqs = client.get("/api/v1/maintenance/requests?machine_id=CNC-DUP", headers=mgr_h).json()
            crit_notifs = client.get("/api/v1/notifications?severity=CRITICAL&machine_id=CNC-DUP", headers=mgr_h).json()
            self.assertEqual(len(reqs), 1)
            self.assertEqual(reqs[0]["issue_category"], "MANUAL_EMERGENCY_STOP")
            self.assertEqual(len(crit_notifs), 1)
