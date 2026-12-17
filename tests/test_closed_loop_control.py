"""Phase 5 tests for closed-loop AI control, hysteresis, safety, and event history."""

from __future__ import annotations

import asyncio
import math
import threading
import time
import unittest

from simulation import (
    CNCMachine,
    InvalidStateTransitionError,
    MachineManager,
    MachineState,
    SensorGenerator,
    SimulationScenario,
    SingleMachineSimulationEngine,
)
from src.control_system import (
    ClosedLoopController,
    determine_machine_action,
    validate_failure_probability,
)


def _mock_predictor_from_sequence(probs: list[float | None | Exception]):
    """Build a deterministic predictor returning probabilities from a fixed sequence."""
    idx = 0

    def _predict(_readings: dict) -> dict:
        nonlocal idx
        item = probs[min(idx, len(probs) - 1)]
        idx += 1
        if isinstance(item, Exception):
            raise item
        if item is None:
            return {"prediction": 0, "status": "NORMAL"}  # missing failure_probability
        return {
            "prediction": 1 if item >= 50.0 else 0,
            "failure_probability": item,
            "status": "FAILURE DETECTED" if item >= 50.0 else "NORMAL",
        }

    return _predict


def _fast_mock_explainer(readings: dict) -> dict:
    return {
        "base_value": -3.0,
        "model_margin": -2.0,
        "shap_probability": 11.92,
        "contributions": [
            {
                "feature": "Torque [Nm]",
                "value": readings["Torque [Nm]"],
                "shap_value": 0.6,
                "abs_shap_value": 0.6,
                "direction": "increases_risk",
                "impact_share_pct": 60.0,
                "impact_level": "high",
            }
        ],
        "top_contributors": [
            {
                "feature": "Torque [Nm]",
                "value": readings["Torque [Nm]"],
                "shap_value": 0.6,
                "abs_shap_value": 0.6,
                "direction": "increases_risk",
                "impact_share_pct": 60.0,
                "impact_level": "high",
            }
        ],
        "raw_encoded_contributions": {},
        "disclaimer": "Mock SHAP explanation",
    }


class TestThresholdAndValidation(unittest.TestCase):
    def test_threshold_ranges_and_exact_boundaries(self) -> None:
        cases = [
            (0.0, "NORMAL", "100%", False),
            (19.99, "NORMAL", "100%", False),
            (20.0, "WARNING", "100%", True),
            (49.99, "WARNING", "100%", True),
            (50.0, "CRITICAL", "50%", True),
            (79.99, "CRITICAL", "50%", True),
            (80.0, "EMERGENCY", "0%", True),
            (100.0, "EMERGENCY", "0%", True),
        ]
        for prob, expected_status, expected_speed, expected_maint in cases:
            res = determine_machine_action(prob)
            self.assertEqual(res["status"], expected_status, f"Failed for {prob}")
            self.assertEqual(res["speed_recommendation"], expected_speed)
            self.assertEqual(res["maintenance_required"], expected_maint)

    def test_invalid_failure_probabilities_rejected(self) -> None:
        invalid_values = [
            None,
            True,
            False,
            "not-a-number",
            float("nan"),
            float("inf"),
            float("-inf"),
            -0.01,
            100.01,
        ]
        for bad in invalid_values:
            with self.assertRaises(ValueError):
                validate_failure_probability(bad)
            with self.assertRaises(ValueError):
                determine_machine_action(bad)  # type: ignore[arg-type]

    def test_controller_handles_missing_invalid_and_stale_predictions(self) -> None:
        machine = CNCMachine("CNC-VAL", "Validator Mill")
        machine.start()
        controller = ClosedLoopController(prediction_failure_slow_ticks=2)

        # 1) Missing prediction -> UNKNOWN, never NORMAL, holds with maintenance flag.
        d1 = controller.evaluate_and_apply(machine, None)
        self.assertEqual(d1["risk_level"], "UNKNOWN")
        self.assertEqual(d1["executed_action"], "PREDICTION_FAULT_HOLD")
        self.assertTrue(machine.maintenance_required)
        self.assertEqual(machine.current_status, MachineState.RUNNING)

        # 2) Second consecutive invalid/stale prediction -> conservative slowdown.
        d2 = controller.evaluate_and_apply(
            machine,
            {"failure_probability": 5.0},
            prediction_tick=1,
            current_tick=5,
        )
        self.assertEqual(d2["risk_level"], "UNKNOWN")
        self.assertEqual(d2["executed_action"], "FAILSAFE_REDUCE_SPEED")
        self.assertEqual(machine.current_status, MachineState.SLOWED)
        self.assertTrue(machine.maintenance_required)

        # 3) Explicit stale timestamp & NaN also rejected safely.
        d3 = controller.evaluate_and_apply(
            machine,
            {"failure_probability": 10.0},
            prediction_timestamp=10.0,
            now_monotonic=100.0,
        )
        self.assertEqual(d3["risk_level"], "UNKNOWN")
        d4 = controller.evaluate_and_apply(machine, {"failure_probability": math.nan})
        self.assertEqual(d4["risk_level"], "UNKNOWN")


class TestSingleMachineClosedLoopBehavior(unittest.TestCase):
    def test_normal_warning_slowdown_recovery_and_anti_oscillation(self) -> None:
        machine = CNCMachine("CNC-CTL", "Control Mill", machine_type="M")
        machine.start()

        # Sequence:
        # 1: 10% (NORMAL) -> RUNNING
        # 2: 35% (WARNING) -> RUNNING + maintenance_required
        # 3: 60% (CRITICAL 1/2) -> still RUNNING (hysteresis prevents single-spike flip)
        # 4: 15% (NORMAL) -> resets critical streak, stays RUNNING
        # 5: 62% (CRITICAL 1/2) -> RUNNING
        # 6: 65% (CRITICAL 2/2) -> transitions to SLOWED (50%)
        # 7: 10% (NORMAL 1/3) -> stays SLOWED
        # 8: 25% (WARNING) -> resets recovery streak, stays SLOWED
        # 9,10,11: 10% (NORMAL 1/3, 2/3, 3/3) -> resumes RUNNING
        probs = [10.0, 35.0, 60.0, 15.0, 62.0, 65.0, 10.0, 25.0, 10.0, 10.0, 10.0]
        engine = SingleMachineSimulationEngine(
            machine=machine,
            sensor_generator=SensorGenerator(seed=7),
            scenario=SimulationScenario.NORMAL,
            predictor_fn=_mock_predictor_from_sequence(probs),
            explainer_fn=_fast_mock_explainer,
            control_enabled=True,
            controller=ClosedLoopController(
                critical_confirm_ticks=2, recovery_confirm_ticks=3
            ),
        )

        # Tick 1: NORMAL
        s1 = engine.step()
        self.assertEqual(s1["status"]["current_status"], "RUNNING")
        self.assertFalse(s1["status"]["maintenance_required"])

        # Tick 2: WARNING
        s2 = engine.step()
        self.assertEqual(s2["status"]["current_status"], "RUNNING")
        self.assertEqual(s2["status"]["current_risk_level"], "WARNING")
        self.assertTrue(s2["status"]["maintenance_required"])

        # Tick 3-4: Single CRITICAL spike followed by NORMAL -> no oscillation!
        s3 = engine.step()
        self.assertEqual(s3["status"]["current_status"], "RUNNING")
        s4 = engine.step()
        self.assertEqual(s4["status"]["current_status"], "RUNNING")

        # Tick 5-6: Two consecutive CRITICAL readings -> SLOWED
        s5 = engine.step()
        self.assertEqual(s5["status"]["current_status"], "RUNNING")
        running_speed = s5["readings"]["Rotational speed [rpm]"]
        s6 = engine.step()
        self.assertEqual(s6["status"]["current_status"], "SLOWED")
        self.assertEqual(s6["status"]["speed_factor"], 0.5)

        # Step once more in SLOWED (Tick 7: NORMAL 1/3) and check reduced speed sensors
        s7 = engine.step()
        self.assertEqual(s7["status"]["current_status"], "SLOWED")
        self.assertLess(s7["readings"]["Rotational speed [rpm]"], running_speed * 0.75)

        # Tick 8: WARNING resets recovery streak -> stays SLOWED
        s8 = engine.step()
        self.assertEqual(s8["status"]["current_status"], "SLOWED")

        # Ticks 9-11: 3 consecutive NORMAL -> resumes RUNNING
        s9 = engine.step()
        s10 = engine.step()
        self.assertEqual(s9["status"]["current_status"], "SLOWED")
        self.assertEqual(s10["status"]["current_status"], "SLOWED")
        s11 = engine.step()
        self.assertEqual(s11["status"]["current_status"], "RUNNING")
        self.assertEqual(s11["status"]["speed_factor"], 1.0)

    def test_immediate_emergency_lockout_tool_wear_and_recovery(self) -> None:
        machine = CNCMachine("CNC-EMG", "Emergency Mill", machine_type="H")
        machine.start()
        engine = SingleMachineSimulationEngine(
            machine=machine,
            sensor_generator=SensorGenerator(seed=12),
            scenario=SimulationScenario.INCREASING_TOOL_WEAR,
            predictor_fn=_mock_predictor_from_sequence([12.0, 88.5, 5.0, 5.0]),
            explainer_fn=_fast_mock_explainer,
            control_enabled=True,
            controller=ClosedLoopController(critical_confirm_ticks=2),
        )

        # Tick 1: normal machining builds tool wear
        engine.step()
        self.assertEqual(machine.current_status, MachineState.RUNNING)
        self.assertGreater(machine.tool_wear, 0.0)

        # Tick 2: EMERGENCY (>= 80%) triggers immediately with zero hysteresis delay!
        snap2 = engine.step()
        self.assertEqual(machine.current_status, MachineState.STOPPED)
        self.assertTrue(machine.emergency_lockout)
        self.assertTrue(machine.maintenance_required)
        self.assertEqual(machine.rotational_speed, 0.0)
        self.assertEqual(machine.torque, 0.0)
        self.assertEqual(snap2["control_decision"]["executed_action"], "EMERGENCY_STOP")
        wear_at_stop = machine.tool_wear

        # Unauthorized restart must fail while lockout is active.
        with self.assertRaises(InvalidStateTransitionError):
            machine.start()

        # Subsequent ticks (even with 5% NORMAL predictions) must NOT auto-restart,
        # must preserve EMERGENCY risk status while locked out, and must preserve tool wear.
        engine.step()
        engine.step()
        self.assertEqual(machine.current_status, MachineState.STOPPED)
        self.assertTrue(machine.emergency_lockout)
        self.assertEqual(machine.current_risk_level, "EMERGENCY")
        self.assertEqual(machine.rotational_speed, 0.0)
        self.assertEqual(machine.tool_wear, wear_at_stop)

        # Maintenance without reset_tool_wear preserves accumulated tool wear.
        machine.enter_maintenance()
        machine.approve_recovery(
            notes="Inspected spindle only", reset_tool_wear=False, authorized_by="tech-1"
        )
        self.assertEqual(machine.current_status, MachineState.IDLE)
        self.assertFalse(machine.emergency_lockout)
        self.assertEqual(machine.tool_wear, wear_at_stop)

        # Explicit tool replacement resets tool wear.
        machine.enter_maintenance()
        machine.approve_recovery(
            notes="Replaced cutting insert", reset_tool_wear=True, authorized_by="tech-1"
        )
        self.assertEqual(machine.tool_wear, 0.0)
        self.assertEqual(machine.start(), MachineState.RUNNING)

    def test_control_history_deduplication_and_bounding(self) -> None:
        machine = CNCMachine("CNC-HIST", "History Mill")
        machine.start()
        engine = SingleMachineSimulationEngine(
            machine=machine,
            sensor_generator=SensorGenerator(seed=5),
            predictor_fn=_mock_predictor_from_sequence(
                [10.0, 10.0, 10.0, 10.0, 30.0, 30.0, 85.0]
            ),
            explainer_fn=_fast_mock_explainer,
            max_history=3,
            control_enabled=True,
        )

        for _ in range(7):
            engine.step()

        # Ticks 1..4 had identical NORMAL/CONTINUE_NORMAL -> only 1 event recorded.
        # Tick 5..6 had WARNING/WARN_MAINTENANCE -> 1 event recorded.
        # Tick 7 had EMERGENCY_STOP -> 1 event recorded.
        self.assertEqual(len(engine.control_history), 3)
        actions = [e["executed_action"] for e in engine.control_history]
        self.assertEqual(actions, ["CONTINUE_NORMAL", "WARN_MAINTENANCE", "EMERGENCY_STOP"])

        latest_evt = engine.control_history[-1]
        required_keys = {
            "event_id",
            "machine_id",
            "tick_count",
            "timestamp",
            "failure_probability",
            "risk_level",
            "previous_state",
            "new_state",
            "recommended_action",
            "executed_action",
            "reason",
            "shap_status",
            "shap_reference",
            "emergency_lockout",
        }
        self.assertTrue(required_keys.issubset(latest_evt.keys()))
        self.assertEqual(latest_evt["machine_id"], "CNC-HIST")
        self.assertEqual(latest_evt["shap_status"], "available")
        self.assertTrue(latest_evt["emergency_lockout"])

        # Verify bounded growth under max_history=3 when adding more events.
        machine.enter_maintenance()
        engine.record_manual_control_event(
            previous_state="STOPPED",
            new_state="MAINTENANCE",
            executed_action="ENTER_MAINTENANCE",
            recommended_action="Inspect",
            reason="Manual check",
        )
        self.assertEqual(len(engine.control_history), 3)


class TestMultiMachineClosedLoopAsync(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.manager = MachineManager()

    async def asyncTearDown(self) -> None:
        await self.manager.shutdown()

    async def test_independent_control_emergency_isolation_and_lockout_recovery(self) -> None:
        self.manager.register_machine(
            "CNC-NORM",
            "Normal Mill",
            tick_interval_seconds=0.01,
            predictor_fn=_mock_predictor_from_sequence([8.0]),
            explainer_fn=_fast_mock_explainer,
        )
        self.manager.register_machine(
            "CNC-SLOW",
            "Critical Mill",
            tick_interval_seconds=0.01,
            predictor_fn=_mock_predictor_from_sequence([62.0]),
            explainer_fn=_fast_mock_explainer,
            critical_confirm_ticks=2,
        )
        self.manager.register_machine(
            "CNC-EMG",
            "Emergency Mill",
            tick_interval_seconds=0.01,
            predictor_fn=_mock_predictor_from_sequence([91.0]),
            explainer_fn=_fast_mock_explainer,
        )

        await asyncio.gather(
            self.manager.start_machine("CNC-NORM"),
            self.manager.start_machine("CNC-SLOW"),
            self.manager.start_machine("CNC-EMG"),
        )
        await asyncio.sleep(0.08)

        s_norm = self.manager.get_machine_status("CNC-NORM")
        s_slow = self.manager.get_machine_status("CNC-SLOW")
        s_emg = self.manager.get_machine_status("CNC-EMG")

        self.assertEqual(s_norm["current_status"], "RUNNING")
        self.assertFalse(s_norm["emergency_lockout"])

        self.assertEqual(s_slow["current_status"], "SLOWED")
        self.assertEqual(s_slow["speed_factor"], 0.5)
        self.assertFalse(s_slow["emergency_lockout"])

        self.assertEqual(s_emg["current_status"], "STOPPED")
        self.assertTrue(s_emg["emergency_lockout"])
        self.assertEqual(s_emg["rotational_speed"], 0.0)

        # Unauthorized start on locked-out CNC-EMG fails while others continue running.
        with self.assertRaises(InvalidStateTransitionError):
            await self.manager.start_machine("CNC-EMG")

        # Independent control histories per machine.
        hist_norm = self.manager.get_control_history("CNC-NORM")
        hist_emg = self.manager.get_control_history("CNC-EMG")
        self.assertTrue(all(e["machine_id"] == "CNC-NORM" for e in hist_norm))
        self.assertTrue(all(e["machine_id"] == "CNC-EMG" for e in hist_emg))
        self.assertTrue(any(e["executed_action"] == "EMERGENCY_STOP" for e in hist_emg))
        self.assertFalse(any(e["executed_action"] == "EMERGENCY_STOP" for e in hist_norm))

        # Authorized maintenance + recovery unlocks CNC-EMG cleanly.
        await self.manager.enter_maintenance("CNC-EMG")
        await self.manager.approve_recovery(
            "CNC-EMG", notes="Cleared jam", reset_tool_wear=True, authorized_by="lead-op"
        )
        s_recovered = self.manager.get_machine_status("CNC-EMG")
        self.assertEqual(s_recovered["current_status"], "IDLE")
        self.assertFalse(s_recovered["emergency_lockout"])

    async def test_slow_and_failing_shap_do_not_delay_emergency_or_block_others(self) -> None:
        shap_entered = threading.Event()
        release_shap = threading.Event()
        emg_stopped = asyncio.Event()
        other_ready = asyncio.Event()

        def blocking_shap(readings: dict) -> dict:
            shap_entered.set()
            release_shap.wait(timeout=5.0)
            return _fast_mock_explainer(readings)

        def broken_shap(_readings: dict) -> dict:
            raise RuntimeError("SHAP explainer crashed")

        def on_emg_tick(snap: dict) -> None:
            if snap["status"]["current_status"] == "STOPPED":
                emg_stopped.set()

        def on_other_tick(snap: dict) -> None:
            if snap["status"]["tick_count"] >= 3:
                other_ready.set()

        self.manager.register_machine(
            "CNC-SLOW-SHAP",
            "Slow SHAP Emergency",
            tick_interval_seconds=0.01,
            predictor_fn=_mock_predictor_from_sequence([92.0]),
            explainer_fn=blocking_shap,
            on_tick=on_emg_tick,
        )
        self.manager.register_machine(
            "CNC-BROKEN-SHAP",
            "Broken SHAP Emergency",
            tick_interval_seconds=0.01,
            predictor_fn=_mock_predictor_from_sequence([88.0]),
            explainer_fn=broken_shap,
        )
        self.manager.register_machine(
            "CNC-OTHER",
            "Healthy Peer",
            tick_interval_seconds=0.005,
            predictor_fn=_mock_predictor_from_sequence([5.0]),
            explainer_fn=_fast_mock_explainer,
            on_tick=on_other_tick,
        )

        try:
            await asyncio.gather(
                self.manager.start_machine("CNC-SLOW-SHAP"),
                self.manager.start_machine("CNC-BROKEN-SHAP"),
                self.manager.start_machine("CNC-OTHER"),
            )

            entered = await asyncio.to_thread(shap_entered.wait, 2.0)
            self.assertTrue(entered)

            # Emergency shutdown MUST complete immediately even while SHAP is still blocked!
            await asyncio.wait_for(emg_stopped.wait(), timeout=1.0)
            await asyncio.wait_for(other_ready.wait(), timeout=1.0)

            s_slow_shap = self.manager.get_machine_status("CNC-SLOW-SHAP")
            self.assertEqual(s_slow_shap["current_status"], "STOPPED")
            self.assertTrue(s_slow_shap["emergency_lockout"])
        finally:
            release_shap.set()

        await asyncio.sleep(0.05)
        s_broken = self.manager.get_machine_status("CNC-BROKEN-SHAP")
        self.assertEqual(s_broken["current_status"], "STOPPED")
        self.assertTrue(s_broken["emergency_lockout"])
        self.assertIn("SHAP explainer crashed", s_broken["last_explanation_error"] or "")

        # Verify clean shutdown cancels/cleans up all simulation and SHAP tasks.
        await self.manager.shutdown()
        for mid in ("CNC-SLOW-SHAP", "CNC-BROKEN-SHAP", "CNC-OTHER"):
            entry = self.manager._machines[mid]
            self.assertTrue(entry.task is None or entry.task.done())
            self.assertTrue(
                entry.engine._shap_task is None or entry.engine._shap_task.done()
            )

    async def test_prediction_failure_isolation_and_concurrent_start_stop(self) -> None:
        self.manager.register_machine(
            "CNC-PRED-ERR",
            "Broken Predictor",
            tick_interval_seconds=0.01,
            predictor_fn=_mock_predictor_from_sequence([RuntimeError("Model fault")]),
            explainer_fn=_fast_mock_explainer,
        )
        self.manager.register_machine(
            "CNC-HEALTHY",
            "Healthy Peer",
            tick_interval_seconds=0.01,
            predictor_fn=_mock_predictor_from_sequence([12.0]),
            explainer_fn=_fast_mock_explainer,
        )

        await asyncio.gather(
            self.manager.start_machine("CNC-PRED-ERR"),
            self.manager.start_machine("CNC-HEALTHY"),
        )
        await asyncio.sleep(0.06)

        err_status = self.manager.get_machine_status("CNC-PRED-ERR")
        ok_status = self.manager.get_machine_status("CNC-HEALTHY")

        # Prediction failure must never be treated as NORMAL and triggers conservative slowdown.
        self.assertEqual(err_status["current_risk_level"], "UNKNOWN")
        self.assertTrue(err_status["maintenance_required"])
        self.assertEqual(err_status["current_status"], "SLOWED")
        self.assertTrue(err_status["task_running"])

        self.assertEqual(ok_status["current_status"], "RUNNING")
        self.assertEqual(ok_status["current_risk_level"], "NORMAL")

        # Concurrent stop and remove operations complete cleanly without affecting peers.
        await self.manager.stop_machine("CNC-PRED-ERR", stop_task=True)
        self.assertFalse(self.manager.is_task_running("CNC-PRED-ERR"))
        self.assertTrue(self.manager.is_task_running("CNC-HEALTHY"))

    async def test_real_xgboost_and_shap_closed_loop_integration(self) -> None:
        """Integration test using the actual saved XGBoost model and preprocessor."""
        self.manager.register_machine(
            "CNC-REAL-NORM",
            "Real Normal Mill",
            machine_type="L",
            scenario=SimulationScenario.NORMAL,
            seed=1,
            tick_interval_seconds=0.01,
        )
        self.manager.register_machine(
            "CNC-REAL-STRESS",
            "Real Stress Mill",
            machine_type="H",
            scenario=SimulationScenario.COMBINED_STRESS,
            seed=3,
            tick_interval_seconds=0.01,
        )

        await asyncio.gather(
            self.manager.start_machine("CNC-REAL-NORM"),
            self.manager.start_machine("CNC-REAL-STRESS"),
        )
        await asyncio.sleep(0.18)
        await self.manager.shutdown()

        norm = self.manager.get_machine_status("CNC-REAL-NORM")
        stress = self.manager.get_machine_status("CNC-REAL-STRESS")

        self.assertEqual(norm["current_status"], "RUNNING")
        self.assertEqual(norm["current_risk_level"], "NORMAL")
        self.assertIsNotNone(norm["latest_prediction"])
        self.assertIsNotNone(norm["latest_explanation"])

        # Real XGBoost model predicts high failure risk under combined stress -> closed-loop action.
        self.assertIn(stress["current_status"], {"SLOWED", "STOPPED"})
        self.assertIsNotNone(stress["latest_prediction"])
        self.assertIsNotNone(stress["latest_explanation"])
        stress_events = self.manager.get_control_history("CNC-REAL-STRESS")
        self.assertGreaterEqual(len(stress_events), 2)


if __name__ == "__main__":
    unittest.main()
