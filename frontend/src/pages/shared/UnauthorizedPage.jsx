import { Link } from 'react-router-dom';

export function UnauthorizedPage() {
  return (
    <div className="rounded-xl border border-amber-200 bg-white p-8 text-center shadow-sm">
      <p className="text-xs font-semibold uppercase tracking-wide text-amber-700">
        403 — Access Restricted
      </p>
      <h1 className="mt-2 text-xl font-semibold text-slate-900">
        You do not have permission to view this page
      </h1>
      <p className="mx-auto mt-2 max-w-md text-sm text-slate-600">
        Your current account role cannot access this section. Return to your workspace to
        continue.
      </p>
      <div className="mt-6">
        <Link
          to="/workspace"
          className="inline-flex rounded-lg bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700"
        >
          Back to workspace
        </Link>
      </div>
    </div>
  );
}
