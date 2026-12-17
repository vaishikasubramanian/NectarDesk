import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { extractApiError } from '../../api/client';
import { ErrorBanner } from '../../components/common/ErrorBanner';
import { getDefaultRouteForRole } from '../../constants/roles';
import { useAuth } from '../../context/AuthContext';

export function RegisterPage() {
  const { registerCustomer, clearSessionNotice } = useAuth();
  const navigate = useNavigate();

  const [fullName, setFullName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [invitationCode, setInvitationCode] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [errorState, setErrorState] = useState(null);

  async function handleSubmit(event) {
    event.preventDefault();
    setErrorState(null);
    clearSessionNotice();

    const trimmedName = fullName.trim();
    const trimmedEmail = email.trim();
    const trimmedCode = invitationCode.trim();

    if (trimmedName.length < 2 || trimmedName.length > 150) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Full name must be between 2 and 150 characters.',
      });
      return;
    }

    if (!trimmedEmail || !trimmedEmail.includes('@')) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Please enter a valid email address.',
      });
      return;
    }

    if (password.length < 8 || password.length > 128 || !password.trim()) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Password must be 8-128 characters and cannot be only spaces.',
      });
      return;
    }

    if (!trimmedCode || trimmedCode.length > 128) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'A valid company invitation code is required.',
      });
      return;
    }

    setSubmitting(true);
    try {
      const user = await registerCustomer({
        full_name: trimmedName,
        email: trimmedEmail,
        password,
        invitation_code: trimmedCode,
      });
      navigate(getDefaultRouteForRole(user.role), { replace: true });
    } catch (error) {
      setErrorState(extractApiError(error, 'Registration failed. Verify your invitation code.'));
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
            <h1 className="text-xl font-semibold text-slate-900">Customer Portal Sign-Up</h1>
            <p className="text-xs text-slate-500">Requires a valid company invitation code</p>
          </div>
        </div>

        {errorState && (
          <div className="mb-4">
            <ErrorBanner
              code={errorState.code}
              message={errorState.message}
              onDismiss={() => setErrorState(null)}
            />
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4" noValidate>
          <div>
            <label htmlFor="reg-full-name" className="block text-sm font-medium text-slate-700">
              Full name
            </label>
            <input
              id="reg-full-name"
              name="full_name"
              type="text"
              autoComplete="name"
              required
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              placeholder="Jane Doe"
              className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600"
            />
          </div>

          <div>
            <label htmlFor="reg-email" className="block text-sm font-medium text-slate-700">
              Work email
            </label>
            <input
              id="reg-email"
              name="email"
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="jane@acme.com"
              className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600"
            />
          </div>

          <div>
            <label htmlFor="reg-password" className="block text-sm font-medium text-slate-700">
              Password
            </label>
            <input
              id="reg-password"
              name="password"
              type="password"
              autoComplete="new-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="At least 8 characters"
              className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600"
            />
          </div>

          <div>
            <label
              htmlFor="reg-invitation-code"
              className="block text-sm font-medium text-slate-700"
            >
              Company invitation code
            </label>
            <input
              id="reg-invitation-code"
              name="invitation_code"
              type="text"
              required
              value={invitationCode}
              onChange={(e) => setInvitationCode(e.target.value)}
              placeholder="Paste your invitation code"
              className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm text-slate-900 placeholder:font-sans placeholder:text-slate-400 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600"
            />
          </div>

          <button
            type="submit"
            disabled={submitting}
            className="w-full rounded-lg bg-brand-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-brand-700 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {submitting ? 'Creating account...' : 'Create Customer account'}
          </button>
        </form>

        <div className="mt-6 border-t border-slate-200 pt-4 text-center text-sm text-slate-600">
          Already registered?{' '}
          <Link to="/login" className="font-medium text-brand-600 hover:text-brand-700">
            Sign in
          </Link>
        </div>
      </div>
    </div>
  );
}
