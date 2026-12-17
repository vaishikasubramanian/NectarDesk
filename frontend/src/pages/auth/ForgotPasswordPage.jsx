import { useState } from 'react';
import { Link } from 'react-router-dom';
import { forgotPasswordRequest } from '../../api/auth';
import { extractApiError } from '../../api/client';
import { ErrorBanner } from '../../components/common/ErrorBanner';

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function ForgotPasswordPage() {
  const [email, setEmail] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [errorState, setErrorState] = useState(null);
  const [successMessage, setSuccessMessage] = useState('');

  async function handleSubmit(event) {
    event.preventDefault();
    setErrorState(null);

    const trimmedEmail = email.trim();
    if (!EMAIL_PATTERN.test(trimmedEmail)) {
      setSuccessMessage('');
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Please enter a valid email address.',
      });
      return;
    }

    setSubmitting(true);
    try {
      const result = await forgotPasswordRequest({ email: trimmedEmail });
      setSuccessMessage(
        result?.message ||
          'If an active account exists for that email, a password reset link has been sent.',
      );
    } catch (error) {
      setSuccessMessage('');
      setErrorState(
        extractApiError(error, 'Unable to process password reset request. Please try again.'),
      );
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
            <h1 className="text-xl font-semibold text-slate-900">Forgot your password?</h1>
            <p className="text-xs text-slate-500">
              Enter your account email to receive a reset link
            </p>
          </div>
        </div>

        <div className="space-y-3">
          {errorState && (
            <ErrorBanner
              code={errorState.code}
              message={errorState.message}
              onDismiss={() => setErrorState(null)}
            />
          )}

          {successMessage && (
            <div
              role="status"
              className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800"
            >
              <p className="font-medium text-emerald-900">Check your email</p>
              <p className="mt-1">{successMessage}</p>
            </div>
          )}
        </div>

        <form onSubmit={handleSubmit} className="mt-5 space-y-4" noValidate>
          <div>
            <label htmlFor="forgot-email" className="block text-sm font-medium text-slate-700">
              Email address
            </label>
            <input
              id="forgot-email"
              name="email"
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@company.com"
              className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600"
            />
          </div>

          <button
            type="submit"
            disabled={submitting}
            className="w-full rounded-lg bg-brand-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-brand-700 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {submitting ? 'Sending reset link...' : 'Send reset link'}
          </button>
        </form>

        <div className="mt-6 border-t border-slate-200 pt-4 text-center text-sm text-slate-600">
          Remembered your password?{' '}
          <Link to="/login" className="font-medium text-brand-600 hover:text-brand-700">
            Back to sign in
          </Link>
        </div>
      </div>
    </div>
  );
}
