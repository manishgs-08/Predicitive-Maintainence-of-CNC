"""Phase 4 tests for XGBoost prediction and SHAP explainability integration."""

from __future__ import annotations

import asyncio
import math
import threading
import unittest

import pandas as pd

from simulation import MachineManager, MachineState, SimulationScenario
from src.explainability import explain_prediction, predict_and_explain
from src.prediction import features, predict_machine_failure


class TestSHAPExplainability(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.df = pd.read_csv("data/raw/ai4i2020.csv")
        cls.normal_sample = cls.df[features].iloc[0].to_dict()
        failure_row = cls.df[cls.df["Machine failure"] == 1].iloc[0]
        cls.failure_sample = failure_row[features].to_dict()

    def test_normal_sample_prediction_and_shap_consistency(self) -> None:
        direct_pred = predict_machine_failure(self.normal_sample)
        result = predict_and_explain(self.normal_sample)

        self.assertIsNone(result["prediction_error"])
        self.assertIsNone(result["explanation_error"])
        self.assertEqual(result["prediction"], direct_pred)

        expl = result["explanation"]
        self.assertIsNotNone(expl)

        # All 6 original features must be explained (with Type aggregated).
        explained_features = {c["feature"] for c in expl["contributions"]}
        self.assertEqual(explained_features, set(features))
        self.assertEqual(len(expl["contributions"]), 6)

        # Verify Type one-hot aggregation equals sum of Type_H, Type_L, Type_M.
        raw = expl["raw_encoded_contributions"]
        expected_type_sum = raw["cat__Type_H"] + raw["cat__Type_L"] + raw["cat__Type_M"]
        type_entry = next(c for c in expl["contributions"] if c["feature"] == "Type")
        self.assertEqual(type_entry["value"], self.normal_sample["Type"])
        self.assertAlmostEqual(type_entry["shap_value"], expected_type_sum, places=5)

        # Verify SHAP additivity and probability consistency with XGBoost output.
        shap_sum = sum(c["shap_value"] for c in expl["contributions"])
        reconstructed_margin = expl["base_value"] + shap_sum
        self.assertAlmostEqual(reconstructed_margin, expl["model_margin"], places=4)
        reconstructed_prob = 100.0 / (1.0 + math.exp(-reconstructed_margin))
        self.assertAlmostEqual(
            reconstructed_prob,
            result["prediction"]["failure_probability"],
            delta=0.05,
        )

    def test_known_failure_sample_explanation(self) -> None:
        result = predict_and_explain(self.failure_sample)
        self.assertIsNone(result["prediction_error"])
        self.assertIsNone(result["explanation_error"])
        self.assertEqual(result["prediction"]["prediction"], 1)
        self.assertEqual(result["prediction"]["status"], "FAILURE DETECTED")
        self.assertGreater(result["prediction"]["failure_probability"], 80.0)

        expl = result["explanation"]
        self.assertAlmostEqual(
            expl["shap_probability"],
            result["prediction"]["failure_probability"],
            delta=0.05,
        )

        # At least one contributor must clearly increase failure risk.
        increasing = [c for c in expl["contributions"] if c["direction"] == "increases_risk"]
        self.assertGreater(len(increasing), 0)
        for c in expl["contributions"]:
            self.assertIn(c["direction"], {"increases_risk", "decreases_risk", "neutral"})
            self.assertIn(c["impact_level"], {"high", "moderate", "low"})

    def test_independent_prediction_and_explanation_error_handling(self) -> None:
        def broken_explainer(_data: dict) -> dict:
            raise RuntimeError("SHAP failure")

        res_expl_err = predict_and_explain(
            self.normal_sample, explainer_fn=broken_explainer
        )
        self.assertIsNotNone(res_expl_err["prediction"])
        self.assertIsNone(res_expl_err["prediction_error"])
        self.assertIsNone(res_expl_err["explanation"])
        self.assertIn("SHAP failure", res_expl_err["explanation_error"])

        def broken_predictor(_data: dict) -> dict:
            raise RuntimeError("Predictor failure")

        res_pred_err = predict_and_explain(
            self.normal_sample, predictor_fn=broken_predictor
        )
        self.assertIsNone(res_pred_err["prediction"])
        self.assertIn("Predictor failure", res_pred_err["prediction_error"])
        self.assertIsNotNone(res_pred_err["explanation"])
        self.assertIsNone(res_pred_err["explanation_error"])

        # Invalid input returns clean errors for both.
        bad_input = dict(self.normal_sample)
        bad_input["Type"] = "INVALID"
        res_bad = predict_and_explain(bad_input)
        self.assertIsNone(res_bad["prediction"])
        self.assertIsNone(res_bad["explanation"])
        self.assertIn("Invalid 'Type'", res_bad["prediction_error"])


class TestMultiMachineAISimulation(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.manager = MachineManager()

    async def asyncTearDown(self) -> None:
        await self.manager.shutdown()

    async def test_three_concurrent_machines_independent_predictions_and_histories(self) -> None:
        self.manager.register_machine(
            "CNC-001", "Mill Alpha", machine_type="L",
            scenario=SimulationScenario.NORMAL, seed=1, tick_interval_seconds=0.01,
            control_enabled=False,
        )
        self.manager.register_machine(
            "CNC-002", "Mill Beta", machine_type="M",
            scenario=SimulationScenario.HIGH_TORQUE, seed=2, tick_interval_seconds=0.01,
            control_enabled=False,
        )
        self.manager.register_machine(
            "CNC-003", "Mill Gamma", machine_type="H",
            scenario=SimulationScenario.COMBINED_STRESS, seed=3, tick_interval_seconds=0.01,
            control_enabled=False,
        )

        await asyncio.gather(
            self.manager.start_machine("CNC-001"),
            self.manager.start_machine("CNC-002"),
            self.manager.start_machine("CNC-003"),
        )
        await asyncio.sleep(0.15)
        await self.manager.shutdown()

        probs: dict[str, float] = {}
        for mid in ("CNC-001", "CNC-002", "CNC-003"):
            status = self.manager.get_machine_status(mid)
            latest = self.manager.get_latest_prediction(mid)
            history = self.manager.get_prediction_history(mid)

            # Control actions must NOT trigger in Phase 4.
            self.assertEqual(status["current_status"], MachineState.RUNNING.value)
            self.assertGreater(len(history), 1)
            self.assertIsNotNone(latest["prediction"])
            self.assertIsNotNone(latest["explanation"])
            self.assertIsNone(latest["prediction_error"])
            self.assertIsNone(latest["explanation_error"])
            self.assertEqual(len(latest["explanation"]["contributions"]), 6)

            for record in history:
                self.assertEqual(record["machine_id"], mid)
                self.assertEqual(record["readings"]["Type"], status["machine_type"])

            probs[mid] = latest["failure_probability"]

        # Normal operation should have lower failure risk than combined stress.
        self.assertLess(probs["CNC-001"], probs["CNC-003"])

    async def test_shap_processing_does_not_block_other_machines(self) -> None:
        slow_entered = threading.Event()
        release_slow = threading.Event()
        loop = asyncio.get_running_loop()
        fast1_ready = asyncio.Event()
        fast2_ready = asyncio.Event()
        slow_done = asyncio.Event()

        def slow_ai_pipeline(readings: dict) -> dict:
            slow_entered.set()
            # Deterministically hold CNC-SLOW inside its SHAP/AI call until released.
            released = release_slow.wait(timeout=5.0)
            if not released:
                raise TimeoutError("Test did not release slow_ai_pipeline")
            return predict_and_explain(readings)

        def on_fast_tick(target_event: asyncio.Event):
            def _cb(snapshot: dict) -> None:
                if snapshot["status"]["tick_count"] >= 3:
                    target_event.set()
            return _cb

        def on_slow_tick(snapshot: dict) -> None:
            if snapshot["status"]["tick_count"] >= 1 and snapshot["status"]["latest_explanation"] is not None:
                loop.call_soon_threadsafe(slow_done.set)

        self.manager.register_machine(
            "CNC-SLOW", "Slow AI Mill", machine_type="M",
            tick_interval_seconds=0.01,
            ai_pipeline_fn=slow_ai_pipeline,
            on_tick=on_slow_tick,
            control_enabled=False,
        )
        self.manager.register_machine(
            "CNC-FAST-1", "Fast Mill 1", machine_type="L",
            tick_interval_seconds=0.005,
            on_tick=on_fast_tick(fast1_ready),
            control_enabled=False,
        )
        self.manager.register_machine(
            "CNC-FAST-2", "Fast Mill 2", machine_type="H",
            tick_interval_seconds=0.005,
            on_tick=on_fast_tick(fast2_ready),
            control_enabled=False,
        )

        try:
            await asyncio.gather(
                self.manager.start_machine("CNC-SLOW"),
                self.manager.start_machine("CNC-FAST-1"),
                self.manager.start_machine("CNC-FAST-2"),
            )

            # Wait deterministically until CNC-SLOW is actively blocked inside slow_ai_pipeline.
            entered = await asyncio.to_thread(slow_entered.wait, 2.0)
            self.assertTrue(entered, "CNC-SLOW never entered slow_ai_pipeline")

            # Both fast machines must reach >= 3 ticks WHILE CNC-SLOW is still blocked.
            await asyncio.wait_for(
                asyncio.gather(fast1_ready.wait(), fast2_ready.wait()),
                timeout=3.0,
            )

            fast1 = self.manager.get_machine_status("CNC-FAST-1")
            fast2 = self.manager.get_machine_status("CNC-FAST-2")
            slow_while_blocked = self.manager.get_machine_status("CNC-SLOW")
            self.assertGreaterEqual(fast1["tick_count"], 3)
            self.assertGreaterEqual(fast2["tick_count"], 3)
            self.assertIsNone(slow_while_blocked["latest_explanation"])
        finally:
            release_slow.set()

        # Now verify CNC-SLOW completes its tick and records its explanation cleanly.
        await asyncio.wait_for(slow_done.wait(), timeout=3.0)
        slow = self.manager.get_machine_status("CNC-SLOW")
        self.assertGreaterEqual(slow["tick_count"], 1)
        self.assertIsNotNone(slow["latest_explanation"])


if __name__ == "__main__":
    unittest.main()
