import React, { useState } from 'react';
import { X } from 'lucide-react';
import * as api from '../api/endpoints';
import type { MachineResponse, MaintenancePriority, MaintenanceRequest } from '../types/api';

export function ReportIssueModal({
  machines,
  defaultMachineId,
  onClose,
  onCreated,
}: {
  machines: MachineResponse[];
  defaultMachineId?: string;
  onClose: () => void;
  onCreated: (req: MaintenanceRequest) => void;
}) {
  const [machineId, setMachineId] = useState(defaultMachineId || machines[0]?.machine_id || '');
  const [category, setCategory] = useState('ABNORMAL_VIBRATION');
  const [priority, setPriority] = useState<MaintenancePriority>('MEDIUM');
  const [description, setDescription] = useState('');
  const [notes, setNotes] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!machineId) return;
    setBusy(true);
    setError(null);
    try {
      const created = await api.createMaintenanceRequest({
        machine_id: machineId,
        issue_category: category,
        issue_description: description.trim(),
        notes: notes.trim() || null,
        priority,
      });
      onCreated(created);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to submit issue report');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <div className="card-header" style={{ marginBottom: 0 }}>
          <div>
            <h3 className="card-title">Report Machine Issue</h3>
            <p className="card-subtitle">
              Submitting an issue logs a maintenance request without stopping a running machine.
            </p>
          </div>
          <button type="button" className="btn btn-ghost btn-sm" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <form
          onSubmit={(e) => void handleSubmit(e)}
          style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}
        >
          <div className="form-field">
            <label className="form-label">Machine</label>
            <select
              className="select"
              value={machineId}
              onChange={(e) => setMachineId(e.target.value)}
              required
            >
              {machines.map((m) => (
                <option key={m.machine_id} value={m.machine_id}>
                  {m.machine_name} ({m.machine_id})
                </option>
              ))}
            </select>
          </div>

          <div className="form-grid">
            <div className="form-field">
              <label className="form-label">Issue Category</label>
              <select
                className="select"
                value={category}
                onChange={(e) => setCategory(e.target.value)}
              >
                <option value="ABNORMAL_VIBRATION">Abnormal Vibration / Chatter</option>
                <option value="OVERHEATING">Overheating / Coolant Issue</option>
                <option value="TOOL_WEAR">Tool Wear / Surface Finish</option>
                <option value="SPINDLE_NOISE">Spindle / Bearing Noise</option>
                <option value="OTHER">Other Operational Issue</option>
              </select>
            </div>
            <div className="form-field">
              <label className="form-label">Priority</label>
              <select
                className="select"
                value={priority}
                onChange={(e) => setPriority(e.target.value as MaintenancePriority)}
              >
                <option value="LOW">LOW</option>
                <option value="MEDIUM">MEDIUM</option>
                <option value="HIGH">HIGH</option>
                <option value="CRITICAL">CRITICAL</option>
              </select>
            </div>
          </div>

          <div className="form-field">
            <label className="form-label">Issue Description</label>
            <textarea
              className="textarea"
              placeholder="Describe observed symptoms, noise, or part quality concern..."
              minLength={3}
              maxLength={1000}
              required
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </div>

          <div className="form-field">
            <label className="form-label">Additional Notes (Optional)</label>
            <input
              className="input"
              maxLength={500}
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
            />
          </div>

          {error && (
            <div className="banner banner-danger">
              <span>{error}</span>
            </div>
          )}

          <div className="row-actions" style={{ justifyContent: 'flex-end' }}>
            <button type="button" className="btn btn-secondary" onClick={onClose}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={busy || !machineId}>
              {busy ? 'Submitting...' : 'Submit Issue Report'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
