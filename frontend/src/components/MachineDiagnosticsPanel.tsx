import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { AlertTriangle, Download, Info, RefreshCw } from 'lucide-react';
import * as api from '../api/endpoints';
import type {
  ControlHistoryResponse,
  MachineExplanationResponse,
  MachinePredictionResponse,
  MachineResponse,
  PredictionHistoryResponse,
  ShapExplanation,
  TelemetryHistoryResponse,
} from '../types/api';
import {
  exportRowsToCsv,
  formatNumber,
  formatProbability,
  formatTimestamp,
  normalizeReadings,
} from '../utils/formatters';
import { MachineStateBadge, RiskLevelBadge } from './Badges';

export function ShapExplanationCard({
  explanation,
  status,
  predictionTick,
  explanationTick,
  errorText,
}: {
  explanation: ShapExplanation | null;
  status: string;
  predictionTick?: number | null;
  explanationTick?: number | null;
  errorText?: string | null;
}) {
  const tickMismatch =
    predictionTick !== undefined &&
    explanationTick !== undefined &&
    predictionTick !== null &&
    explanationTick !== null &&
    explanationTick !== predictionTick;

  const chartData = useMemo(() => {
    if (!explanation) return [];
    return explanation.contributions.map((c) => ({
      feature: c.feature,
      shap_value: c.shap_value,
      impact_share_pct: c.impact_share_pct,
      value: c.value,
      direction: c.direction,
    }));
  }, [explanation]);

  return (
    <div className="card">
      <div className="card-header">
        <div>
          <h3 className="card-title">SHAP Feature Contributions (Log-Odds Space)</h3>
          <p className="card-subtitle">
            Status: <strong>{status}</strong>
            {predictionTick !== undefined && predictionTick !== null && (
              <>
                {' '}
                · Prediction Tick #{predictionTick}
                {explanationTick !== undefined && explanationTick !== null
                  ? ` · Explanation Tick #${explanationTick}`
                  : ''}
              </>
            )}
          </p>
        </div>
      </div>

      {errorText && (
        <div className="banner banner-danger" style={{ marginBottom: '12px' }}>
          <span>{errorText}</span>
        </div>
      )}

      {tickMismatch && (
        <div className="banner banner-warning" style={{ marginBottom: '12px' }}>
          <span>
            <AlertTriangle size={14} style={{ verticalAlign: 'middle', marginRight: 6 }} />
            Explanation tick (#{explanationTick}) does not match current prediction tick (#
            {predictionTick}). Holding display until aligned explanation arrives.
          </span>
        </div>
      )}

      {!tickMismatch && status === 'available' && explanation ? (
        <>
          <div className="sensor-grid" style={{ marginBottom: '14px' }}>
            <div className="sensor-tile">
              <span className="sensor-label">Base Margin (log-odds)</span>
              <span className="sensor-value mono">{explanation.base_value.toFixed(4)}</span>
            </div>
            <div className="sensor-tile">
              <span className="sensor-label">Model Margin (log-odds)</span>
              <span className="sensor-value mono">{explanation.model_margin.toFixed(4)}</span>
            </div>
            <div className="sensor-tile">
              <span className="sensor-label">SHAP Probability</span>
              <span className="sensor-value mono">{explanation.shap_probability.toFixed(2)}%</span>
            </div>
          </div>

          <div style={{ width: '100%', height: 240 }}>
            <ResponsiveContainer>
              <BarChart data={chartData} layout="vertical" margin={{ left: 30, right: 20 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="var(--border-subtle)" />
                <XAxis type="number" tick={{ fontSize: 11 }} />
                <YAxis type="category" dataKey="feature" width={145} tick={{ fontSize: 11 }} />
                <Tooltip
                  formatter={(value) => [`${Number(value ?? 0).toFixed(4)} log-odds`, 'SHAP Margin']}
                />
                <ReferenceLine x={0} stroke="var(--text-muted)" />
                <Bar dataKey="shap_value" radius={[4, 4, 4, 4]}>
                  {chartData.map((entry) => (
                    <Cell
                      key={entry.feature}
                      fill={entry.shap_value >= 0 ? '#dc2626' : '#16a34a'}
                    />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>

          <div className="banner banner-info" style={{ marginTop: '12px' }}>
            <span style={{ fontSize: '0.78rem' }}>
              <Info size={14} style={{ verticalAlign: 'middle', marginRight: 6 }} />
              {explanation.output_space} {explanation.disclaimer}
            </span>
          </div>
        </>
      ) : (
        !tickMismatch && (
          <div className="empty-state">
            {status === 'pending'
              ? 'SHAP explanation is computing asynchronously for the latest tick...'
              : status === 'disabled'
                ? 'SHAP explanations are disabled for this machine.'
                : 'No aligned SHAP explanation available yet. Start the machine to generate predictions.'}
          </div>
        )
      )}
    </div>
  );
}

export function MachineDiagnosticsPanel({
  machine,
  allowCsvExport = true,
}: {
  machine: MachineResponse;
  allowCsvExport?: boolean;
}) {
  const [telemetryHist, setTelemetryHist] = useState<TelemetryHistoryResponse | null>(null);
  const [predHist, setPredHist] = useState<PredictionHistoryResponse | null>(null);
  const [latestPred, setLatestPred] = useState<MachinePredictionResponse | null>(null);
  const [explanationRes, setExplanationRes] = useState<MachineExplanationResponse | null>(null);
  const [controlHist, setControlHist] = useState<ControlHistoryResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadDiagnostics = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [th, ph, lp, ex, ch] = await Promise.all([
        api.fetchTelemetryHistory(machine.machine_id, 100),
        api.fetchPredictionHistory(machine.machine_id, 100),
        api.fetchMachinePrediction(machine.machine_id),
        api.fetchMachineExplanation(machine.machine_id),
        api.fetchControlHistory(machine.machine_id, 50),
      ]);
      setTelemetryHist(th);
      setPredHist(ph);
      setLatestPred(lp);
      setExplanationRes(ex);
      setControlHist(ch);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load machine diagnostics');
    } finally {
      setLoading(false);
    }
  }, [machine.machine_id]);

  useEffect(() => {
    void loadDiagnostics();
  }, [loadDiagnostics, machine.tick_count, machine.latest_explanation_tick]);

  const telemetrySeries = useMemo(() => {
    if (!telemetryHist) return [];
    return telemetryHist.items.map((item) => {
      const r = normalizeReadings(item.readings);
      return {
        tick: item.tick_count,
        airTemp: r.airTempK,
        processTemp: r.processTempK,
        rpm: r.rotationalSpeedRpm,
        torque: r.torqueNm,
        wear: r.toolWearMin,
      };
    });
  }, [telemetryHist]);

  const predictionSeries = useMemo(() => {
    if (!predHist) return [];
    return predHist.items.map((item) => ({
      tick: item.tick_count,
      prob: item.failure_probability ?? 0,
      risk: item.risk_level,
    }));
  }, [predHist]);

  const handleExportTelemetryCsv = () => {
    if (!telemetryHist) return;
    exportRowsToCsv(
      `${machine.machine_id}_telemetry_history.csv`,
      [
        'machine_id',
        'tick_count',
        'status',
        'scenario',
        'timestamp',
        'Type',
        'Air temperature [K]',
        'Process temperature [K]',
        'Rotational speed [rpm]',
        'Torque [Nm]',
        'Tool wear [min]',
      ],
      telemetryHist.items.map((item) => {
        const r = normalizeReadings(item.readings);
        return [
          item.machine_id,
          item.tick_count,
          item.machine_status,
          item.scenario,
          item.timestamp,
          r.type,
          r.airTempK,
          r.processTempK,
          r.rotationalSpeedRpm,
          r.torqueNm,
          r.toolWearMin,
        ];
      }),
    );
  };

  const handleExportPredictionCsv = () => {
    if (!predHist) return;
    exportRowsToCsv(
      `${machine.machine_id}_prediction_history.csv`,
      [
        'machine_id',
        'tick_count',
        'machine_status',
        'timestamp',
        'failure_probability',
        'risk_level',
        'shap_status',
        'prediction_error',
      ],
      predHist.items.map((item) => [
        item.machine_id,
        item.tick_count,
        item.machine_status,
        item.timestamp,
        item.failure_probability,
        item.risk_level,
        item.shap_status,
        item.prediction_error ?? '',
      ]),
    );
  };

  const readings = normalizeReadings(machine.latest_sensor_readings);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '18px' }}>
      <div className="card">
        <div className="card-header">
          <div>
            <h3 className="card-title">
              {machine.machine_name} ({machine.machine_id})
            </h3>
            <p className="card-subtitle">
              Type {machine.machine_type} · Scenario: {machine.scenario} · Tick #{machine.tick_count}{' '}
              · Speed: {Math.round(machine.speed_factor * 100)}%
            </p>
          </div>
          <div className="row-actions">
            <MachineStateBadge
              state={machine.current_status}
              emergencyLockout={machine.emergency_lockout}
            />
            <RiskLevelBadge risk={machine.risk_level} />
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => void loadDiagnostics()}
              disabled={loading}
            >
              <RefreshCw size={13} />
              Refresh
            </button>
            {allowCsvExport && (
              <>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={handleExportTelemetryCsv}
                  disabled={!telemetryHist?.items.length}
                >
                  <Download size={13} />
                  Telemetry CSV
                </button>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={handleExportPredictionCsv}
                  disabled={!predHist?.items.length}
                >
                  <Download size={13} />
                  Predictions CSV
                </button>
              </>
            )}
          </div>
        </div>

        {error && (
          <div className="banner banner-danger" style={{ marginBottom: '12px' }}>
            <span>{error}</span>
          </div>
        )}

        <div className="sensor-grid">
          <div className="sensor-tile">
            <span className="sensor-label">Failure Probability</span>
            <span className="sensor-value mono">{formatProbability(machine.failure_probability)}</span>
            <span className="card-subtitle">
              Freshness: {latestPred?.prediction_freshness ?? machine.prediction_freshness}
            </span>
          </div>
          <div className="sensor-tile">
            <span className="sensor-label">Air Temp</span>
            <span className="sensor-value mono">{formatNumber(readings.airTempK, 2)} K</span>
          </div>
          <div className="sensor-tile">
            <span className="sensor-label">Process Temp</span>
            <span className="sensor-value mono">{formatNumber(readings.processTempK, 2)} K</span>
          </div>
          <div className="sensor-tile">
            <span className="sensor-label">Rotational Speed</span>
            <span className="sensor-value mono">{formatNumber(readings.rotationalSpeedRpm, 0)} rpm</span>
          </div>
          <div className="sensor-tile">
            <span className="sensor-label">Torque</span>
            <span className="sensor-value mono">{formatNumber(readings.torqueNm, 2)} Nm</span>
          </div>
          <div className="sensor-tile">
            <span className="sensor-label">Tool Wear</span>
            <span className="sensor-value mono">{formatNumber(readings.toolWearMin, 2)} min</span>
          </div>
        </div>

        <div style={{ marginTop: '12px', fontSize: '0.84rem', color: 'var(--text-secondary)' }}>
          <strong>AI Recommended Action:</strong> {machine.ai_recommended_action} ·{' '}
          <strong>Executed Control:</strong> {machine.executed_action}
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <div className="card-header">
            <h3 className="card-title">Live Failure Probability Trend</h3>
            <span className="card-subtitle">
              Thresholds: 20% Warning · 50% Critical · 80% Emergency
            </span>
          </div>
          {predictionSeries.length === 0 ? (
            <div className="empty-state">No prediction ticks recorded yet.</div>
          ) : (
            <div style={{ width: '100%', height: 240 }}>
              <ResponsiveContainer>
                <AreaChart data={predictionSeries}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border-subtle)" />
                  <XAxis dataKey="tick" tick={{ fontSize: 11 }} />
                  <YAxis domain={[0, 100]} tick={{ fontSize: 11 }} unit="%" />
                  <Tooltip
                    formatter={(val) => [`${Number(val ?? 0).toFixed(2)}%`, 'Failure Prob']}
                  />
                  <ReferenceLine y={20} stroke="#d97706" strokeDasharray="4 4" />
                  <ReferenceLine y={50} stroke="#ea580c" strokeDasharray="4 4" />
                  <ReferenceLine y={80} stroke="#dc2626" strokeDasharray="4 4" />
                  <Area
                    type="monotone"
                    dataKey="prob"
                    stroke="#2563eb"
                    fill="rgba(37, 99, 235, 0.18)"
                    strokeWidth={2}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>

        <div className="card">
          <div className="card-header">
            <h3 className="card-title">Sensor Telemetry History</h3>
            <span className="card-subtitle">Torque [Nm], Tool Wear [min], Temperatures [K]</span>
          </div>
          {telemetrySeries.length === 0 ? (
            <div className="empty-state">No telemetry history recorded yet.</div>
          ) : (
            <div style={{ width: '100%', height: 240 }}>
              <ResponsiveContainer>
                <LineChart data={telemetrySeries}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--border-subtle)" />
                  <XAxis dataKey="tick" tick={{ fontSize: 11 }} />
                  <YAxis tick={{ fontSize: 11 }} />
                  <Tooltip />
                  <Legend />
                  <Line type="monotone" dataKey="processTemp" name="Process K" stroke="#dc2626" dot={false} />
                  <Line type="monotone" dataKey="airTemp" name="Air K" stroke="#0284c7" dot={false} />
                  <Line type="monotone" dataKey="torque" name="Torque Nm" stroke="#d97706" dot={false} />
                  <Line type="monotone" dataKey="wear" name="Wear min" stroke="#7c3aed" dot={false} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>
      </div>

      <ShapExplanationCard
        explanation={explanationRes?.explanation ?? null}
        status={explanationRes?.shap_explanation_status ?? machine.shap_explanation_status}
        predictionTick={explanationRes?.prediction_tick ?? machine.latest_prediction_tick}
        explanationTick={explanationRes?.explanation_tick ?? machine.latest_explanation_tick}
        errorText={explanationRes?.explanation_error ?? machine.last_explanation_error}
      />

      <div className="card">
        <div className="card-header">
          <h3 className="card-title">Control Event History</h3>
          <span className="card-subtitle">
            Showing latest {controlHist?.items.length ?? 0} of {controlHist?.total_available ?? 0}
          </span>
        </div>
        {!controlHist || controlHist.items.length === 0 ? (
          <div className="empty-state">No control events logged yet.</div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Tick</th>
                  <th>Transition</th>
                  <th>Action</th>
                  <th>Risk</th>
                  <th>Prob</th>
                  <th>Reason</th>
                  <th>Time</th>
                </tr>
              </thead>
              <tbody>
                {[...controlHist.items].reverse().map((ev) => (
                  <tr key={ev.event_id}>
                    <td className="mono">#{ev.tick_count}</td>
                    <td className="mono">
                      {ev.previous_state} → {ev.new_state}
                    </td>
                    <td>{ev.executed_action}</td>
                    <td>
                      <RiskLevelBadge risk={ev.risk_level} />
                    </td>
                    <td className="mono">{formatProbability(ev.failure_probability)}</td>
                    <td>{ev.reason}</td>
                    <td>{formatTimestamp(ev.timestamp)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
