import { apiRequest } from './client';
import type {
  AssignmentPayload,
  AssignmentResponse,
  AuditRecordResponse,
  ControlHistoryResponse,
  CreateUserRequest,
  FleetSummaryResponse,
  HealthResponse,
  LoginResponse,
  MachineExplanationResponse,
  MachinePredictionResponse,
  MachineRegisterRequest,
  MachineResponse,
  MaintenanceRecord,
  MaintenanceRecordCreate,
  MaintenanceRequest,
  MaintenanceRequestCreate,
  ManualPredictRequest,
  ManualPredictResponse,
  NotificationResponse,
  PredictionHistoryResponse,
  RecoverMachineRequest,
  ScenariosResponse,
  SystemStatusResponse,
  TelemetryHistoryResponse,
  TelemetryResponse,
  UpdateUserRequest,
  UserResponse,
  WsTicketResponse,
} from '../types/api';

// Auth
export const login = (username: string, password: string) =>
  apiRequest<LoginResponse>('/api/v1/auth/login', {
    method: 'POST',
    body: { username, password },
    skipAuth: true,
    suppressUnauthorizedCallback: true,
  });

export const fetchMe = () => apiRequest<UserResponse>('/api/v1/auth/me');

export const logout = () =>
  apiRequest<void>('/api/v1/auth/logout', {
    method: 'POST',
    suppressUnauthorizedCallback: true,
  });

export const issueWsTicket = () =>
  apiRequest<WsTicketResponse>('/api/v1/auth/ws-ticket', {
    method: 'POST',
  });

// System & Observability
export const fetchHealth = () =>
  apiRequest<HealthResponse>('/health', { skipAuth: true, suppressUnauthorizedCallback: true });

export const fetchSystemStatus = () => apiRequest<SystemStatusResponse>('/api/v1/system/status');

export const fetchFleetSummary = () => apiRequest<FleetSummaryResponse>('/api/v1/system/summary');

export const fetchScenarios = () => apiRequest<ScenariosResponse>('/api/v1/system/scenarios');

export const fetchAuditLogs = (params?: { machine_id?: string; operation?: string; limit?: number }) => {
  const qs = new URLSearchParams();
  if (params?.machine_id) qs.set('machine_id', params.machine_id);
  if (params?.operation) qs.set('operation', params.operation);
  if (params?.limit) qs.set('limit', String(params.limit));
  const q = qs.toString();
  return apiRequest<AuditRecordResponse[]>(`/api/v1/system/audit${q ? `?${q}` : ''}`);
};

// Users (Manager only)
export const fetchUsers = (role?: string) => {
  const qs = role ? `?role=${encodeURIComponent(role)}` : '';
  return apiRequest<UserResponse[]>(`/api/v1/users${qs}`);
};

export const createUser = (payload: CreateUserRequest) =>
  apiRequest<UserResponse>('/api/v1/users', { method: 'POST', body: payload });

export const updateUser = (userId: string, payload: UpdateUserRequest) =>
  apiRequest<UserResponse>(`/api/v1/users/${encodeURIComponent(userId)}`, {
    method: 'PATCH',
    body: payload,
  });

// Assignments
export const fetchAssignments = () => apiRequest<AssignmentResponse[]>('/api/v1/assignments');

export const createAssignment = (payload: AssignmentPayload) =>
  apiRequest<AssignmentResponse>('/api/v1/assignments', {
    method: 'POST',
    body: payload,
  });

export const updateAssignment = (
  assignmentId: string,
  payload: Omit<AssignmentPayload, 'machine_id'>,
) =>
  apiRequest<AssignmentResponse>(`/api/v1/assignments/${encodeURIComponent(assignmentId)}`, {
    method: 'PATCH',
    body: payload,
  });

export const deleteAssignment = (assignmentId: string) =>
  apiRequest<void>(`/api/v1/assignments/${encodeURIComponent(assignmentId)}`, {
    method: 'DELETE',
  });

// Machines
export const fetchMachines = () => apiRequest<MachineResponse[]>('/api/v1/machines');

export const fetchMachine = (machineId: string) =>
  apiRequest<MachineResponse>(`/api/v1/machines/${encodeURIComponent(machineId)}`);

export const registerMachine = (payload: MachineRegisterRequest) =>
  apiRequest<MachineResponse>('/api/v1/machines', {
    method: 'POST',
    body: payload,
  });

export const removeMachine = (machineId: string) =>
  apiRequest<void>(`/api/v1/machines/${encodeURIComponent(machineId)}`, {
    method: 'DELETE',
  });

export const startMachine = (
  machineId: string,
  payload?: { session_id?: string; max_ticks?: number },
) =>
  apiRequest<MachineResponse>(`/api/v1/machines/${encodeURIComponent(machineId)}/start`, {
    method: 'POST',
    body: payload,
  });

export const stopMachine = (
  machineId: string,
  payload?: { emergency?: boolean; reason?: string; stop_task?: boolean },
) =>
  apiRequest<MachineResponse>(`/api/v1/machines/${encodeURIComponent(machineId)}/stop`, {
    method: 'POST',
    body: payload,
  });

export const slowMachine = (machineId: string, speedFactor: number) =>
  apiRequest<MachineResponse>(`/api/v1/machines/${encodeURIComponent(machineId)}/slow`, {
    method: 'POST',
    body: { speed_factor: speedFactor },
  });

export const enterMaintenance = (machineId: string) =>
  apiRequest<MachineResponse>(`/api/v1/machines/${encodeURIComponent(machineId)}/maintenance`, {
    method: 'POST',
  });

export const recoverMachine = (machineId: string, payload: RecoverMachineRequest) =>
  apiRequest<MachineResponse>(`/api/v1/machines/${encodeURIComponent(machineId)}/recover`, {
    method: 'POST',
    body: payload,
  });

export const changeMachineScenario = (
  machineId: string,
  scenario: string,
  degradationRateMultiplier?: number,
) =>
  apiRequest<MachineResponse>(`/api/v1/machines/${encodeURIComponent(machineId)}/scenario`, {
    method: 'PATCH',
    body:
      degradationRateMultiplier !== undefined
        ? { scenario, degradation_rate_multiplier: degradationRateMultiplier }
        : { scenario },
  });

// Telemetry, Prediction, SHAP & Control History
export const fetchLatestTelemetry = (machineId: string) =>
  apiRequest<TelemetryResponse>(`/api/v1/machines/${encodeURIComponent(machineId)}/telemetry`);

export const fetchTelemetryHistory = (machineId: string, limit = 100) =>
  apiRequest<TelemetryHistoryResponse>(
    `/api/v1/machines/${encodeURIComponent(machineId)}/telemetry/history?limit=${limit}`,
  );

export const fetchMachinePrediction = (machineId: string) =>
  apiRequest<MachinePredictionResponse>(
    `/api/v1/machines/${encodeURIComponent(machineId)}/prediction`,
  );

export const fetchPredictionHistory = (machineId: string, limit = 100) =>
  apiRequest<PredictionHistoryResponse>(
    `/api/v1/machines/${encodeURIComponent(machineId)}/prediction/history?limit=${limit}`,
  );

export const fetchMachineExplanation = (machineId: string) =>
  apiRequest<MachineExplanationResponse>(
    `/api/v1/machines/${encodeURIComponent(machineId)}/explanation`,
  );

export const fetchControlHistory = (machineId: string, limit = 100) =>
  apiRequest<ControlHistoryResponse>(
    `/api/v1/machines/${encodeURIComponent(machineId)}/control/history?limit=${limit}`,
  );

// Maintenance Workflow
export const fetchMaintenanceRequests = (params?: { machine_id?: string; status?: string }) => {
  const qs = new URLSearchParams();
  if (params?.machine_id) qs.set('machine_id', params.machine_id);
  if (params?.status) qs.set('status', params.status);
  const q = qs.toString();
  return apiRequest<MaintenanceRequest[]>(`/api/v1/maintenance/requests${q ? `?${q}` : ''}`);
};

export const createMaintenanceRequest = (payload: MaintenanceRequestCreate) =>
  apiRequest<MaintenanceRequest>('/api/v1/maintenance/requests', {
    method: 'POST',
    body: payload,
  });

export const fetchMaintenanceRecords = (machineId?: string) => {
  const qs = machineId ? `?machine_id=${encodeURIComponent(machineId)}` : '';
  return apiRequest<MaintenanceRecord[]>(`/api/v1/maintenance/records${qs}`);
};

export const assignMaintenanceTechnician = (
  requestId: string,
  payload: { technician_id: string; priority?: string; notes?: string },
) =>
  apiRequest<MaintenanceRequest>(
    `/api/v1/maintenance/requests/${encodeURIComponent(requestId)}/assign`,
    { method: 'POST', body: payload },
  );

export const acceptMaintenanceTask = (requestId: string) =>
  apiRequest<MaintenanceRequest>(
    `/api/v1/maintenance/requests/${encodeURIComponent(requestId)}/accept`,
    { method: 'POST' },
  );

export const startMaintenanceTask = (requestId: string) =>
  apiRequest<MaintenanceRequest>(
    `/api/v1/maintenance/requests/${encodeURIComponent(requestId)}/start`,
    { method: 'POST' },
  );

export const createMaintenanceRecord = (requestId: string, payload: MaintenanceRecordCreate) =>
  apiRequest<{ request: MaintenanceRequest; record: MaintenanceRecord }>(
    `/api/v1/maintenance/requests/${encodeURIComponent(requestId)}/records`,
    { method: 'POST', body: payload },
  );

export const completeMaintenanceRequest = (requestId: string, notes?: string) =>
  apiRequest<MaintenanceRequest>(
    `/api/v1/maintenance/requests/${encodeURIComponent(requestId)}/complete`,
    { method: 'POST', body: notes ? { notes } : {} },
  );

export const recoverMaintenanceRequest = (requestId: string, payload: RecoverMachineRequest) =>
  apiRequest<MachineResponse>(
    `/api/v1/maintenance/requests/${encodeURIComponent(requestId)}/recover`,
    { method: 'POST', body: payload },
  );

// Notifications
export const fetchNotifications = (params?: {
  unread_only?: boolean;
  unacknowledged_only?: boolean;
  severity?: string;
  machine_id?: string;
  limit?: number;
}) => {
  const qs = new URLSearchParams();
  if (params?.unread_only) qs.set('unread_only', 'true');
  if (params?.unacknowledged_only) qs.set('unacknowledged_only', 'true');
  if (params?.severity) qs.set('severity', params.severity);
  if (params?.machine_id) qs.set('machine_id', params.machine_id);
  if (params?.limit) qs.set('limit', String(params.limit));
  const q = qs.toString();
  return apiRequest<NotificationResponse[]>(`/api/v1/notifications${q ? `?${q}` : ''}`);
};

export const fetchUnreadCount = () =>
  apiRequest<{ unread_count: number }>('/api/v1/notifications/unread-count');

export const markNotificationRead = (notificationId: string) =>
  apiRequest<NotificationResponse>(
    `/api/v1/notifications/${encodeURIComponent(notificationId)}/read`,
    { method: 'POST' },
  );

export const acknowledgeNotification = (notificationId: string) =>
  apiRequest<NotificationResponse>(
    `/api/v1/notifications/${encodeURIComponent(notificationId)}/acknowledge`,
    { method: 'POST' },
  );

export const markAllNotificationsRead = () =>
  apiRequest<{ marked_read: number }>('/api/v1/notifications/read-all', {
    method: 'POST',
  });

// Stateless Manual Prediction
export const runManualPrediction = (payload: ManualPredictRequest) =>
  apiRequest<ManualPredictResponse>('/api/v1/predict', {
    method: 'POST',
    body: payload,
  });
