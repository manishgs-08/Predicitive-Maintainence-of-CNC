"""WebSocket communication, backpressure, concurrency, and shutdown tests."""

from __future__ import annotations

import asyncio
import unittest

from fastapi.testclient import TestClient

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
        app = create_app(warm_up_ml=False, broadcast_interval_seconds=0.02)
        with TestClient(app) as client:
            manager = app.state.machine_manager
            manager.register_machine(
                "CNC-WS-1",
                "WS Mill 1",
                tick_interval_seconds=0.05,
                predictor_fn=_mock_emg_predictor([10.0, 88.0]),
                explainer_fn=_mock_explainer,
            )

            # Unknown per-machine WebSocket closes cleanly with 4404.
            with self.assertRaises(Exception):
                with client.websocket_connect("/ws/machines/CNC-UNKNOWN") as ws_bad:
                    ws_bad.receive_json()

            # Multiple simultaneous clients on fleet and single-machine endpoints.
            with (
                client.websocket_connect("/ws/machines") as ws_fleet_1,
                client.websocket_connect("/ws/machines") as ws_fleet_2,
                client.websocket_connect("/ws/machines/CNC-WS-1") as ws_single,
            ):
                init1 = ws_fleet_1.receive_json()
                init2 = ws_fleet_2.receive_json()
                init_single = ws_single.receive_json()

                self.assertEqual(init1["event"], "initial_snapshot")
                self.assertEqual(init2["event"], "initial_snapshot")
                self.assertEqual(init_single["event"], "initial_snapshot")
                self.assertEqual(init_single["machine_id"], "CNC-WS-1")
                self.assertEqual(app.state.websocket_manager.client_count, 3)

                # Trigger emergency shutdown via deterministic ticks.
                async def _run_two_ticks():
                    await manager.start_machine("CNC-WS-1", max_ticks=2)
                    while manager.is_task_running("CNC-WS-1"):
                        await asyncio.sleep(0.01)
                    await manager._get_entry("CNC-WS-1").engine.cleanup_async(
                        wait_timeout=1.0
                    )

                client.portal.call(_run_two_ticks)

                # Collect emitted events deterministically until emergency_shutdown arrives.
                events_seen: list[str] = []
                for _ in range(15):
                    msg = ws_fleet_1.receive_json()
                    events_seen.append(msg["event"])
                    if msg["event"] == "emergency_shutdown":
                        self.assertEqual(msg["machine_id"], "CNC-WS-1")
                        self.assertTrue(msg["data"]["emergency_lockout"])
                        break
                self.assertIn("emergency_shutdown", events_seen)

                # Second fleet client also received updates independently.
                msg2 = ws_fleet_2.receive_json()
                self.assertIn("event", msg2)

                # Single-machine client receives only CNC-WS-1 events.
                msg_single = ws_single.receive_json()
                self.assertEqual(msg_single["machine_id"], "CNC-WS-1")

            # After clients disconnect, client count drops back to 0 cleanly.
            async def _wait_disconnect():
                for _ in range(20):
                    if app.state.websocket_manager.client_count == 0:
                        return
                    await asyncio.sleep(0.01)

            client.portal.call(_wait_disconnect)
            self.assertEqual(app.state.websocket_manager.client_count, 0)

    def test_slow_websocket_client_backpressure_and_shutdown_cleanup(self) -> None:
        app = create_app(warm_up_ml=False, broadcast_interval_seconds=0.02)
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
                conn = await ws_mgr.connect(slow_ws, machine_id=None)  # type: ignore[arg-type]
                # Flood > maxsize (32) messages; must never block or raise QueueFull.
                for idx in range(80):
                    await ws_mgr.emit_event(
                        "telemetry_update", "CNC-BP", {"tick_count": idx}
                    )
                self.assertLessEqual(conn.queue.qsize(), 32)
                await ws_mgr.disconnect(conn)

            client.portal.call(_exercise_backpressure)
            self.assertEqual(ws_mgr.client_count, 0)

        # Lifespan shutdown stops broadcaster cleanly.
        self.assertIsNone(app.state.websocket_manager._broadcaster_task)


if __name__ == "__main__":
    unittest.main()
