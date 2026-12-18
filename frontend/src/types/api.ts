export type UserRole = 'WORKER' | 'MANAGER' | 'TECHNICIAN';

export type MachineState = 'IDLE' | 'RUNNING' | 'SLOWED' | 'STOPPED' | 'MAINTENANCE';

export type MachineType = 'L' | 'M' | 'H';

export type RiskLevel = 'NORMAL' | 'WARNING' | 'CRITICAL' | 'EMERGENCY' | 'UNKNOWN';

export type ShapStatus = 'available' | 'pending' | 'error' | 'disabled' | 'unavailable';

export type PredictionFreshness = 'current' | 'stale' | 'unavailable';

export type MaintenancePriority = 'LOW' | 'MEDIUM' | 'HIGH' | 'CRITICAL';

export type MaintenanceStatus =
  | 'OPEN'
  | 'ASSIGNED'
  | 'ACCEPTED'
  | 'IN_PROGRESS'
  | 'AWAITING_RECOVERY'
  | 'COMPLETED'
  | 'CANCELLED';

export type MaintenanceSource = 'AI_ALERT' | 'WORKER_REPORT' | 'MANAGER_INITIATED';

export type NotificationSeverity = 'INFO' | 'SUCCESS' | 'WARNING' | 'HIGH' | 'CRITICAL';

export interface SensorReadings {
  Type: MachineType | string;
  'Air temperature [K]': number;
  'Process temperature [K]': number;
  'Rotational speed [rpm]': number;
  'Torque [Nm]': number;
  'Tool wear [min]': number;
  // Optional fallback keys if serialized without alias
  machine_type?: string;
  air_temperature?: number;
  process_temperature?: number;
  rotational_speed?: number;
  torque?: number;
  tool_wear?: number;
}

export interface ShapContribution {
  feature: string;
  value: string | number;
  shap_value: number;
  abs_shap_value: number;
  direction: 'increases_risk' | 'decreases_risk' | 'neutral';
  impact_share_pct: number;
  impact_level: 'high' | 'moderate' | 'low';
}

export interface ShapExplanation {
  base_value: number;
  model_margin: number;
  shap_probability: number;
  output_space: string;
  contributions: ShapContribution[];
  top_contributors: ShapContribution[];
  raw_encoded_contributions: Record<string, number>;
  disclaimer: string;
}

export interface PredictionPayload {
  prediction: number;
  failure_probability: number | null;
  status: string;
}

export interface DegradationState {
  mechanical_degradation: number;
  thermal_degradation: number;
  wear_acceleration_factor: number;
  operating_time_seconds: number;
  degradation_profile: string;
  degradation_rate_multiplier: number;
  synthetic_notice: string;
}

export interface MachineResponse {
  machine_id: string;
  machine_name: string;
  machine_type: MachineType | string;
  scenario: string;
  current_status: MachineState;
  task_running: boolean;
  speed_factor: number;
  ai_slowed: boolean;
  tick_count: number;
  timestamp: string;
  latest_sensor_readings: SensorReadings;
  failure_probability: number | null;
  risk_level: RiskLevel | string;
  ai_recommended_action: string;
  executed_action: string;
  maintenance_required: boolean;
  emergency_lockout: boolean;
  control_enabled: boolean;
  shap_enabled: boolean;
  shap_explanation_status: ShapStatus;
  prediction_freshness: PredictionFreshness;
  latest_prediction_tick: number | null;
  latest_explanation_tick: number | null;
  last_maintenance_notes: string | null;
  last_error: string | null;
  last_prediction_error: string | null;
  last_explanation_error: string | null;
  control_history_count: number;
  degradation_state?: DegradationState | null;
  prototype_notice: string;
}

export interface TelemetryResponse {
  machine_id: string;
  tick_count: number;
  current_status: MachineState;
  timestamp: string;
  readings: SensorReadings;
}

export interface TelemetryHistoryItem {
  machine_id: string;
  tick_count: number;
  machine_status: MachineState;
  scenario: string;
  timestamp: string;
  readings: SensorReadings;
}

export interface TelemetryHistoryResponse {
  machine_id: string;
  limit: number;
  total_available: number;
  items: TelemetryHistoryItem[];
}

export interface MachinePredictionResponse {
  machine_id: string;
  current_tick: number;
  prediction_tick: number | null;
  prediction_freshness: PredictionFreshness;
  timestamp: string | null;
  prediction: PredictionPayload | null;
  failure_probability: number | null;
  risk_level: RiskLevel | string;
  ai_recommended_action: string;
  shap_explanation_status: ShapStatus;
  prediction_error: string | null;
}

export interface PredictionHistoryItem {
  machine_id: string;
  tick_count: number;
  machine_status: MachineState;
  timestamp: string;
  readings: SensorReadings;
  prediction: PredictionPayload | null;
  failure_probability: number | null;
  risk_level: RiskLevel | string;
  shap_status: ShapStatus;
  has_explanation: boolean;
  prediction_error: string | null;
  explanation_error: string | null;
}

export interface PredictionHistoryResponse {
  machine_id: string;
  limit: number;
  total_available: number;
  items: PredictionHistoryItem[];
}

export interface MachineExplanationResponse {
  machine_id: string;
  current_tick: number;
  prediction_tick: number | null;
  explanation_tick: number | null;
  shap_explanation_status: ShapStatus;
  output_space: string;
  explanation: ShapExplanation | null;
  explanation_error: string | null;
}

export interface ControlEvent {
  event_id: string;
  machine_id: string;
  tick_count: number;
  timestamp: string;
  failure_probability: number | null;
  risk_level: string;
  previous_state: string;
  new_state: string;
  recommended_action: string;
  executed_action: string;
  reason: string;
  shap_status: string;
  shap_reference: Record<string, unknown> | null;
  emergency_lockout: boolean;
}

export interface ControlHistoryResponse {
  machine_id: string;
  limit: number;
  total_available: number;
  items: ControlEvent[];
}

export interface ManualPredictRequest {
  Type: MachineType;
  'Air temperature [K]': number;
  'Process temperature [K]': number;
  'Rotational speed [rpm]': number;
  'Torque [Nm]': number;
  'Tool wear [min]': number;
  include_shap: boolean;
}

export interface ManualPredictResponse {
  input: Record<string, unknown>;
  prediction: PredictionPayload;
  failure_probability: number;
  risk_level: RiskLevel | string;
  recommended_action: string;
  speed_recommendation: string;
  maintenance_required: boolean;
  explanation_status: 'available' | 'error' | 'disabled';
  output_space: string;
  explanation: ShapExplanation | null;
  explanation_error: string | null;
  prototype_notice: string;
}

export interface HealthResponse {
  status: 'ok';
  service: string;
  version: string;
  timestamp: string;
  registered_machines: number;
  active_simulation_tasks: number;
  prototype_notice: string;
}

export interface SystemStatusResponse {
  status: string;
  timestamp: string;
  total_machines: number;
  max_machines: number;
  active_simulation_tasks: number;
  websocket_clients: number;
  model_loaded: boolean;
  explainer_warmed: boolean;
  prototype_notice: string;
}

export interface FleetSummaryResponse {
  timestamp: string;
  total_registered_machines: number;
  running_machines: number;
  slowed_machines: number;
  stopped_machines: number;
  idle_machines: number;
  maintenance_machines: number;
  emergency_lockout_machines: number;
  maintenance_required_machines: number;
  active_simulation_tasks: number;
  counts_by_risk_level: Record<string, number>;
  latest_failure_probabilities: Record<string, number | null>;
}

export interface ScenarioInfo {
  name: string;
  description: string;
}

export interface ScenariosResponse {
  scenarios: ScenarioInfo[];
  machine_states: MachineState[];
  machine_types: MachineType[];
}

export interface UserResponse {
  user_id: string;
  full_name: string;
  username: string;
  email: string | null;
  role: UserRole;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface LoginResponse {
  access_token: string;
  token_type: 'bearer';
  expires_at: string;
  session_id: string;
  user: UserResponse;
}

export interface WsTicketResponse {
  ticket: string;
  expires_in_seconds: number;
}

export interface CreateUserRequest {
  full_name: string;
  username: string;
  email?: string | null;
  password: string;
  role: 'WORKER';
}

export interface UpdateUserRequest {
  full_name?: string;
  email?: string | null;
  is_active?: boolean;
}

export interface AssignmentResponse {
  assignment_id: string;
  machine_id: string;
  worker_id: string | null;
  technician_id: string | null;
  worker_username: string | null;
  worker_name: string | null;
  technician_username: string | null;
  technician_name: string | null;
  assigned_by: string;
  assigned_at: string;
  updated_at: string;
  is_active: boolean;
}

export interface AssignmentPayload {
  machine_id: string;
  worker_id?: string | null;
  technician_id?: string | null;
}

export interface MachineRegisterRequest {
  machine_id: string;
  machine_name?: string | null;
  machine_type: MachineType;
  scenario: string;
  tick_interval: number;
  seed?: number | null;
  max_history: number;
  ai_enabled: boolean;
  control_enabled: boolean;
  shap_enabled: boolean;
  critical_confirm_ticks: number;
  recovery_confirm_ticks: number;
  degradation_profile?: 'auto' | 'balanced' | 'mechanical' | 'thermal' | 'tool_wear';
  degradation_rate_multiplier?: number;
}

export interface MaintenanceRequest {
  request_id: string;
  machine_id: string;
  incident_key: string | null;
  request_source: MaintenanceSource;
  reported_by: string | null;
  reported_by_username: string | null;
  reported_by_name: string | null;
  issue_category: string;
  issue_description: string;
  notes: string | null;
  priority: MaintenancePriority;
  status: MaintenanceStatus;
  assigned_technician_id: string | null;
  assigned_technician_username: string | null;
  assigned_technician_name: string | null;
  assigned_manager_id: string | null;
  assigned_manager_username: string | null;
  assigned_manager_name: string | null;
  occurrence_count: number;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface MaintenanceRequestCreate {
  machine_id: string;
  issue_category: string;
  issue_description: string;
  notes?: string | null;
  priority: MaintenancePriority;
}

export interface MaintenanceRecord {
  record_id: string;
  maintenance_request_id: string;
  machine_id: string;
  technician_id: string;
  technician_username: string | null;
  technician_name: string | null;
  inspection_notes: string;
  diagnosed_issue: string;
  maintenance_performed: string;
  tool_replaced: boolean;
  tool_wear_reset: boolean;
  mechanical_repair?: boolean;
  cooling_serviced?: boolean;
  full_overhaul?: boolean;
  recovery_decision: string;
  recovery_notes: string | null;
  created_at: string;
  recovery_timestamp: string | null;
}

export interface MaintenanceRecordCreate {
  inspection_notes: string;
  diagnosed_issue: string;
  maintenance_performed: string;
  tool_replaced: boolean;
  mechanical_repair?: boolean;
  cooling_serviced?: boolean;
  full_overhaul?: boolean;
  awaiting_recovery: boolean;
}

export interface RecoverMachineRequest {
  request_id?: string | null;
  notes?: string | null;
  reset_tool_wear?: boolean;
  resolve_fault_scenario?: boolean;
  allow_unresolved_override?: boolean;
  confirm_recovery: boolean;
}

export interface NotificationResponse {
  notification_id: string;
  recipient_user_id: string;
  machine_id: string | null;
  maintenance_request_id: string | null;
  incident_id: string | null;
  event_id: string | null;
  event_type: string;
  severity: NotificationSeverity;
  title: string;
  message: string;
  metadata: Record<string, unknown>;
  created_at: string;
  is_read: boolean;
  read_at: string | null;
  is_acknowledged: boolean;
  acknowledged_at: string | null;
}

export interface AuditRecordResponse {
  audit_id: string;
  acting_user_id: string | null;
  acting_username: string | null;
  acting_role: string | null;
  machine_id: string | null;
  operation: string;
  operation_result: 'SUCCESS' | 'DENIED' | 'FAILED';
  metadata: Record<string, unknown>;
  timestamp: string;
}

export interface InitialSnapshotPayload {
  machines: MachineResponse[];
  summary: FleetSummaryResponse;
  unread_notifications: number;
  unacknowledged_notifications: NotificationResponse[];
}

export interface WsEnvelope {
  event_id: string;
  event: string;
  timestamp: string;
  machine_id: string | null;
  state_version?: number | null;
  incident_id?: string | null;
  severity?: NotificationSeverity | string | null;
  previous_state?: string | null;
  new_state?: string | null;
  action_source?: string | null;
  acting_user_id?: string | null;
  acting_username?: string | null;
  maintenance_request_id?: string | null;
  data: unknown;
}
