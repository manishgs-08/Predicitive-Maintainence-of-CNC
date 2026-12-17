"""SHAP explainability integration for the existing XGBoost prediction pipeline."""

from __future__ import annotations

import math
import threading
from typing import Any, Callable

import numpy as np
import pandas as pd
import shap

from src.prediction import features, model, predict_machine_failure, preprocessor

_VALID_MACHINE_TYPES = {"L", "M", "H"}
_NUMERIC_FEATURES = [f for f in features if f != "Type"]

_EXPLAINER: shap.TreeExplainer | None = None
_EXPLAINER_LOCK = threading.Lock()
_THREAD_LOCAL_EXPLAINERS = threading.local()


def get_explainer() -> shap.TreeExplainer:
    """Return a lazily cached SHAP TreeExplainer bound to the loaded XGBoost model."""
    global _EXPLAINER
    if _EXPLAINER is None:
        with _EXPLAINER_LOCK:
            if _EXPLAINER is None:
                _EXPLAINER = shap.TreeExplainer(model)
    return _EXPLAINER


def _get_thread_explainer() -> shap.TreeExplainer:
    """Return a thread-local TreeExplainer so concurrent SHAP workers do not contend."""
    explainer = getattr(_THREAD_LOCAL_EXPLAINERS, "explainer", None)
    if explainer is None:
        with _EXPLAINER_LOCK:
            explainer = shap.TreeExplainer(model)
        _THREAD_LOCAL_EXPLAINERS.explainer = explainer
    return explainer


def warm_up_explainer() -> None:
    """Eagerly initialize the thread-local and shared SHAP TreeExplainer."""
    get_explainer()
    _get_thread_explainer()


def validate_machine_input(machine_data: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a 6-feature machine reading dictionary."""
    if not isinstance(machine_data, dict):
        raise ValueError("machine_data must be a dictionary.")

    missing = [feat for feat in features if feat not in machine_data]
    if missing:
        raise ValueError(f"Missing required features: {missing}")

    raw_type = machine_data["Type"]
    if not isinstance(raw_type, str) or raw_type.strip().upper() not in _VALID_MACHINE_TYPES:
        raise ValueError(
            f"Invalid 'Type' value '{raw_type}'. Must be one of {sorted(_VALID_MACHINE_TYPES)}."
        )

    validated: dict[str, Any] = {"Type": raw_type.strip().upper()}
    for feat in _NUMERIC_FEATURES:
        val = machine_data[feat]
        if isinstance(val, bool):
            raise ValueError(f"Feature '{feat}' must be numeric, not bool.")
        try:
            num_val = float(val)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Feature '{feat}' must be numeric, got {val!r}.") from exc
        if not math.isfinite(num_val):
            raise ValueError(f"Feature '{feat}' must be finite, got {val!r}.")
        validated[feat] = num_val

    return validated


def _map_encoded_name_to_original(encoded_name: str) -> str:
    """Map preprocessor output column names back to the 6 original feature names."""
    if encoded_name.startswith("cat__Type_"):
        return "Type"
    if encoded_name.startswith("num__"):
        return encoded_name[len("num__") :]
    return encoded_name


def _classify_impact(share_pct: float) -> str:
    if share_pct >= 25.0:
        return "high"
    if share_pct >= 10.0:
        return "moderate"
    return "low"


def explain_prediction(machine_data: dict[str, Any]) -> dict[str, Any]:
    """Compute exact TreeSHAP explanations aggregated to the 6 original input features."""
    validated = validate_machine_input(machine_data)
    input_df = pd.DataFrame([validated], columns=features)
    with _EXPLAINER_LOCK:
        processed_data = preprocessor.transform(input_df)
        encoded_names = list(preprocessor.get_feature_names_out())

    explainer = _get_thread_explainer()
    explanation = explainer(processed_data)

    base_value = float(np.asarray(explanation.base_values).ravel()[0])
    raw_shap_values = np.asarray(explanation.values[0], dtype=float)

    if len(encoded_names) != len(raw_shap_values):
        raise RuntimeError(
            f"Mismatch between encoded feature count ({len(encoded_names)}) "
            f"and SHAP values ({len(raw_shap_values)})."
        )

    aggregated: dict[str, float] = {feat: 0.0 for feat in features}
    raw_encoded: dict[str, float] = {}
    for enc_name, shap_val in zip(encoded_names, raw_shap_values):
        val_float = float(shap_val)
        raw_encoded[enc_name] = round(val_float, 6)
        orig_name = _map_encoded_name_to_original(enc_name)
        if orig_name not in aggregated:
            aggregated[orig_name] = 0.0
        aggregated[orig_name] += val_float

    total_abs = sum(abs(v) for v in aggregated.values())
    contributions: list[dict[str, Any]] = []
    for feat_name in features:
        shap_val = aggregated[feat_name]
        abs_val = abs(shap_val)
        share_pct = (abs_val / total_abs * 100.0) if total_abs > 0 else 0.0
        if shap_val > 1e-9:
            direction = "increases_risk"
        elif shap_val < -1e-9:
            direction = "decreases_risk"
        else:
            direction = "neutral"

        contributions.append(
            {
                "feature": feat_name,
                "value": validated[feat_name],
                "shap_value": round(shap_val, 6),
                "abs_shap_value": round(abs_val, 6),
                "direction": direction,
                "impact_share_pct": round(share_pct, 2),
                "impact_level": _classify_impact(share_pct),
            }
        )

    contributions.sort(key=lambda item: item["abs_shap_value"], reverse=True)

    model_margin = base_value + sum(aggregated.values())
    shap_probability = 100.0 / (1.0 + math.exp(-model_margin))

    return {
        "base_value": round(base_value, 6),
        "model_margin": round(model_margin, 6),
        "shap_probability": round(shap_probability, 2),
        "contributions": contributions,
        "top_contributors": contributions[:3],
        "raw_encoded_contributions": raw_encoded,
        "disclaimer": (
            "SHAP explains how each input feature influenced the XGBoost model output; "
            "it does not prove the physical root cause of a machine fault."
        ),
    }


def predict_and_explain(
    machine_data: dict[str, Any],
    predictor_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    explainer_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run failure prediction and SHAP explanation with independent error handling."""
    pred_fn = predictor_fn or predict_machine_failure
    expl_fn = explainer_fn or explain_prediction

    prediction_result: dict[str, Any] | None = None
    explanation_result: dict[str, Any] | None = None
    prediction_error: str | None = None
    explanation_error: str | None = None

    try:
        validated = validate_machine_input(machine_data)
    except Exception as exc:
        err_msg = f"{type(exc).__name__}: {exc}"
        return {
            "input": dict(machine_data) if isinstance(machine_data, dict) else machine_data,
            "prediction": None,
            "explanation": None,
            "prediction_error": err_msg,
            "explanation_error": err_msg,
        }

    try:
        prediction_result = pred_fn(validated)
    except Exception as exc:
        prediction_error = f"{type(exc).__name__}: {exc}"

    try:
        explanation_result = expl_fn(validated)
    except Exception as exc:
        explanation_error = f"{type(exc).__name__}: {exc}"

    return {
        "input": validated,
        "prediction": prediction_result,
        "explanation": explanation_result,
        "prediction_error": prediction_error,
        "explanation_error": explanation_error,
    }
