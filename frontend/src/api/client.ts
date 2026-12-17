const rawBase = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '';
export const API_BASE_URL = rawBase.trim().replace(/\/+$/, '');

export class ApiError extends Error {
  status: number;
  errorCode?: string;
  timestamp?: string;

  constructor(message: string, status: number, errorCode?: string, timestamp?: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.errorCode = errorCode;
    this.timestamp = timestamp;
  }
}

let authToken: string | null = null;
let unauthorizedHandler: (() => void) | null = null;

export function setApiAuthToken(token: string | null): void {
  authToken = token;
}

export function getApiAuthToken(): string | null {
  return authToken;
}

export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

export function buildApiUrl(path: string): string {
  const normalized = path.startsWith('/') ? path : `/${path}`;
  return API_BASE_URL ? `${API_BASE_URL}${normalized}` : normalized;
}

export function buildWsUrl(path: string, ticket: string): string {
  const normalized = path.startsWith('/') ? path : `/${path}`;
  const encodedTicket = encodeURIComponent(ticket);
  if (API_BASE_URL) {
    const wsBase = API_BASE_URL.replace(/^http/i, 'ws');
    return `${wsBase}${normalized}?ticket=${encodedTicket}`;
  }
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${protocol}//${window.location.host}${normalized}?ticket=${encodedTicket}`;
}

interface RequestOptions extends Omit<RequestInit, 'body'> {
  body?: unknown;
  skipAuth?: boolean;
  suppressUnauthorizedCallback?: boolean;
}

function extractErrorMessage(payload: unknown, fallbackStatus: number): {
  detail: string;
  errorCode?: string;
  timestamp?: string;
} {
  if (payload && typeof payload === 'object') {
    const obj = payload as Record<string, unknown>;
    if (typeof obj.detail === 'string') {
      return {
        detail: obj.detail,
        errorCode: typeof obj.error_code === 'string' ? obj.error_code : undefined,
        timestamp: typeof obj.timestamp === 'string' ? obj.timestamp : undefined,
      };
    }
    if (Array.isArray(obj.detail)) {
      const joined = obj.detail
        .map((item) => {
          if (item && typeof item === 'object' && 'msg' in item) {
            const loc = Array.isArray((item as { loc?: unknown }).loc)
              ? (item as { loc: unknown[] }).loc.slice(1).join('.')
              : '';
            return loc ? `${loc}: ${String((item as { msg: unknown }).msg)}` : String((item as { msg: unknown }).msg);
          }
          return JSON.stringify(item);
        })
        .join('; ');
      return { detail: joined || `Request failed with status ${fallbackStatus}` };
    }
  }
  return { detail: `Request failed with status ${fallbackStatus}` };
}

export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { body, headers, skipAuth = false, suppressUnauthorizedCallback = false, ...rest } = options;

  const requestHeaders = new Headers(headers);
  if (body !== undefined && !requestHeaders.has('Content-Type')) {
    requestHeaders.set('Content-Type', 'application/json');
  }
  if (!skipAuth && authToken) {
    requestHeaders.set('Authorization', `Bearer ${authToken}`);
  }

  let response: Response;
  try {
    response = await fetch(buildApiUrl(path), {
      ...rest,
      headers: requestHeaders,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch (err) {
    throw new ApiError(
      err instanceof Error
        ? `Network error reaching backend API: ${err.message}`
        : 'Network error reaching backend API',
      0,
      'NETWORK_ERROR',
    );
  }

  if (response.status === 204) {
    return undefined as T;
  }

  let parsed: unknown = null;
  const contentType = response.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    try {
      parsed = await response.json();
    } catch {
      parsed = null;
    }
  } else {
    const text = await response.text();
    parsed = text ? { detail: text } : null;
  }

  if (!response.ok) {
    const { detail, errorCode, timestamp } = extractErrorMessage(parsed, response.status);
    if (response.status === 401 && !skipAuth && !suppressUnauthorizedCallback && unauthorizedHandler) {
      unauthorizedHandler();
    }
    throw new ApiError(detail, response.status, errorCode, timestamp);
  }

  return parsed as T;
}
