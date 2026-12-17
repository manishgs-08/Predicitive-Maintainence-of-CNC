import { ApiError, buildWsUrl } from './client';
import { issueWsTicket } from './endpoints';
import type { WsEnvelope } from '../types/api';

export type WsConnectionState = 'disconnected' | 'connecting' | 'connected' | 'reconnecting';

interface FleetWebSocketClientOptions {
  onEvent: (envelope: WsEnvelope) => void;
  onStatusChange: (state: WsConnectionState, detail?: string) => void;
  onReconnectSuccess: () => void;
  onAuthFailure: () => void;
}

const BACKOFF_SCHEDULE_MS = [1000, 2000, 4000, 8000, 15000];

export class FleetWebSocketClient {
  private ws: WebSocket | null = null;
  private stopped = false;
  private retryAttempt = 0;
  private reconnectTimer: number | null = null;
  private hasConnectedOnce = false;
  private options: FleetWebSocketClientOptions;

  constructor(options: FleetWebSocketClientOptions) {
    this.options = options;
  }

  public start(): void {
    this.stopped = false;
    this.retryAttempt = 0;
    this.hasConnectedOnce = false;
    void this.connect();
  }

  public stop(): void {
    this.stopped = true;
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.ws) {
      try {
        this.ws.close(1000, 'Client disconnect');
      } catch {
        // Ignore close errors during cleanup
      }
      this.ws = null;
    }
    this.options.onStatusChange('disconnected');
  }

  private async connect(): Promise<void> {
    if (this.stopped) return;

    this.options.onStatusChange(this.hasConnectedOnce ? 'reconnecting' : 'connecting');

    let ticket: string;
    try {
      const resp = await issueWsTicket();
      ticket = resp.ticket;
    } catch (err) {
      if (this.stopped) return;
      if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
        this.stopped = true;
        this.options.onStatusChange('disconnected', 'Session expired');
        this.options.onAuthFailure();
        return;
      }
      this.scheduleReconnect('Unable to obtain WebSocket ticket');
      return;
    }

    if (this.stopped) return;

    const url = buildWsUrl('/ws/machines', ticket);
    let socket: WebSocket;
    try {
      socket = new WebSocket(url);
    } catch {
      this.scheduleReconnect('Failed to open WebSocket');
      return;
    }
    this.ws = socket;

    socket.onopen = () => {
      if (this.stopped || this.ws !== socket) return;
      const wasReconnect = this.hasConnectedOnce;
      this.hasConnectedOnce = true;
      this.retryAttempt = 0;
      this.options.onStatusChange('connected');
      if (wasReconnect) {
        this.options.onReconnectSuccess();
      }
    };

    socket.onmessage = (event: MessageEvent<string>) => {
      if (this.stopped || this.ws !== socket) return;
      try {
        const envelope = JSON.parse(event.data) as WsEnvelope;
        if (envelope && typeof envelope.event === 'string') {
          this.options.onEvent(envelope);
        }
      } catch {
        // Ignore malformed frames
      }
    };

    socket.onclose = (event: CloseEvent) => {
      if (this.ws === socket) {
        this.ws = null;
      }
      if (this.stopped) return;

      if (event.code === 4401) {
        // Ticket invalid/expired or session revoked: retry with a fresh ticket once if under cap,
        // otherwise verify via auth failure callback if ticket endpoint returns 401.
        if (this.retryAttempt >= 2) {
          this.options.onStatusChange('disconnected', 'WebSocket authentication rejected (4401)');
          this.options.onAuthFailure();
          return;
        }
        this.scheduleReconnect('WebSocket ticket rejected (4401); refreshing ticket');
        return;
      }

      this.scheduleReconnect(event.reason || `Connection closed (${event.code})`);
    };

    socket.onerror = () => {
      // onclose will handle backoff and state transition
    };
  }

  private scheduleReconnect(reason: string): void {
    if (this.stopped) return;
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
    }
    const delay =
      BACKOFF_SCHEDULE_MS[Math.min(this.retryAttempt, BACKOFF_SCHEDULE_MS.length - 1)];
    this.retryAttempt += 1;
    this.options.onStatusChange(
      'reconnecting',
      `${reason}. Retrying in ${Math.round(delay / 1000)}s...`,
    );
    this.reconnectTimer = window.setTimeout(() => {
      this.reconnectTimer = null;
      void this.connect();
    }, delay);
  }
}
