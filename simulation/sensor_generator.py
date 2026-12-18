"""Time-dependent sensor generator calibrated to the AI4I 2020 dataset.

Note: Autonomous degradation equations in this module are a synthetic digital twin
approximation calibrated to AI4I 2020 sensor distributions, NOT a validated physical
CNC wear or thermodynamic failure model.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import numpy as np

from simulation.cnc_machine import CNCMachine, MachineState, VALID_DEGRADATION_PROFILES


class SimulationScenario(str, Enum):
    """Operating stress scenarios for virtual CNC sensor generation."""

    NORMAL = "normal"
    INCREASING_TOOL_WEAR = "increasing_tool_wear"
    HIGH_TORQUE = "high_torque"
    TEMPERATURE_STRESS = "temperature_stress"
    COMBINED_STRESS = "combined_stress"


# Empirical bounds & summary statistics observed in data/raw/ai4i2020.csv (10,000 rows).
AI4I_CALIBRATION: dict[str, dict[str, float]] = {
    "Air temperature [K]": {
        "min": 295.3,
        "p05": 297.1,
        "mean": 300.0,
        "std": 2.0,
        "p95": 303.5,
        "max": 304.5,
    },
    "Process temperature [K]": {
        "min": 305.7,
        "p05": 307.7,
        "mean": 310.01,
        "std": 1.48,
        "p95": 312.5,
        "max": 313.8,
    },
    "Rotational speed [rpm]": {
        "min": 1168.0,
        "p05": 1332.0,
        "mean": 1538.78,
        "std": 179.28,
        "p95": 1868.05,
        "max": 2886.0,
    },
    "Torque [Nm]": {
        "min": 3.8,
        "p05": 23.5,
        "mean": 39.99,
        "std": 9.97,
        "p95": 56.1,
        "max": 76.6,
    },
    "Tool wear [min]": {
        "min": 0.0,
        "p05": 9.95,
        "mean": 107.95,
        "std": 63.65,
        "p95": 206.05,
        "max": 253.0,
    },
}


@dataclass(frozen=True)
class _ScenarioTargets:
    ambient_air_temp: float
    process_delta_temp: float
    target_torque: float
    base_speed: float
    wear_rate_per_tick: float


_SCENARIO_CONFIGS: dict[SimulationScenario, _ScenarioTargets] = {
    SimulationScenario.NORMAL: _ScenarioTargets(
        ambient_air_temp=300.0,
        process_delta_temp=10.0,
        target_torque=40.0,
        base_speed=1538.0,
        wear_rate_per_tick=0.8,
    ),
    SimulationScenario.INCREASING_TOOL_WEAR: _ScenarioTargets(
        ambient_air_temp=300.3,
        process_delta_temp=10.2,
        target_torque=43.0,
        base_speed=1510.0,
        wear_rate_per_tick=3.5,
    ),
    SimulationScenario.HIGH_TORQUE: _ScenarioTargets(
        ambient_air_temp=300.5,
        process_delta_temp=10.6,
        target_torque=62.0,
        base_speed=1538.0,
        wear_rate_per_tick=1.5,
    ),
    SimulationScenario.TEMPERATURE_STRESS: _ScenarioTargets(
        ambient_air_temp=303.2,
        process_delta_temp=9.2,
        target_torque=42.0,
        base_speed=1510.0,
        wear_rate_per_tick=1.1,
    ),
    SimulationScenario.COMBINED_STRESS: _ScenarioTargets(
        ambient_air_temp=303.4,
        process_delta_temp=9.5,
        target_torque=64.0,
        base_speed=1538.0,
        wear_rate_per_tick=3.8,
    ),
}

# Dataset Type ("L", "M", "H") influences tool wear progression modestly.
_TYPE_WEAR_MULTIPLIER: dict[str, float] = {
    "H": 0.90,
    "M": 1.00,
    "L": 1.10,
}

# Synthetic per-machine degradation profile weights: (mechanical, thermal, tool_wear)
_DEGRADATION_PROFILE_WEIGHTS: dict[str, tuple[float, float, float]] = {
    "balanced": (1.15, 1.15, 1.00),
    "mechanical": (2.55, 0.30, 0.85),
    "thermal": (0.35, 2.55, 0.85),
    "tool_wear": (0.60, 0.30, 2.15),
}


def pick_degradation_profile(
    rng: np.random.Generator,
    *,
    exclude: str | None = None,
) -> str:
    """Deterministically select a degradation profile from the isolated RNG."""
    candidates = [p for p in VALID_DEGRADATION_PROFILES if p != exclude]
    if not candidates:
        candidates = list(VALID_DEGRADATION_PROFILES)
    idx = int(rng.integers(0, len(candidates)))
    return candidates[idx]


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


class SensorGenerator:
    """Generates time-correlated sensor readings for a CNCMachine."""

    def __init__(self, seed: int | None = 42) -> None:
        self.seed = seed
        self._rng = np.random.default_rng(seed)

    def reset_seed(self, seed: int | None) -> None:
        """Reset the internal random generator for reproducible runs."""
        self.seed = seed
        self._rng = np.random.default_rng(seed)

    def step(
        self,
        machine: CNCMachine,
        scenario: SimulationScenario | str = SimulationScenario.NORMAL,
        tick_interval_seconds: float = 1.0,
    ) -> dict[str, float | str]:
        """Advance sensor readings by one simulation tick based on machine state."""
        active_scenario = (
            scenario
            if isinstance(scenario, SimulationScenario)
            else SimulationScenario(scenario)
        )

        if machine.current_status in (
            MachineState.STOPPED,
            MachineState.IDLE,
            MachineState.MAINTENANCE,
        ):
            return self._step_inactive(machine)

        return self._step_active(machine, active_scenario, tick_interval_seconds=tick_interval_seconds)

    def _step_inactive(self, machine: CNCMachine) -> dict[str, float | str]:
        """Zero speed/torque, pause wear and degradation, and gradually cool temperatures."""
        ambient_baseline = AI4I_CALIBRATION["Air temperature [K]"]["mean"]

        # Air temperature drifts slowly back toward room baseline (300.0 K).
        air_temp = machine.air_temperature + 0.12 * (
            ambient_baseline - machine.air_temperature
        )
        air_temp += float(self._rng.normal(0.0, 0.03))
        air_temp = _clamp(
            air_temp,
            AI4I_CALIBRATION["Air temperature [K]"]["min"],
            AI4I_CALIBRATION["Air temperature [K]"]["max"],
        )

        # Process temperature gradually cools toward air temperature without dropping below it.
        cooling_rate = 0.18
        process_temp = machine.process_temperature - cooling_rate * (
            machine.process_temperature - air_temp
        )
        process_temp = max(air_temp, process_temp)

        # Tool wear pauses strictly when inactive.
        tool_wear = machine.tool_wear

        machine.update_sensors(
            air_temperature=air_temp,
            process_temperature=process_temp,
            rotational_speed=0.0,
            torque=0.0,
            tool_wear=tool_wear,
        )
        return machine.to_model_input()

    def _step_active(
        self,
        machine: CNCMachine,
        scenario: SimulationScenario,
        tick_interval_seconds: float = 1.0,
    ) -> dict[str, float | str]:
        """Simulate coupled thermal, mechanical, and tool-wear degradation while running."""
        cfg = _SCENARIO_CONFIGS[scenario]
        speed_factor = (
            machine.speed_factor
            if machine.current_status == MachineState.SLOWED
            else 1.0
        )
        rate_mult = float(getattr(machine, "degradation_rate_multiplier", 1.0))
        machine.operating_time_seconds = round(
            machine.operating_time_seconds + max(0.0, float(tick_interval_seconds)), 2
        )

        # Autonomous latent degradation progresses gradually during active NORMAL operation
        # (and stays bounded for stress scenarios, paused strictly when inactive).
        mech_deg = float(getattr(machine, "mechanical_degradation", 0.0))
        therm_deg = float(getattr(machine, "thermal_degradation", 0.0))
        profile = getattr(machine, "degradation_profile", "balanced")
        wm, wt, ww = _DEGRADATION_PROFILE_WEIGHTS.get(profile, (1.15, 1.15, 1.00))

        # Approximate active cycle progress (~ticks since overhaul) for smooth healthy-to-degraded onset
        eff_cycle = (machine.tool_wear / max(0.4, cfg.wear_rate_per_tick)) + (mech_deg + therm_deg) * 140.0
        if scenario == SimulationScenario.NORMAL:
            onset = _clamp((eff_cycle * rate_mult - 18.0) / 95.0, 0.03, 1.40)
            jitter = float(self._rng.uniform(0.88, 1.12))
            mech_deg = _clamp(mech_deg + 0.0032 * wm * onset * speed_factor * rate_mult * jitter, 0.0, 1.0)
            therm_deg = _clamp(therm_deg + 0.0032 * wt * onset * speed_factor * rate_mult * jitter, 0.0, 1.0)
            wear_accel = 1.0 + 0.45 * mech_deg + 0.20 * therm_deg + (
                0.70 * _clamp(eff_cycle * rate_mult / 160.0, 0.0, 1.0) if profile == "tool_wear" else 0.0
            )
        else:
            onset = 0.25
            jitter = float(self._rng.uniform(0.90, 1.10))
            mech_deg = _clamp(mech_deg + 0.0012 * speed_factor * rate_mult * jitter, 0.0, 1.0)
            therm_deg = _clamp(therm_deg + 0.0012 * speed_factor * rate_mult * jitter, 0.0, 1.0)
            wear_accel = 1.0 + 0.25 * (mech_deg + therm_deg)

        wear_accel = _clamp(wear_accel, 1.0, 2.8)
        machine.mechanical_degradation = round(mech_deg, 4)
        machine.thermal_degradation = round(therm_deg, 4)
        machine.wear_acceleration_factor = round(wear_accel, 4)

        # Tool wear increases while active; autonomous wear tendency & degradation accelerate progression.
        wear_mult = _TYPE_WEAR_MULTIPLIER.get(machine.machine_type, 1.0)
        profile_wear_factor = (
            (0.90 if ww < 1.0 else (0.95 + 0.25 * (ww - 1.0) * onset))
            if scenario == SimulationScenario.NORMAL
            else 1.0
        )
        wear_step = (
            cfg.wear_rate_per_tick * wear_mult * wear_accel * profile_wear_factor * speed_factor * rate_mult
        )
        wear_step += float(self._rng.uniform(0.0, 0.15)) * speed_factor
        tool_wear = min(
            AI4I_CALIBRATION["Tool wear [min]"]["max"],
            machine.tool_wear + wear_step,
        )

        # Mechanical degradation and high tool wear elevate cutting torque; SLOWED reduces load.
        mech_torque_bump = 24.5 * (mech_deg ** 1.25) if scenario == SimulationScenario.NORMAL else 6.0 * mech_deg
        wear_torque_bump = 0.045 * max(0.0, tool_wear - 95.0)
        desired_torque = (cfg.target_torque + mech_torque_bump + wear_torque_bump) * (
            0.80 + 0.20 * speed_factor
        )
        prev_torque = machine.torque if machine.torque > 0.0 else desired_torque
        torque = prev_torque + 0.35 * (desired_torque - prev_torque)
        torque += float(self._rng.normal(0.0, 1.1))
        torque = _clamp(
            torque,
            AI4I_CALIBRATION["Torque [Nm]"]["min"],
            AI4I_CALIBRATION["Torque [Nm]"]["max"],
        )

        # Speed and torque exhibit strong inverse coupling in AI4I (corr = -0.875) plus bearing drag.
        torque_deviation = torque - AI4I_CALIBRATION["Torque [Nm]"]["mean"]
        bearing_drag = 85.0 * mech_deg if scenario == SimulationScenario.NORMAL else 25.0 * mech_deg
        coupled_speed_target = (cfg.base_speed - 11.0 * torque_deviation - bearing_drag) * speed_factor
        if machine.current_status == MachineState.RUNNING:
            min_speed = AI4I_CALIBRATION["Rotational speed [rpm]"]["min"]
        else:
            # In SLOWED mode, speed can legitimately sit below normal running minimum.
            min_speed = 400.0

        prev_speed = (
            machine.rotational_speed
            if machine.rotational_speed > 0.0
            else coupled_speed_target
        )
        rotational_speed = prev_speed + 0.45 * (coupled_speed_target - prev_speed)
        rotational_speed += float(self._rng.normal(0.0, 11.0 * speed_factor))
        rotational_speed = _clamp(
            rotational_speed,
            min_speed,
            AI4I_CALIBRATION["Rotational speed [rpm]"]["max"],
        )

        # Thermal degradation shifts ambient air upward and compresses heat dissipation margin.
        thermal_air_bump = 3.8 * (therm_deg ** 1.10) if scenario == SimulationScenario.NORMAL else 0.8 * therm_deg
        target_air = cfg.ambient_air_temp + thermal_air_bump
        air_temp = machine.air_temperature + 0.20 * (target_air - machine.air_temperature)
        air_temp += float(self._rng.normal(0.0, 0.07))
        air_temp = _clamp(
            air_temp,
            AI4I_CALIBRATION["Air temperature [K]"]["min"],
            AI4I_CALIBRATION["Air temperature [K]"]["max"],
        )

        cooling_loss = 2.4 * (therm_deg ** 1.15) if scenario == SimulationScenario.NORMAL else 0.0
        friction_heat = 1.2 * mech_deg if scenario == SimulationScenario.NORMAL else 0.0
        load_heat = 0.03 * max(0.0, torque - 40.0) * speed_factor
        effective_delta = max(
            6.8,
            cfg.process_delta_temp * (0.70 + 0.30 * speed_factor) - cooling_loss + friction_heat + load_heat,
        )
        target_process_temp = air_temp + effective_delta
        process_temp = machine.process_temperature + 0.30 * (
            target_process_temp - machine.process_temperature
        )
        process_temp += float(self._rng.normal(0.0, 0.06))
        process_temp = _clamp(
            process_temp,
            air_temp,
            AI4I_CALIBRATION["Process temperature [K]"]["max"],
        )

        machine.update_sensors(
            air_temperature=air_temp,
            process_temperature=process_temp,
            rotational_speed=rotational_speed,
            torque=torque,
            tool_wear=tool_wear,
        )
        return machine.to_model_input()
