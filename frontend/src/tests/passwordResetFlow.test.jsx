import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as authApi from '../api/auth';
import { clearStoredToken, setStoredToken } from '../api/client';
import { USER_ROLES } from '../constants/roles';
import { AuthProvider } from '../context/AuthContext';
import { AppRouter } from '../routes/AppRouter';

vi.mock('../api/auth', () => ({
  loginRequest: vi.fn(),
  registerCustomerRequest: vi.fn(),
  fetchCurrentUser: vi.fn(),
  forgotPasswordRequest: vi.fn(),
  validateResetTokenRequest: vi.fn(),
  resetPasswordRequest: vi.fn(),
}));

function renderAppAt(initialEntries = ['/login']) {
  return render(
    <MemoryRouter initialEntries={initialEntries}>
      <AuthProvider>
        <AppRouter />
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe('Forgot Password & Reset Password UI flows (Stage 4)', () => {
  beforeEach(() => {
    clearStoredToken();
    vi.clearAllMocks();
    window.history.replaceState({}, '', '/');
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.history.replaceState({}, '', '/');
  });

  it('navigates from LoginPage "Forgot password?" link to ForgotPasswordPage', async () => {
    const user = userEvent.setup();
    renderAppAt(['/login']);

    const forgotLink = screen.getByRole('link', { name: /Forgot password\?/i });
    expect(forgotLink).toHaveAttribute('href', '/forgot-password');

    await user.click(forgotLink);
    expect(await screen.findByRole('heading', { name: /Forgot your password\?/i })).toBeInTheDocument();
  });

  it('validates email client-side and handles success and rate-limit errors on ForgotPasswordPage', async () => {
    const user = userEvent.setup();
    renderAppAt(['/forgot-password']);

    // Invalid email blocked client-side
    await user.type(screen.getByLabelText(/Email address/i), 'invalid-email');
    await user.click(screen.getByRole('button', { name: /Send reset link/i }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Please enter a valid email address.');
    expect(authApi.forgotPasswordRequest).not.toHaveBeenCalled();

    // Deferred success to verify loading state and generic confirmation message
    let resolveRequest;
    authApi.forgotPasswordRequest.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveRequest = resolve;
        }),
    );

    const emailInput = screen.getByLabelText(/Email address/i);
    await user.clear(emailInput);
    await user.type(emailInput, '  customer@example.com  ');
    await user.click(screen.getByRole('button', { name: /Send reset link/i }));

    expect(screen.getByRole('button', { name: /Sending reset link\.\.\./i })).toBeDisabled();
    expect(authApi.forgotPasswordRequest).toHaveBeenCalledWith({
      email: 'customer@example.com',
    });

    resolveRequest({
      message: 'If an active account exists for that email, a password reset link has been sent.',
    });

    expect(await screen.findByRole('status')).toHaveTextContent(
      'If an active account exists for that email, a password reset link has been sent.',
    );

    // Rate-limit 429 error replaces success message with an alert banner
    authApi.forgotPasswordRequest.mockRejectedValueOnce({
      response: {
        status: 429,
        data: {
          error: {
            code: 'RATE_LIMIT_EXCEEDED',
            message: 'Too many password reset requests. Please try again later.',
          },
        },
      },
    });
    await user.click(screen.getByRole('button', { name: /Send reset link/i }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('RATE_LIMIT_EXCEEDED');
    expect(alert).toHaveTextContent('Too many password reset requests');
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('rejects missing reset token on ResetPasswordPage without calling validate endpoint', async () => {
    renderAppAt(['/reset-password']);

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('INVALID_OR_EXPIRED_RESET_TOKEN');
    expect(authApi.validateResetTokenRequest).not.toHaveBeenCalled();
    expect(screen.getByRole('link', { name: /Request a new reset link/i })).toHaveAttribute(
      'href',
      '/forgot-password',
    );
    expect(screen.getByRole('link', { name: /Back to sign in/i })).toHaveAttribute('href', '/login');
  });

  it('strips token via history.replaceState and handles invalid/expired validation response', async () => {
    window.history.replaceState({}, '', '/reset-password?token=expired-secret-token-12345');
    const replaceSpy = vi.spyOn(window.history, 'replaceState');

    authApi.validateResetTokenRequest.mockRejectedValueOnce({
      response: {
        status: 400,
        data: {
          error: {
            code: 'INVALID_OR_EXPIRED_RESET_TOKEN',
            message: 'This password reset link is invalid or has expired.',
          },
        },
      },
    });

    renderAppAt(['/reset-password?token=expired-secret-token-12345']);

    await waitFor(() => {
      expect(replaceSpy).toHaveBeenCalled();
    });
    expect(window.location.search).toBe('');
    expect(authApi.validateResetTokenRequest).toHaveBeenCalledWith({
      token: 'expired-secret-token-12345',
    });

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('INVALID_OR_EXPIRED_RESET_TOKEN');
    expect(alert).toHaveTextContent('This password reset link is invalid or has expired.');
    expect(screen.queryByLabelText(/^New password$/i)).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Request a new reset link/i })).toBeInTheDocument();
  });

  it('validates token, enforces password rules, submits reset, and links back to login', async () => {
    const user = userEvent.setup();
    window.history.replaceState({}, '', '/reset-password?token=valid-reset-token-123456');

    authApi.validateResetTokenRequest.mockResolvedValueOnce({
      valid: true,
      expires_at: '2026-12-16T12:30:00Z',
    });

    renderAppAt(['/reset-password?token=valid-reset-token-123456']);

    expect(window.location.search).toBe('');
    const newPwInput = await screen.findByLabelText(/^New password$/i);
    const confirmPwInput = screen.getByLabelText(/Confirm new password/i);

    // Client-side length/whitespace check
    await user.type(newPwInput, 'short');
    await user.type(confirmPwInput, 'short');
    await user.click(screen.getByRole('button', { name: /Reset password/i }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Password must be between 8 and 128 characters',
    );
    expect(authApi.resetPasswordRequest).not.toHaveBeenCalled();

    // Client-side password mismatch check
    await user.clear(newPwInput);
    await user.clear(confirmPwInput);
    await user.type(newPwInput, 'StrongPass!123');
    await user.type(confirmPwInput, 'MismatchPass!123');
    await user.click(screen.getByRole('button', { name: /Reset password/i }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Passwords do not match.');
    expect(authApi.resetPasswordRequest).not.toHaveBeenCalled();

    // Backend validation error (keeps form open)
    authApi.resetPasswordRequest.mockRejectedValueOnce({
      response: {
        status: 422,
        data: {
          error: {
            code: 'VALIDATION_ERROR',
            message: 'Request validation failed.',
            details: [{ msg: 'Password must not consist solely of whitespace.' }],
          },
        },
      },
    });
    await user.clear(confirmPwInput);
    await user.type(confirmPwInput, 'StrongPass!123');
    await user.click(screen.getByRole('button', { name: /Reset password/i }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Password must not consist solely of whitespace.',
    );

    // Successful reset
    authApi.resetPasswordRequest.mockResolvedValueOnce({
      message: 'Your password has been reset. You may now sign in with your new password.',
    });
    await user.click(screen.getByRole('button', { name: /Reset password/i }));

    expect(authApi.resetPasswordRequest).toHaveBeenLastCalledWith({
      token: 'valid-reset-token-123456',
      new_password: 'StrongPass!123',
      confirm_password: 'StrongPass!123',
    });

    const statusBox = await screen.findByRole('status');
    expect(statusBox).toHaveTextContent('Your password has been reset.');

    const loginLink = screen.getByRole('link', { name: /Sign in to NectarDesk/i });
    expect(loginLink).toHaveAttribute('href', '/login');
    await user.click(loginLink);
    expect(await screen.findByRole('heading', { name: /Sign in to NectarDesk/i })).toBeInTheDocument();
  });

  it('switches to invalid-token state if reset fails with reused/expired token on submit', async () => {
    const user = userEvent.setup();
    authApi.validateResetTokenRequest.mockResolvedValueOnce({
      valid: true,
      expires_at: '2026-12-16T12:30:00Z',
    });
    authApi.resetPasswordRequest.mockRejectedValueOnce({
      response: {
        status: 400,
        data: {
          error: {
            code: 'INVALID_OR_EXPIRED_RESET_TOKEN',
            message: 'This password reset link has already been used or expired.',
          },
        },
      },
    });

    renderAppAt(['/reset-password?token=race-consumed-token-1234']);

    await user.type(await screen.findByLabelText(/^New password$/i), 'NewStrong!123');
    await user.type(screen.getByLabelText(/Confirm new password/i), 'NewStrong!123');
    await user.click(screen.getByRole('button', { name: /Reset password/i }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('INVALID_OR_EXPIRED_RESET_TOKEN');
    expect(screen.queryByLabelText(/^New password$/i)).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Request a new reset link/i })).toBeInTheDocument();
  });

  it('redirects already-authenticated users away from /forgot-password and /reset-password', async () => {
    setStoredToken('active-jwt-token');
    authApi.fetchCurrentUser.mockResolvedValue({
      id: 7,
      full_name: 'Signed In Agent',
      email: 'agent@nectardesk.test',
      role: USER_ROLES.SUPPORT_AGENT,
      company_id: null,
      is_active: true,
      is_available_for_assignment: true,
      created_at: '2026-12-16T00:00:00Z',
    });

    const firstRender = renderAppAt(['/forgot-password']);
    expect(await screen.findByText(/Welcome, Signed In Agent/i)).toBeInTheDocument();
    firstRender.unmount();

    renderAppAt(['/reset-password?token=valid-reset-token-123456']);
    expect(await screen.findByText(/Welcome, Signed In Agent/i)).toBeInTheDocument();
    expect(authApi.validateResetTokenRequest).not.toHaveBeenCalled();
  });
});
