import axios from 'axios';

export const TOKEN_STORAGE_KEY = 'nectardesk_access_token';

const PUBLIC_AUTH_PATHS = new Set(['/auth/login', '/auth/register']);

let unauthorizedHandler = null;

export function getStoredToken() {
  try {
    return window.localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token) {
  try {
    window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
  } catch {
    // Ignore storage unavailability in restricted browser contexts.
  }
}

export function clearStoredToken() {
  try {
    window.localStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    // Ignore storage unavailability.
  }
}

export function setUnauthorizedHandler(handler) {
  unauthorizedHandler = handler;
}

/**
 * Normalize backend FastAPI error envelopes (`{ error: { code, message, details } }`)
 * or network errors into a consistent UI object.
 */
export function extractApiError(error, fallbackMessage = 'Request failed. Please try again.') {
  if (!error?.response) {
    return {
      status: 0,
      code: 'NETWORK_ERROR',
      message: error?.message || 'Unable to reach the NectarDesk server.',
      details: null,
    };
  }

  const { status, data } = error.response;
  const envelope = data?.error;

  if (envelope && typeof envelope === 'object') {
    let message = envelope.message || fallbackMessage;
    if (
      envelope.code === 'VALIDATION_ERROR' &&
      Array.isArray(envelope.details) &&
      envelope.details.length > 0
    ) {
      const firstIssue = envelope.details[0];
      if (firstIssue?.msg) {
        message = firstIssue.msg;
      }
    }
    return {
      status,
      code: envelope.code || 'API_ERROR',
      message,
      details: envelope.details ?? null,
    };
  }

  return {
    status,
    code: 'API_ERROR',
    message: typeof data?.detail === 'string' ? data.detail : fallbackMessage,
    details: data ?? null,
  };
}

export const apiClient = axios.create({
  baseURL: '/api/v1',
  timeout: 15000,
  headers: {
    'Content-Type': 'application/json',
  },
});

apiClient.interceptors.request.use((config) => {
  const token = getStoredToken();
  if (token) {
    config.headers = config.headers || {};
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

apiClient.interceptors.response.use(
  (response) => response,
  (error) => {
    const status = error?.response?.status;
    const requestUrl = String(error?.config?.url || '');
    const isPublicAuthRequest = Array.from(PUBLIC_AUTH_PATHS).some((path) =>
      requestUrl.endsWith(path),
    );

    if (status === 401 && !isPublicAuthRequest) {
      const hadToken = Boolean(getStoredToken());
      clearStoredToken();
      if (typeof unauthorizedHandler === 'function') {
        unauthorizedHandler({
          hadToken,
          apiError: extractApiError(error, 'Your session has expired. Please sign in again.'),
        });
      }
    }

    return Promise.reject(error);
  },
);
