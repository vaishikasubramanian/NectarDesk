import { useState } from 'react';
import { extractApiError } from '../../api/client';
import { addTicketComment } from '../../api/tickets';
import { ErrorBanner } from '../common/ErrorBanner';
import { RoleBadge } from '../common/RoleBadge';

function formatTimestamp(isoString) {
  if (!isoString) return '';
  const date = new Date(isoString);
  return Number.isNaN(date.getTime()) ? isoString : date.toLocaleString();
}

export function CommentThread({
  ticketId,
  ticketStatus,
  userRole,
  isCustomer,
  comments,
  total,
  loading,
  onCommentCreated,
  draftBody,
  onDraftBodyChange,
  draftIsInternal,
  onDraftIsInternalChange,
  textareaRef = null,
}) {
  const [internalBody, setInternalBody] = useState('');
  const [internalNoteFlag, setInternalNoteFlag] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorState, setErrorState] = useState(null);

  const isControlledBody = typeof draftBody === 'string';
  const body = isControlledBody ? draftBody : internalBody;
  const isControlledInternal = typeof draftIsInternal === 'boolean';
  const isInternal = isControlledInternal ? draftIsInternal : internalNoteFlag;

  function updateBody(nextBody) {
    if (!isControlledBody) {
      setInternalBody(nextBody);
    }
    if (typeof onDraftBodyChange === 'function') {
      onDraftBodyChange(nextBody);
    }
  }

  function updateIsInternal(nextFlag) {
    const normalized = Boolean(nextFlag);
    if (!isControlledInternal) {
      setInternalNoteFlag(normalized);
    }
    if (typeof onDraftIsInternalChange === 'function') {
      onDraftIsInternalChange(normalized);
    }
  }

  const isClosed = ticketStatus === 'Closed';
  const customerBlockedResolved = isCustomer && ticketStatus === 'Resolved';
  const replyDisabled = isClosed || customerBlockedResolved;

  async function handleSubmit(event) {
    event.preventDefault();
    setErrorState(null);

    const trimmed = body.trim();
    if (!trimmed) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Comment body cannot be empty.',
      });
      return;
    }

    setSubmitting(true);
    try {
      await addTicketComment(
        ticketId,
        {
          body: trimmed,
          is_internal: isCustomer ? false : isInternal,
        },
        userRole,
      );
      updateBody('');
      updateIsInternal(false);
      if (onCommentCreated) {
        await onCommentCreated();
      }
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to post comment.'));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <div className="flex items-center justify-between border-b border-slate-100 pb-3">
        <h2 className="text-base font-semibold text-slate-900">
          Comments ({typeof total === 'number' ? total : comments.length})
        </h2>
      </div>

      {loading ? (
        <p className="py-6 text-sm text-slate-500">Loading conversation...</p>
      ) : comments.length === 0 ? (
        <p className="py-6 text-sm text-slate-500">No replies yet.</p>
      ) : (
        <ul className="mt-4 space-y-3">
          {comments.map((comment) => {
            const showInternal = !isCustomer && Boolean(comment.is_internal);
            return (
              <li
                key={comment.id}
                className={`rounded-lg border p-3.5 text-sm ${
                  showInternal
                    ? 'border-amber-200 bg-amber-50/70'
                    : 'border-slate-200 bg-slate-50/60'
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium text-slate-900">
                      {comment.author?.full_name || `User #${comment.author_id}`}
                    </span>
                    {comment.author?.role && <RoleBadge role={comment.author.role} />}
                    {showInternal && (
                      <span className="inline-flex items-center rounded-md bg-amber-100 px-2 py-0.5 text-xs font-semibold text-amber-900 ring-1 ring-inset ring-amber-300">
                        Internal Note
                      </span>
                    )}
                  </div>
                  <time className="text-xs text-slate-500">
                    {formatTimestamp(comment.created_at)}
                  </time>
                </div>
                <p className="mt-2 whitespace-pre-wrap text-slate-800">{comment.body}</p>
              </li>
            );
          })}
        </ul>
      )}

      <div className="mt-5 border-t border-slate-100 pt-4">
        {isClosed && (
          <p className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-600">
            This ticket is Closed and no longer accepts new replies.
          </p>
        )}
        {customerBlockedResolved && (
          <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
            This ticket is Resolved. Reopen it above within 7 days to add a reply.
          </p>
        )}

        {!replyDisabled && (
          <form onSubmit={handleSubmit} className="space-y-3" noValidate>
            {errorState && (
              <ErrorBanner
                code={errorState.code}
                message={errorState.message}
                onDismiss={() => setErrorState(null)}
              />
            )}
            <div>
              <label
                htmlFor="comment-body"
                className="block text-sm font-medium text-slate-700"
              >
                {!isCustomer && isInternal ? 'Private Internal Note' : 'Public Reply'}
              </label>
              <textarea
                ref={textareaRef}
                id="comment-body"
                rows={3}
                value={body}
                onChange={(e) => updateBody(e.target.value)}
                placeholder={
                  !isCustomer && isInternal
                    ? 'Add a staff-only internal note...'
                    : 'Write a reply...'
                }
                className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600"
              />
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3">
              {!isCustomer ? (
                <label className="inline-flex items-center gap-2 text-sm text-slate-700">
                  <input
                    type="checkbox"
                    checked={isInternal}
                    onChange={(e) => updateIsInternal(e.target.checked)}
                    className="h-4 w-4 rounded border-slate-300 text-amber-600 focus:ring-amber-500"
                  />
                  <span>Internal note (visible to staff only)</span>
                </label>
              ) : (
                <span className="text-xs text-slate-500">
                  Your reply will be visible to the support team.
                </span>
              )}

              <button
                type="submit"
                disabled={submitting}
                className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
              >
                {submitting
                  ? 'Posting...'
                  : !isCustomer && isInternal
                    ? 'Add Internal Note'
                    : 'Send Reply'}
              </button>
            </div>
          </form>
        )}
      </div>
    </section>
  );
}
