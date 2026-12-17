import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  forgotPasswordRequest,
  resetPasswordRequest,
  validateResetTokenRequest,
} from '../api/auth';
import {
  apiClient,
  clearStoredToken,
  extractApiError,
  getStoredToken,
  setStoredToken,
  setUnauthorizedHandler,
} from '../api/client';

describe('API client interceptors and error extraction', () => {
  beforeEach(() => {
    clearStoredToken();
    setUnauthorizedHandler(null);
  });

  it('attaches Bearer Authorization header when a token is stored', async () => {
    setStoredToken('jwt-token-123');
    const requestInterceptor = apiClient.interceptors.request.handlers[0].fulfilled;
    const config = await requestInterceptor({ headers: {} });
    expect(config.headers.Authorization).toBe('Bearer jwt-token-123');
  });

  it('normalizes backend FastAPI error envelopes and validation errors', () => {
    const valErr = extractApiError({
      response: {
        status: 422,
        data: {
          error: {
            code: 'VALIDATION_ERROR',
            message: 'Request validation failed.',
            details: [{ loc: ['body', 'password'], msg: 'String should have at least 8 characters' }],
          },
        },
      },
    });
    expect(valErr.status).toBe(422);
    expect(valErr.code).toBe('VALIDATION_ERROR');
    expect(valErr.message).toBe('String should have at least 8 characters');

    const netErr = extractApiError(new Error('Network down'));
    expect(netErr.status).toBe(0);
    expect(netErr.code).toBe('NETWORK_ERROR');
  });

  it('triggers unauthorized session handler on protected 401 but not on /auth/login', async () => {
    const onUnauthorized = vi.fn();
    setUnauthorizedHandler(onUnauthorized);
    const responseRejected = apiClient.interceptors.response.handlers[0].rejected;

    // 401 on /auth/login should preserve token state and NOT trigger session expiry handler
    setStoredToken('existing-token');
    await expect(
      responseRejected({
        config: { url: '/auth/login' },
        response: {
          status: 401,
          data: { error: { code: 'INVALID_CREDENTIALS', message: 'Invalid email or password.' } },
        },
      }),
    ).rejects.toBeDefined();
    expect(onUnauthorized).not.toHaveBeenCalled();
    expect(getStoredToken()).toBe('existing-token');

    // 401 on protected endpoint clears token and triggers unauthorized handler
    await expect(
      responseRejected({
        config: { url: '/auth/me' },
        response: {
          status: 401,
          data: { error: { code: 'TOKEN_EXPIRED', message: 'Token has expired.' } },
        },
      }),
    ).rejects.toBeDefined();
    expect(getStoredToken()).toBeNull();
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
    expect(onUnauthorized.mock.calls[0][0].hadToken).toBe(true);
  });

  it('calls exact backend endpoints for forgot-password, validate, and reset-password', async () => {
    const postSpy = vi.spyOn(apiClient, 'post').mockResolvedValue({
      data: { message: 'ok', valid: true, expires_at: '2026-12-16T12:00:00Z' },
    });

    await forgotPasswordRequest({ email: 'user@example.com' });
    expect(postSpy).toHaveBeenNthCalledWith(1, '/auth/forgot-password', {
      email: 'user@example.com',
    });

    await validateResetTokenRequest({ token: 'sample-reset-token-123456' });
    expect(postSpy).toHaveBeenNthCalledWith(2, '/auth/reset-password/validate', {
      token: 'sample-reset-token-123456',
    });

    await resetPasswordRequest({
      token: 'sample-reset-token-123456',
      new_password: 'NewPassword!123',
      confirm_password: 'NewPassword!123',
    });
    expect(postSpy).toHaveBeenNthCalledWith(3, '/auth/reset-password', {
      token: 'sample-reset-token-123456',
      new_password: 'NewPassword!123',
      confirm_password: 'NewPassword!123',
    });

    postSpy.mockRestore();
  });
});
