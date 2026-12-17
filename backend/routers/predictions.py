"""Stateless manual failure prediction and SHAP explanation endpoint (Manager & Technician only)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from backend.auth.authentication import get_current_user
from backend.auth.permissions import require_roles
from backend.database.models import UserRole
from backend.schemas import (
    ErrorResponse,
    ManualPredictRequest,
    ManualPredictResponse,
    PredictionPayloadModel,
    ShapExplanationModel,
    to_json_safe,
)
from simulation.simulation_engine import _PREDICTION_EXECUTOR, _SHAP_EXECUTOR
from src.control_system import determine_machine_action
from src.explainability import explain_prediction, validate_machine_input
from src.prediction import predict_machine_failure

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["Predictions"])


@router.post(
    "/predict",
    response_model=ManualPredictResponse,
    summary="Run manual failure prediction and optional SHAP explanation (Manager/Technician only)",
    description=(
        "Evaluates a 6-feature AI4I reading using the trained XGBoost model and optional "
        "TreeSHAP explainer without modifying any registered CNC machine."
    ),
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        422: {"model": ErrorResponse, "description": "Invalid sensor input"},
        503: {"model": ErrorResponse, "description": "Prediction model unavailable"},
    },
)
async def predict_manual(
    payload: ManualPredictRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> ManualPredictResponse:
    require_roles(current_user, UserRole.MANAGER, UserRole.TECHNICIAN)
    raw_input = payload.to_model_input()
    try:
        validated = validate_machine_input(raw_input)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    loop = asyncio.get_running_loop()
    try:
        pred_raw = await loop.run_in_executor(
            _PREDICTION_EXECUTOR, predict_machine_failure, validated
        )
    except Exception as exc:
        logger.exception("Manual prediction inference failed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Failure prediction service is currently unavailable.",
        ) from exc

    pred_safe = to_json_safe(pred_raw)
    failure_probability = float(pred_safe["failure_probability"])
    decision = determine_machine_action(failure_probability)

    explanation_model: ShapExplanationModel | None = None
    explanation_error: str | None = None
    if not payload.include_shap:
        explanation_status = "disabled"
    else:
        try:
            expl_raw = await loop.run_in_executor(
                _SHAP_EXECUTOR, explain_prediction, validated
            )
            explanation_model = ShapExplanationModel(**to_json_safe(expl_raw))
            explanation_status = "available"
        except Exception as exc:
            logger.exception("Manual SHAP explanation failed")
            explanation_status = "error"
            explanation_error = f"{type(exc).__name__}: Unable to compute SHAP explanation."

    return ManualPredictResponse(
        input=validated,
        prediction=PredictionPayloadModel(
            prediction=int(pred_safe["prediction"]),
            failure_probability=failure_probability,
            status=str(pred_safe["status"]),
        ),
        failure_probability=failure_probability,
        risk_level=str(decision["status"]),
        recommended_action=str(decision["action"]),
        speed_recommendation=str(decision["speed_recommendation"]),
        maintenance_required=bool(decision["maintenance_required"]),
        explanation_status=explanation_status,  # type: ignore[arg-type]
        explanation=explanation_model,
        explanation_error=explanation_error,
    )
