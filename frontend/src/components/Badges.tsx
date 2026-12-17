import {
  Activity,
  AlertOctagon,
  AlertTriangle,
  CheckCircle2,
  Clock,
  HelpCircle,
  PauseCircle,
  ShieldAlert,
  Wifi,
  WifiOff,
  Wrench,
} from 'lucide-react';
import type { WsConnectionState } from '../api/websocket';
import type { MachineState, MaintenancePriority, MaintenanceStatus } from '../types/api';

export function MachineStateBadge({
  state,
  emergencyLockout,
}: {
  state: MachineState | string;
  emergencyLockout?: boolean;
}) {
  if (emergencyLockout) {
    return (
      <span className="badge badge-emergency">
        <ShieldAlert size={13} />
        LOCKOUT ({state})
      </span>
    );
  }
  switch (state) {
    case 'RUNNING':
      return (
        <span className="badge badge-normal">
          <Activity size={13} />
          RUNNING
        </span>
      );
    case 'SLOWED':
      return (
        <span className="badge badge-warning">
          <AlertTriangle size={13} />
          SLOWED
        </span>
      );
    case 'MAINTENANCE':
      return (
        <span className="badge badge-info">
          <Wrench size={13} />
          MAINTENANCE
        </span>
      );
    case 'STOPPED':
      return (
        <span className="badge badge-critical">
          <PauseCircle size={13} />
          STOPPED
        </span>
      );
    default:
      return (
        <span className="badge badge-neutral">
          <Clock size={13} />
          {state || 'IDLE'}
        </span>
      );
  }
}

export function RiskLevelBadge({ risk }: { risk: string }) {
  switch (risk) {
    case 'NORMAL':
      return (
        <span className="badge badge-normal">
          <CheckCircle2 size={13} />
          NORMAL
        </span>
      );
    case 'WARNING':
      return (
        <span className="badge badge-warning">
          <AlertTriangle size={13} />
          WARNING
        </span>
      );
    case 'CRITICAL':
      return (
        <span className="badge badge-critical">
          <AlertOctagon size={13} />
          CRITICAL
        </span>
      );
    case 'EMERGENCY':
      return (
        <span className="badge badge-emergency">
          <ShieldAlert size={13} />
          EMERGENCY
        </span>
      );
    default:
      return (
        <span className="badge badge-neutral">
          <HelpCircle size={13} />
          {risk || 'UNKNOWN'}
        </span>
      );
  }
}

export function PriorityBadge({ priority }: { priority: MaintenancePriority | string }) {
  switch (priority) {
    case 'CRITICAL':
      return <span className="badge badge-emergency">CRITICAL</span>;
    case 'HIGH':
      return <span className="badge badge-critical">HIGH</span>;
    case 'MEDIUM':
      return <span className="badge badge-warning">MEDIUM</span>;
    default:
      return <span className="badge badge-info">LOW</span>;
  }
}

export function MaintenanceStatusBadge({ status }: { status: MaintenanceStatus | string }) {
  switch (status) {
    case 'COMPLETED':
      return <span className="badge badge-normal">COMPLETED</span>;
    case 'AWAITING_RECOVERY':
      return <span className="badge badge-critical">AWAITING RECOVERY</span>;
    case 'IN_PROGRESS':
      return <span className="badge badge-info">IN PROGRESS</span>;
    case 'ACCEPTED':
    case 'ASSIGNED':
      return <span className="badge badge-warning">{status}</span>;
    case 'CANCELLED':
      return <span className="badge badge-neutral">CANCELLED</span>;
    default:
      return <span className="badge badge-neutral">{status}</span>;
  }
}

export function WsStatusBadge({ state }: { state: WsConnectionState }) {
  if (state === 'connected') {
    return (
      <span className="badge badge-normal" title="Live WebSocket stream active">
        <Wifi size={13} />
        LIVE STREAM
      </span>
    );
  }
  if (state === 'connecting' || state === 'reconnecting') {
    return (
      <span className="badge badge-warning" title="Reconnecting to WebSocket">
        <Wifi size={13} />
        {state === 'connecting' ? 'CONNECTING' : 'RECONNECTING'}
      </span>
    );
  }
  return (
    <span className="badge badge-emergency" title="WebSocket disconnected">
      <WifiOff size={13} />
      OFFLINE
    </span>
  );
}
