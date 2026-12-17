export function ConflictBanner({ visible, message, onReload, onDismiss, reloading = false }) {
  if (!visible) return null;

  return (
    <div
      role="alert"
      className="flex flex-col gap-3 rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-950 sm:flex-row sm:items-center sm:justify-between"
    >
      <div className="space-y-0.5">
        <p className="text-xs font-semibold uppercase tracking-wide text-amber-800">
          Concurrent Update Detected (409)
        </p>
        <p>
          {message ||
            'Another user updated this ticket while you were editing. Your unsaved edits remain intact below — reload the latest ticket state before saving again.'}
        </p>
      </div>
      <div className="flex shrink-0 items-center gap-2">
        {onReload && (
          <button
            type="button"
            disabled={reloading}
            onClick={onReload}
            className="rounded-lg bg-amber-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-amber-800 disabled:opacity-60"
          >
            {reloading ? 'Reloading...' : 'Reload latest ticket'}
          </button>
        )}
        {onDismiss && (
          <button
            type="button"
            onClick={onDismiss}
            className="rounded-lg px-2.5 py-1.5 text-xs font-medium text-amber-900 hover:bg-amber-100"
          >
            Dismiss
          </button>
        )}
      </div>
    </div>
  );
}
