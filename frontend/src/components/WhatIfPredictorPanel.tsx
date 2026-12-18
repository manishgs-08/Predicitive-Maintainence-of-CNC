import React, { useState } from 'react';
import { Play, Sliders } from 'lucide-react';
import * as api from '../api/endpoints';
import type { MachineType, ManualPredictResponse } from '../types/api';
import { formatProbability } from '../utils/formatters';
import { RiskLevelBadge } from './Badges';
import { ShapExplanationCard } from './MachineDiagnosticsPanel';

export function WhatIfPredictorPanel() {
  const [machineType, setMachineType] = useState<MachineType>('M');
  const [airTemp, setAirTemp] = useState('300.2');
  const [processTemp, setProcessTemp] = useState('310.4');
  const [rpm, setRpm] = useState('1450');
  const [torque, setTorque] = useState('42.5');
  const [toolWear, setToolWear] = useState('120');
  const [includeShap, setIncludeShap] = useState(true);

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ManualPredictResponse | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const resp = await api.runManualPrediction({
        Type: machineType,
        'Air temperature [K]': Number(airTemp),
        'Process temperature [K]': Number(processTemp),
        'Rotational speed [rpm]': Number(rpm),
        'Torque [Nm]': Number(torque),
        'Tool wear [min]': Number(toolWear),
        include_shap: includeShap,
      });
      setResult(resp);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Manual prediction failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '18px' }}>
      <div className="card">
        <div className="card-header">
          <div>
            <h3 className="card-title">
              <Sliders size={17} />
              Stateless What-If AI Failure Predictor
            </h3>
            <p className="card-subtitle">
              Evaluates the 6 AI4I 2020 features directly against the backend XGBoost + TreeSHAP
              pipeline without altering any active machine.
            </p>
          </div>
        </div>

        <form onSubmit={(e) => void handleSubmit(e)}>
          <div className="form-grid">
            <div className="form-field">
              <label className="form-label">Machine Type (L / M / H)</label>
              <select
                className="select"
                value={machineType}
                onChange={(e) => setMachineType(e.target.value as MachineType)}
              >
                <option value="L">L (Low quality variant)</option>
                <option value="M">M (Medium quality variant)</option>
                <option value="H">H (High quality variant)</option>
              </select>
            </div>
            <div className="form-field">
              <label className="form-label">Air temperature [K] (250–350)</label>
              <input
                className="input mono"
                type="number"
                step="0.1"
                min={250}
                max={350}
                required
                value={airTemp}
                onChange={(e) => setAirTemp(e.target.value)}
              />
            </div>
            <div className="form-field">
              <label className="form-label">Process temperature [K] (250–400)</label>
              <input
                className="input mono"
                type="number"
                step="0.1"
                min={250}
                max={400}
                required
                value={processTemp}
                onChange={(e) => setProcessTemp(e.target.value)}
              />
            </div>
            <div className="form-field">
              <label className="form-label">Rotational speed [rpm] (0–5000)</label>
              <input
                className="input mono"
                type="number"
                step="1"
                min={0}
                max={5000}
                required
                value={rpm}
                onChange={(e) => setRpm(e.target.value)}
              />
            </div>
            <div className="form-field">
              <label className="form-label">Torque [Nm] (0–200)</label>
              <input
                className="input mono"
                type="number"
                step="0.1"
                min={0}
                max={200}
                required
                value={torque}
                onChange={(e) => setTorque(e.target.value)}
              />
            </div>
            <div className="form-field">
              <label className="form-label">Tool wear [min] (0–500)</label>
              <input
                className="input mono"
                type="number"
                step="1"
                min={0}
                max={500}
                required
                value={toolWear}
                onChange={(e) => setToolWear(e.target.value)}
              />
            </div>
          </div>

          <div
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              marginTop: '14px',
              flexWrap: 'wrap',
              gap: '12px',
            }}
          >
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={includeShap}
                onChange={(e) => setIncludeShap(e.target.checked)}
              />
              Compute TreeSHAP feature explanation
            </label>
            <button type="submit" className="btn btn-primary" disabled={busy}>
              <Play size={14} />
              {busy ? 'Evaluating Model...' : 'Run Prediction'}
            </button>
          </div>
        </form>

        {error && (
          <div className="banner banner-danger" style={{ marginTop: '14px' }}>
            <span>{error}</span>
          </div>
        )}
      </div>

      {result && (
        <>
          <div className="card">
            <div className="card-header">
              <div>
                <h3 className="card-title">Prediction Output</h3>
                <p className="card-subtitle">{result.prototype_notice}</p>
              </div>
              <RiskLevelBadge risk={result.risk_level} />
            </div>
            <div className="kpi-grid">
              <div className="kpi-card">
                <span className="kpi-label">Failure Probability</span>
                <span className="kpi-value mono">
                  {formatProbability(result.failure_probability)}
                </span>
              </div>
              <div className="kpi-card">
                <span className="kpi-label">Model Classification</span>
                <span className="kpi-value" style={{ fontSize: '1.1rem' }}>
                  {result.prediction.status}
                </span>
              </div>
              <div className="kpi-card">
                <span className="kpi-label">Speed Recommendation</span>
                <span className="kpi-value mono">{result.speed_recommendation}</span>
              </div>
              <div className="kpi-card">
                <span className="kpi-label">Maintenance Required</span>
                <span className="kpi-value" style={{ fontSize: '1.1rem' }}>
                  {result.maintenance_required ? 'Yes' : 'No'}
                </span>
              </div>
            </div>
            <p style={{ marginTop: '12px', fontSize: '0.88rem' }}>
              <strong>Recommended Action:</strong> {result.recommended_action}
            </p>
          </div>

          <ShapExplanationCard
            explanation={result.explanation}
            status={result.explanation_status}
            riskLevel={result.risk_level}
            failureProbability={result.failure_probability}
            recommendedAction={result.recommended_action}
            errorText={result.explanation_error}
          />
        </>
      )}
    </div>
  );
}
