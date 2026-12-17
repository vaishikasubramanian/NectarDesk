import { useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { extractApiError } from '../../api/client';
import { ErrorBanner } from '../../components/common/ErrorBanner';
import { getDefaultRouteForRole } from '../../constants/roles';
import { useAuth } from '../../context/AuthContext';

export function LoginPage() {
  const { login, sessionNotice, clearSessionNotice } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [errorState, setErrorState] = useState(null);

  async function handleSubmit(event) {
    event.preventDefault();
    setErrorState(null);
    clearSessionNotice();

    const trimmedEmail = email.trim();
    if (!trimmedEmail || !password) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Email and password are required.',
      });
      return;
    }

    setSubmitting(true);
    try {
      const user = await login({ email: trimmedEmail, password });
      const redirectTo = location.state?.from?.pathname;
      const target =
        redirectTo &&
        redirectTo !== '/login' &&
        redirectTo !== '/register' &&
        redirectTo !== '/forgot-password' &&
        redirectTo !== '/reset-password'
          ? redirectTo
          : getDefaultRouteForRole(user.role);
      navigate(target, { replace: true });
    } catch (error) {
      setErrorState(extractApiError(error, 'Unable to sign in. Check your credentials.'));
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
            <h1 className="text-xl font-semibold text-slate-900">Sign in to NectarDesk</h1>
            <p className="text-xs text-slate-500">Customer Support Ticket CRM</p>
          </div>
        </div>

        <div className="space-y-3">
          {sessionNotice && !errorState && (
            <ErrorBanner
              code="SESSION_NOTICE"
              message={sessionNotice}
              onDismiss={clearSessionNotice}
            />
          )}
          {errorState && (
            <ErrorBanner
              code={errorState.code}
              message={errorState.message}
              onDismiss={() => setErrorState(null)}
            />
          )}
        </div>

        <form onSubmit={handleSubmit} className="mt-5 space-y-4" noValidate>
          <div>
            <label htmlFor="login-email" className="block text-sm font-medium text-slate-700">
              Email address
            </label>
            <input
              id="login-email"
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

          <div>
            <div className="flex items-center justify-between gap-2">
              <label htmlFor="login-password" className="block text-sm font-medium text-slate-700">
                Password
              </label>
              <Link
                to="/forgot-password"
                className="text-xs font-medium text-brand-600 hover:text-brand-700"
              >
                Forgot password?
              </Link>
            </div>
            <input
              id="login-password"
              name="password"
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Enter your password"
              className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600"
            />
          </div>

          <button
            type="submit"
            disabled={submitting}
            className="w-full rounded-lg bg-brand-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-brand-700 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {submitting ? 'Signing in...' : 'Sign in'}
          </button>
        </form>

        <div className="mt-6 border-t border-slate-200 pt-4 text-center text-sm text-slate-600">
          Have a company invitation code?{' '}
          <Link to="/register" className="font-medium text-brand-600 hover:text-brand-700">
            Create Customer account
          </Link>
        </div>
      </div>
    </div>
  );
}
