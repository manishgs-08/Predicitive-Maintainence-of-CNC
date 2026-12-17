"""WebSocket communication, authentication, backpressure, concurrency, and shutdown tests."""

from __future__ import annotations

import asyncio
import time
import unittest

from fastapi.testclient import TestClient

from backend.database.initialization import bootstrap_demo_users
from backend.main import create_app


def _mock_emg_predictor(probs: list[float]):
    idx = 0

    def _predict(_readings: dict) -> dict:
        nonlocal idx
        p = probs[min(idx, len(probs) - 1)]
        idx += 1
        return {
            "prediction": 1 if p >= 50.0 else 0,
            "failure_probability": p,
            "status": "FAILURE DETECTED" if p >= 50.0 else "NORMAL",
        }

    return _predict


def _mock_explainer(readings: dict) -> dict:
    return {
        "base_value": -2.0,
        "model_margin": 1.0,
        "shap_probability": 73.11,
        "contributions": [
            {
                "feature": "Torque [Nm]",
                "value": readings["Torque [Nm]"],
                "shap_value": 1.5,
                "abs_shap_value": 1.5,
                "direction": "increases_risk",
                "impact_share_pct": 80.0,
                "impact_level": "high",
            }
        ],
        "top_contributors": [
            {
                "feature": "Torque [Nm]",
                "value": readings["Torque [Nm]"],
                "shap_value": 1.5,
                "abs_shap_value": 1.5,
                "direction": "increases_risk",
                "impact_share_pct": 80.0,
                "impact_level": "high",
            }
        ],
        "raw_encoded_contributions": {},
        "disclaimer": "Mock explanation",
    }


class TestBackendWebSockets(unittest.TestCase):
    def test_fleet_and_single_machine_websocket_streams_and_events(self) -> None:
        app = create_app(
            warm_up_ml=False,
            broadcast_interval_seconds=0.02,
            db_path=":memory:",
            bootstrap_demo=False,
        )
        with TestClient(app) as client:
            bootstrap_demo_users(app.state.db_manager, passwords_by_role={"MANAGER": "mgr-pass", "WORKER": "wrk-pass", "TECHNICIAN": "tech-pass"})
            login = client.post("/api/v1/auth/login", json={"username": "manager1", "password": "mgr-pass"})
            token = login.json()["access_token"]

            manager = app.state.machine_manager
            app.state.machines_repo.upsert_machine(
                machine_id="CNC-WS-1",
                machine_name="WS Mill 1",
                machine_type="M",
                scenario="normal",
                tick_interval=0.05,
                seed=42,
                max_history=500,
                ai_enabled=True,
                control_enabled=True,
                shap_enabled=True,
                critical_confirm_ticks=2,
                recovery_confirm_ticks=3,
            )
            manager.register_machine(
                "CNC-WS-1",
                "WS Mill 1",
                tick_interval_seconds=0.05,
                predictor_fn=_mock_emg_predictor([10.0, 88.0]),
                explainer_fn=_mock_explainer,
            )

            # Unauthenticated WebSocket rejected
            with self.assertRaises(Exception):
                with client.websocket_connect("/ws/machines") as ws_unauth:
                    ws_unauth.receive_json()

            # Unknown per-machine WebSocket closes cleanly with 4404.
            with self.assertRaises(Exception):
                with client.websocket_connect(f"/ws/machines/CNC-UNKNOWN?token={token}") as ws_bad:
                    ws_bad.receive_json()

            # Multiple simultaneous authenticated clients on fleet and single-machine endpoints.
            with (
                client.websocket_connect(f"/ws/machines?token={token}") as ws_fleet_1,
                client.websocket_connect(f"/ws/machines?token={token}") as ws_fleet_2,
                client.websocket_connect(f"/ws/machines/CNC-WS-1?token={token}") as ws_single,
            ):
                init1 = ws_fleet_1.receive_json()
                init2 = ws_fleet_2.receive_json()
                init_single = ws_single.receive_json()

                self.assertEqual(init1["event"], "initial_snapshot")
                self.assertEqual(init2["event"], "initial_snapshot")
                self.assertEqual(init_single["event"], "initial_snapshot")
                self.assertEqual(init_single["machine_id"], "CNC-WS-1")
                self.assertEqual(app.state.websocket_manager.client_count, 3)

                async def _run_two_ticks():
                    await manager.start_machine("CNC-WS-1", max_ticks=2)
                    while manager.is_task_running("CNC-WS-1"):
                        await asyncio.sleep(0.01)
                    await manager._get_entry("CNC-WS-1").engine.cleanup_async(wait_timeout=1.0)

                client.portal.call(_run_two_ticks)

                events_seen: list[str] = []
                for _ in range(25):
                    msg = ws_fleet_1.receive_json()
                    events_seen.append(msg["event"])
                    if msg["event"] == "emergency_shutdown":
                        self.assertEqual(msg["machine_id"], "CNC-WS-1")
                        self.assertTrue(msg["data"]["emergency_lockout"])
                        break
                self.assertIn("emergency_shutdown", events_seen)

                msg2 = ws_fleet_2.receive_json()
                self.assertIn("event", msg2)

                msg_single = ws_single.receive_json()
                self.assertEqual(msg_single["machine_id"], "CNC-WS-1")

            async def _wait_disconnect():
                for _ in range(20):
                    if app.state.websocket_manager.client_count == 0:
                        return
                    await asyncio.sleep(0.01)

            client.portal.call(_wait_disconnect)
            self.assertEqual(app.state.websocket_manager.client_count, 0)

    def test_slow_websocket_client_backpressure_and_shutdown_cleanup(self) -> None:
        app = create_app(
            warm_up_ml=False,
            broadcast_interval_seconds=0.02,
            db_path=":memory:",
            bootstrap_demo=False,
        )
        with TestClient(app) as client:
            ws_mgr = app.state.websocket_manager

            class _SlowWebSocket:
                def __init__(self) -> None:
                    self.accepted = False
                    self.closed = False
                    self.sent: list[dict] = []

                async def accept(self) -> None:
                    self.accepted = True

                async def send_json(self, data: dict) -> None:
                    await asyncio.sleep(0.05)
                    self.sent.append(data)

                async def close(self, code: int = 1000, reason: str = "") -> None:
                    self.closed = True

            slow_ws = _SlowWebSocket()

            async def _exercise_backpressure():
                conn = await ws_mgr.connect(
                    slow_ws,  # type: ignore[arg-type]
                    user={"user_id": "mgr-1", "username": "manager1", "role": "MANAGER"},
                    machine_id=None,
                )
                for idx in range(80):
                    await ws_mgr.emit_event("telemetry_update", "CNC-BP", {"tick_count": idx})
                self.assertLessEqual(conn.queue.qsize(), 32)
                await ws_mgr.disconnect(conn)

            client.portal.call(_exercise_backpressure)
            self.assertEqual(ws_mgr.client_count, 0)

        self.assertIsNone(app.state.websocket_manager._broadcaster_task)

    def test_ws_ticket_expiration_replay_revocation_and_role_filtering(self) -> None:
        from backend.database.initialization import bootstrap_demo_users

        app = create_app(
            warm_up_ml=False,
            broadcast_interval_seconds=0.02,
            db_path=":memory:",
            bootstrap_demo=False,
        )
        with TestClient(app) as client:
            bootstrap_demo_users(
                app.state.db_manager,
                passwords_by_role={"MANAGER": "pw1234", "WORKER": "pw2345", "TECHNICIAN": "pw3456"},
            )
            mgr_login = client.post("/api/v1/auth/login", json={"username": "manager1", "password": "pw1234"}).json()
            w1_login = client.post("/api/v1/auth/login", json={"username": "worker1", "password": "pw2345"}).json()
            w2_login = client.post("/api/v1/auth/login", json={"username": "worker2", "password": "pw2345"}).json()
            mgr_h = {"Authorization": f"Bearer {mgr_login['access_token']}"}
            w1_h = {"Authorization": f"Bearer {w1_login['access_token']}"}
            w2_h = {"Authorization": f"Bearer {w2_login['access_token']}"}

            # Register two machines, assign only CNC-T1 to worker1
            for mid in ("CNC-T1", "CNC-T2"):
                self.assertEqual(
                    client.post(
                        "/api/v1/machines",
                        json={"machine_id": mid, "machine_type": "M", "ai_enabled": False},
                        headers=mgr_h,
                    ).status_code,
                    201,
                )
            self.assertEqual(
                client.post(
                    "/api/v1/assignments",
                    json={"machine_id": "CNC-T1", "worker_id": w1_login["user"]["user_id"]},
                    headers=mgr_h,
                ).status_code,
                201,
            )

            # 1) Valid ticket works & role-based filtering restricts worker snapshots
            t_mgr = client.post("/api/v1/auth/ws-ticket", headers=mgr_h).json()["ticket"]
            t_w1 = client.post("/api/v1/auth/ws-ticket", headers=w1_h).json()["ticket"]
            t_w2 = client.post("/api/v1/auth/ws-ticket", headers=w2_h).json()["ticket"]

            with (
                client.websocket_connect(f"/ws/machines?ticket={t_mgr}") as ws_mgr,
                client.websocket_connect(f"/ws/machines?ticket={t_w1}") as ws_w1,
                client.websocket_connect(f"/ws/machines?ticket={t_w2}") as ws_w2,
            ):
                snap_mgr = ws_mgr.receive_json()
                snap_w1 = ws_w1.receive_json()
                snap_w2 = ws_w2.receive_json()
                self.assertEqual(snap_mgr["event"], "initial_snapshot")
                self.assertEqual({m["machine_id"] for m in snap_mgr["data"]["machines"]}, {"CNC-T1", "CNC-T2"})
                self.assertEqual([m["machine_id"] for m in snap_w1["data"]["machines"]], ["CNC-T1"])
                self.assertEqual(snap_w2["data"]["machines"], [])

            # 2) Replay of already-consumed ticket rejected
            with self.assertRaises(Exception):
                with client.websocket_connect(f"/ws/machines?ticket={t_mgr}") as ws_replay:
                    ws_replay.receive_json()

            # 3) Expired ticket rejected
            app.state.auth_service.ws_ticket_store.ttl_seconds = 0.01
            t_exp = client.post("/api/v1/auth/ws-ticket", headers=mgr_h).json()["ticket"]
            time.sleep(0.03)
            with self.assertRaises(Exception):
                with client.websocket_connect(f"/ws/machines?ticket={t_exp}") as ws_exp:
                    ws_exp.receive_json()
            app.state.auth_service.ws_ticket_store.ttl_seconds = 30.0

            # 4) Session revocation via logout invalidates pre-issued ticket & active session
            t_revoked = client.post("/api/v1/auth/ws-ticket", headers=w1_h).json()["ticket"]
            self.assertEqual(client.post("/api/v1/auth/logout", headers=w1_h).status_code, 204)
            self.assertEqual(client.post("/api/v1/auth/ws-ticket", headers=w1_h).status_code, 401)
            with self.assertRaises(Exception):
                with client.websocket_connect(f"/ws/machines?ticket={t_revoked}") as ws_rev:
                    ws_rev.receive_json()

            # 5) Active WS connection closes cleanly after underlying session logout
            w1_relogin = client.post("/api/v1/auth/login", json={"username": "worker1", "password": "pw2345"}).json()
            w1_h2 = {"Authorization": f"Bearer {w1_relogin['access_token']}"}
            t_active = client.post("/api/v1/auth/ws-ticket", headers=w1_h2).json()["ticket"]
            with client.websocket_connect(f"/ws/machines?ticket={t_active}") as ws_live:
                ws_live.receive_json()
                self.assertEqual(client.post("/api/v1/auth/logout", headers=w1_h2).status_code, 204)
                client.portal.call(app.state.websocket_manager._validate_active_sessions)
                with self.assertRaises(Exception):
                    ws_live.receive_json()


if __name__ == "__main__":
    unittest.main()
