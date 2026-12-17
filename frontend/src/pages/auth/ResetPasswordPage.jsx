import { useEffect, useState } from 'react';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import { resetPasswordRequest, validateResetTokenRequest } from '../../api/auth';
import { extractApiError } from '../../api/client';
import { ErrorBanner } from '../../components/common/ErrorBanner';
import { LoadingSpinner } from '../../components/common/LoadingSpinner';

export function ResetPasswordPage() {
  const [searchParams] = useSearchParams();
  const location = useLocation();

  const [resetToken] = useState(
    () =>
      searchParams.get('token')?.trim() ||
      new URLSearchParams(window.location.search).get('token')?.trim() ||
      '',
  );

  const [validating, setValidating] = useState(Boolean(resetToken));
  const [tokenInvalidError, setTokenInvalidError] = useState(() =>
    resetToken
      ? null
      : {
          code: 'INVALID_OR_EXPIRED_RESET_TOKEN',
          message:
            'This password reset link is missing or invalid. Please request a new reset link.',
        },
  );
  const [expiresAt, setExpiresAt] = useState(null);

  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState(null);
  const [successMessage, setSuccessMessage] = useState('');

  useEffect(() => {
    const windowParams = new URLSearchParams(window.location.search);
    if (windowParams.has('token') || searchParams.has('token')) {
      windowParams.delete('token');
      const remainingSearch = windowParams.toString();
      const cleanUrl = `${location.pathname}${remainingSearch ? `?${remainingSearch}` : ''}${window.location.hash || ''}`;
      window.history.replaceState(window.history.state, '', cleanUrl);
    }
  }, [location.pathname, searchParams]);

  useEffect(() => {
    if (!resetToken) {
      return undefined;
    }

    let cancelled = false;
    setValidating(true);
    setTokenInvalidError(null);

    validateResetTokenRequest({ token: resetToken })
      .then((result) => {
        if (cancelled) return;
        setExpiresAt(result?.expires_at || null);
      })
      .catch((error) => {
        if (cancelled) return;
        setTokenInvalidError(
          extractApiError(
            error,
            'This password reset link is invalid or has expired. Please request a new one.',
          ),
        );
      })
      .finally(() => {
        if (!cancelled) {
          setValidating(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [resetToken]);

  async function handleSubmit(event) {
    event.preventDefault();
    setFormError(null);

    if (newPassword.length < 8 || newPassword.length > 128 || !newPassword.trim()) {
      setFormError({
        code: 'VALIDATION_ERROR',
        message: 'Password must be between 8 and 128 characters and cannot be only spaces.',
      });
      return;
    }

    if (newPassword !== confirmPassword) {
      setFormError({
        code: 'VALIDATION_ERROR',
        message: 'Passwords do not match.',
      });
      return;
    }

    setSubmitting(true);
    try {
      const result = await resetPasswordRequest({
        token: resetToken,
        new_password: newPassword,
        confirm_password: confirmPassword,
      });
      setNewPassword('');
      setConfirmPassword('');
      setSuccessMessage(
        result?.message ||
          'Your password has been reset. You may now sign in with your new password.',
      );
    } catch (error) {
      const apiError = extractApiError(
        error,
        'Unable to reset your password. Please verify your link and try again.',
      );
      if (apiError.code === 'INVALID_OR_EXPIRED_RESET_TOKEN') {
        setTokenInvalidError(apiError);
      } else {
        setFormError(apiError);
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-100 px-4 py-10">
      <div className="w-full max-w-md rounded-xl border border-slate-200 bg-white p-6 shadow-sm sm:p-8">
        <div className="mb-6 flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-brand-600 text-sm font-bold text-white">
            ND
          </div>
          <div>
            <h1 className="text-xl font-semibold text-slate-900">Set a new password</h1>
            <p className="text-xs text-slate-500">Choose a strong password for your account</p>
          </div>
        </div>

        {validating && (
          <div className="py-6">
            <LoadingSpinner label="Verifying password reset link..." />
          </div>
        )}

        {!validating && tokenInvalidError && (
          <div className="space-y-4">
            <ErrorBanner code={tokenInvalidError.code} message={tokenInvalidError.message} />
            <div className="flex flex-col gap-2 pt-2">
              <Link
                to="/forgot-password"
                className="w-full rounded-lg bg-brand-600 px-4 py-2.5 text-center text-sm font-semibold text-white hover:bg-brand-700"
              >
                Request a new reset link
              </Link>
              <Link
                to="/login"
                className="w-full rounded-lg border border-slate-300 px-4 py-2.5 text-center text-sm font-medium text-slate-700 hover:bg-slate-50"
              >
                Back to sign in
              </Link>
            </div>
          </div>
        )}

        {!validating && !tokenInvalidError && successMessage && (
          <div className="space-y-4">
            <div
              role="status"
              className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800"
            >
              <p className="font-medium text-emerald-900">Password updated</p>
              <p className="mt-1">{successMessage}</p>
            </div>
            <Link
              to="/login"
              className="block w-full rounded-lg bg-brand-600 px-4 py-2.5 text-center text-sm font-semibold text-white hover:bg-brand-700"
            >
              Sign in to NectarDesk
            </Link>
          </div>
        )}

        {!validating && !tokenInvalidError && !successMessage && (
          <>
            {formError && (
              <div className="mb-4">
                <ErrorBanner
                  code={formError.code}
                  message={formError.message}
                  onDismiss={() => setFormError(null)}
                />
              </div>
            )}

            {expiresAt && (
              <p className="mb-4 text-xs text-slate-500">
                Reset link verified. Complete your password update before the link expires.
              </p>
            )}

            <form onSubmit={handleSubmit} className="space-y-4" noValidate>
              <div>
                <label
                  htmlFor="reset-new-password"
                  className="block text-sm font-medium text-slate-700"
                >
                  New password
                </label>
                <input
                  id="reset-new-password"
                  name="new_password"
                  type="password"
                  autoComplete="new-password"
                  required
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  placeholder="At least 8 characters"
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600"
                />
              </div>

              <div>
                <label
                  htmlFor="reset-confirm-password"
                  className="block text-sm font-medium text-slate-700"
                >
                  Confirm new password
                </label>
                <input
                  id="reset-confirm-password"
                  name="confirm_password"
                  type="password"
                  autoComplete="new-password"
                  required
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  placeholder="Re-enter your new password"
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600"
                />
              </div>

              <button
                type="submit"
                disabled={submitting}
                className="w-full rounded-lg bg-brand-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-brand-700 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {submitting ? 'Updating password...' : 'Reset password'}
              </button>
            </form>

            <div className="mt-6 border-t border-slate-200 pt-4 text-center text-sm text-slate-600">
              <Link to="/login" className="font-medium text-brand-600 hover:text-brand-700">
                Back to sign in
              </Link>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
