import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { extractApiError } from '../../api/client';
import {
  getUnreadNotificationCount,
  listNotifications,
  markAllNotificationsRead,
  markNotificationRead,
} from '../../api/notifications';
import { EmptyState } from '../../components/common/EmptyState';
import { ErrorBanner } from '../../components/common/ErrorBanner';
import { LoadingSpinner } from '../../components/common/LoadingSpinner';
import { Pagination } from '../../components/common/Pagination';

const PAGE_LIMIT = 20;

const EVENT_LABELS = {
  new_ticket: 'New Ticket',
  ticket_assigned: 'Ticket Assigned',
  ticket_reply: 'Ticket Reply',
  sla_first_response_breach: 'SLA First Response Breach',
  sla_resolution_breach: 'SLA Resolution Breach',
};

const EVENT_BADGE_STYLES = {
  new_ticket: 'bg-sky-50 text-sky-700 ring-sky-200',
  ticket_assigned: 'bg-indigo-50 text-indigo-700 ring-indigo-200',
  ticket_reply: 'bg-emerald-50 text-emerald-700 ring-emerald-200',
  sla_first_response_breach: 'bg-red-50 text-red-700 ring-red-200',
  sla_resolution_breach: 'bg-red-100 text-red-800 ring-red-300',
};

function formatDate(isoString) {
  if (!isoString) return '—';
  const date = new Date(isoString);
  return Number.isNaN(date.getTime()) ? isoString : date.toLocaleString();
}

export function NotificationsPage() {
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [offset, setOffset] = useState(0);

  const [notifications, setNotifications] = useState([]);
  const [total, setTotal] = useState(0);
  const [unreadCount, setUnreadCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [markingId, setMarkingId] = useState(null);
  const [markingAll, setMarkingAll] = useState(false);
  const [errorState, setErrorState] = useState(null);
  const [successMessage, setSuccessMessage] = useState(null);

  const loadFeedAndCount = useCallback(async () => {
    setLoading(true);
    setErrorState(null);
    const [feedResult, countResult] = await Promise.allSettled([
      listNotifications({
        unread_only: unreadOnly,
        limit: PAGE_LIMIT,
        offset,
      }),
      getUnreadNotificationCount(),
    ]);

    if (feedResult.status === 'fulfilled') {
      setNotifications(feedResult.value.items || []);
      setTotal(feedResult.value.total ?? 0);
    } else {
      setErrorState(extractApiError(feedResult.reason, 'Failed to load notifications.'));
    }

    if (countResult.status === 'fulfilled') {
      setUnreadCount(countResult.value.unread_count ?? 0);
    } else if (feedResult.status === 'fulfilled') {
      setErrorState(
        extractApiError(countResult.reason, 'Failed to refresh unread notification count.'),
      );
    }

    setLoading(false);
  }, [offset, unreadOnly]);

  useEffect(() => {
    loadFeedAndCount();
  }, [loadFeedAndCount]);

  async function handleMarkRead(notification) {
    setErrorState(null);
    setSuccessMessage(null);
    setMarkingId(notification.id);
    try {
      const updated = await markNotificationRead(notification.id);
      setNotifications((prev) =>
        prev.map((item) => (item.id === updated.id ? updated : item)),
      );
      if (!notification.is_read) {
        setUnreadCount((prev) => Math.max(0, prev - 1));
      }
      if (unreadOnly) {
        const nextOffset =
          notifications.length === 1 && offset > 0 ? Math.max(0, offset - PAGE_LIMIT) : offset;
        if (nextOffset !== offset) {
          setOffset(nextOffset);
        } else {
          await loadFeedAndCount();
        }
      }
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to mark notification as read.'));
    } finally {
      setMarkingId(null);
    }
  }

  async function handleMarkAllRead() {
    setErrorState(null);
    setSuccessMessage(null);
    setMarkingAll(true);
    try {
      const res = await markAllNotificationsRead();
      const count = res?.marked_count ?? 0;
      setSuccessMessage(
        count === 1
          ? 'Marked 1 notification as read.'
          : `Marked ${count} notifications as read.`,
      );
      setOffset(0);
      await loadFeedAndCount();
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to mark all notifications as read.'));
    } finally {
      setMarkingAll(false);
    }
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-xl font-semibold text-slate-900">Notifications</h1>
            <span
              aria-label="Unread notifications count"
              className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                unreadCount > 0
                  ? 'bg-brand-600 text-white'
                  : 'bg-slate-100 text-slate-600'
              }`}
            >
              {unreadCount} unread
            </span>
          </div>
          <p className="text-sm text-slate-500">
            In-app ticket alerts, assignments, replies, and SLA escalations for your account.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={loading}
            onClick={() => {
              setSuccessMessage(null);
              loadFeedAndCount();
            }}
            className="rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60"
          >
            Refresh
          </button>
          <button
            type="button"
            disabled={markingAll || unreadCount === 0}
            onClick={handleMarkAllRead}
            className="rounded-lg bg-brand-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-brand-700 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {markingAll ? 'Marking all...' : 'Mark all as read'}
          </button>
        </div>
      </div>

      <section className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-sm">
        <div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-1">
          <button
            type="button"
            onClick={() => {
              setUnreadOnly(false);
              setOffset(0);
            }}
            aria-pressed={!unreadOnly}
            className={`rounded-md px-3 py-1 text-xs font-medium transition-colors ${
              !unreadOnly
                ? 'bg-white text-slate-900 shadow-sm'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            All notifications
          </button>
          <button
            type="button"
            onClick={() => {
              setUnreadOnly(true);
              setOffset(0);
            }}
            aria-pressed={unreadOnly}
            className={`rounded-md px-3 py-1 text-xs font-medium transition-colors ${
              unreadOnly
                ? 'bg-white text-slate-900 shadow-sm'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            Unread only
          </button>
        </div>
        <p className="text-xs text-slate-500">
          Showing {unreadOnly ? 'unread' : 'all'} notifications ({total} total)
        </p>
      </section>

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
          className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-sm text-emerald-800"
        >
          {successMessage}
        </div>
      )}

      {loading ? (
        <LoadingSpinner label="Loading notifications..." />
      ) : notifications.length === 0 ? (
        <EmptyState
          title={unreadOnly ? 'No unread notifications' : 'No notifications yet'}
          description={
            unreadOnly
              ? 'You are caught up on all unread ticket notifications.'
              : 'Ticket assignments, replies, and SLA updates will appear here.'
          }
          action={
            unreadOnly ? (
              <button
                type="button"
                onClick={() => {
                  setUnreadOnly(false);
                  setOffset(0);
                }}
                className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                Show all notifications
              </button>
            ) : null
          }
        />
      ) : (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
          <ul className="divide-y divide-slate-100">
            {notifications.map((item) => {
              const eventLabel = EVENT_LABELS[item.event_type] || item.event_type;
              const eventStyle =
                EVENT_BADGE_STYLES[item.event_type] ||
                'bg-slate-100 text-slate-700 ring-slate-200';
              return (
                <li
                  key={item.id}
                  className={`flex flex-wrap items-start justify-between gap-4 p-4 ${
                    item.is_read ? 'bg-white' : 'bg-sky-50/40'
                  }`}
                >
                  <div className="min-w-0 flex-1 space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      {!item.is_read && (
                        <span
                          aria-label="Unread indicator"
                          className="inline-block h-2 w-2 rounded-full bg-brand-600"
                        />
                      )}
                      <span
                        className={`inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${eventStyle}`}
                      >
                        {eventLabel}
                      </span>
                      <span className="text-xs text-slate-500">
                        {formatDate(item.created_at)}
                      </span>
                      {item.is_read && item.read_at && (
                        <span className="text-xs text-slate-400">
                          · Read {formatDate(item.read_at)}
                        </span>
                      )}
                    </div>
                    <p className="text-sm font-semibold text-slate-900">{item.title}</p>
                    <p className="text-sm text-slate-700">{item.message}</p>
                  </div>

                  <div className="flex shrink-0 items-center gap-2">
                    <Link
                      to={`/tickets/${item.ticket_id}`}
                      className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                    >
                      View Ticket #{item.ticket_id}
                    </Link>
                    {!item.is_read && (
                      <button
                        type="button"
                        disabled={markingId === item.id}
                        onClick={() => handleMarkRead(item)}
                        className="rounded-md bg-slate-800 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-900 disabled:opacity-60"
                      >
                        {markingId === item.id ? 'Saving...' : 'Mark as read'}
                      </button>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>

          <Pagination
            total={total}
            limit={PAGE_LIMIT}
            offset={offset}
            onPageChange={(nextOffset) => setOffset(nextOffset)}
          />
        </div>
      )}
    </div>
  );
}
