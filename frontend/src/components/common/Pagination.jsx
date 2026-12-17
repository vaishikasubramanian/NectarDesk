export function Pagination({ total, limit, offset, onPageChange }) {
  if (total <= 0) return null;

  const currentPage = Math.floor(offset / limit) + 1;
  const totalPages = Math.max(1, Math.ceil(total / limit));
  const startItem = offset + 1;
  const endItem = Math.min(total, offset + limit);

  const canPrev = offset > 0;
  const canNext = offset + limit < total;

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 bg-slate-50/50 px-4 py-3 text-sm text-slate-600">
      <p className="text-xs sm:text-sm">
        Showing <span className="font-semibold text-slate-900">{startItem}</span>–
        <span className="font-semibold text-slate-900">{endItem}</span> of{' '}
        <span className="font-semibold text-slate-900">{total}</span>
      </p>

      <div className="flex items-center gap-2">
        <span className="mr-1 text-xs text-slate-500">
          Page {currentPage} of {totalPages}
        </span>
        <button
          type="button"
          disabled={!canPrev}
          onClick={() => onPageChange(Math.max(0, offset - limit))}
          className="nd-btn-compact"
        >
          Previous
        </button>
        <button
          type="button"
          disabled={!canNext}
          onClick={() => onPageChange(offset + limit)}
          className="nd-btn-compact"
        >
          Next
        </button>
      </div>
    </div>
  );
}
