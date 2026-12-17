import threading
import joblib
import pandas as pd

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

MODEL_DIR = BASE_DIR / "notebooks" / "models"

MODEL_PATH = MODEL_DIR / "xgboost_model.pkl"
PREPROCESSOR_PATH = MODEL_DIR / "preprocessor.pkl"
FEATURES_PATH = MODEL_DIR / "feature_names.pkl"

model = joblib.load(MODEL_PATH)
preprocessor = joblib.load(PREPROCESSOR_PATH)
features = joblib.load(FEATURES_PATH)

_PREDICTION_LOCK = threading.Lock()


def predict_machine_failure(machine_data):

    # Convert input into DataFrame
    input_df = pd.DataFrame(
        [machine_data],
        columns=features
    )

    with _PREDICTION_LOCK:
        # Preprocess input
        processed_data = preprocessor.transform(input_df)

        # Predict failure
        prediction = model.predict(processed_data)[0]

        # Calculate failure probability
        probability = model.predict_proba(processed_data)[0][1]

    # Prepare result
    result = {
        "prediction": int(prediction),
        "failure_probability": round(float(probability) * 100, 2),
        "status": "FAILURE DETECTED" if prediction == 1 else "NORMAL"
    }

    return result