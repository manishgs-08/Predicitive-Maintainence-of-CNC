import { AlertTriangle } from 'lucide-react';

export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel,
  confirmVariant = 'danger',
  busy = false,
  reasonLabel,
  reasonValue,
  reasonPlaceholder,
  onReasonChange,
  onCancel,
  onConfirm,
}: {
  open: boolean;
  title: string;
  description: string;
  confirmLabel: string;
  confirmVariant?: 'danger' | 'primary' | 'warning' | 'success';
  busy?: boolean;
  reasonLabel?: string;
  reasonValue?: string;
  reasonPlaceholder?: string;
  onReasonChange?: (value: string) => void;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  if (!open) return null;

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" onClick={onCancel}>
      <div
        className={`modal-card ${confirmVariant === 'danger' ? 'modal-critical' : ''}`}
        onClick={(e) => e.stopPropagation()}
      >
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '10px',
            color: confirmVariant === 'danger' ? 'var(--status-emergency)' : 'var(--accent)',
          }}
        >
          <AlertTriangle size={22} />
          <h3 style={{ fontSize: '1.04rem' }}>{title}</h3>
        </div>
        <p style={{ fontSize: '0.88rem', lineHeight: 1.5, color: 'var(--text-secondary)' }}>
          {description}
        </p>

        {reasonLabel && onReasonChange && (
          <div className="form-field">
            <label className="form-label">{reasonLabel}</label>
            <input
              className="input"
              placeholder={reasonPlaceholder}
              value={reasonValue ?? ''}
              onChange={(e) => onReasonChange(e.target.value)}
            />
          </div>
        )}

        <div className="row-actions" style={{ justifyContent: 'flex-end' }}>
          <button type="button" className="btn btn-secondary" onClick={onCancel} disabled={busy}>
            Cancel
          </button>
          <button
            type="button"
            className={`btn btn-${confirmVariant}`}
            disabled={busy}
            onClick={onConfirm}
          >
            {busy ? 'Processing...' : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
