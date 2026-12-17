export function LoadingSpinner({ label = 'Loading...', fullScreen = false }) {
  const wrapperClass = fullScreen
    ? 'flex min-h-screen items-center justify-center bg-slate-50 px-4'
    : 'flex items-center justify-center py-8';

  return (
    <div className={wrapperClass} role="status" aria-live="polite">
      <div className="flex items-center gap-3 text-sm font-medium text-slate-600">
        <span className="h-5 w-5 animate-spin rounded-full border-2 border-slate-300 border-t-brand-600" />
        <span>{label}</span>
      </div>
    </div>
  );
}
