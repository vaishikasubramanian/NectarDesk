import { useCallback, useEffect, useState } from 'react';
import { extractApiError } from '../../api/client';
import { listSlaPolicies, updateSlaPolicy } from '../../api/slaPolicies';
import { EmptyState } from '../../components/common/EmptyState';
import { ErrorBanner } from '../../components/common/ErrorBanner';
import { LoadingSpinner } from '../../components/common/LoadingSpinner';
import { PriorityBadge } from '../../components/tickets/TicketBadges';
import { USER_ROLES } from '../../constants/roles';
import { useAuth } from '../../context/AuthContext';

function formatMinutes(minutes) {
  if (typeof minutes !== 'number' || minutes <= 0) return '—';
  if (minutes < 60) return `${minutes} min`;
  const hours = minutes / 60;
  if (hours < 24) {
    const label = Number.isInteger(hours) ? `${hours}h` : `${hours.toFixed(1)}h`;
    return `${minutes} min (${label})`;
  }
  const days = hours / 24;
  const label = Number.isInteger(days) ? `${days}d` : `${days.toFixed(1)}d`;
  return `${minutes} min (${label})`;
}

function formatDate(isoString) {
  if (!isoString) return '—';
  const date = new Date(isoString);
  return Number.isNaN(date.getTime()) ? isoString : date.toLocaleString();
}

function parseStrictPositiveInt(rawValue) {
  const trimmed = String(rawValue ?? '').trim();
  if (!/^\d+$/.test(trimmed)) return null;
  const parsed = Number(trimmed);
  if (!Number.isSafeInteger(parsed) || parsed < 1 || parsed > 2147483647) {
    return null;
  }
  return parsed;
}

export function SlaPoliciesPage() {
  const { user } = useAuth();
  const isAdmin = user?.role === USER_ROLES.ADMIN;

  const [policies, setPolicies] = useState([]);
  const [loading, setLoading] = useState(true);
  const [errorState, setErrorState] = useState(null);
  const [successMessage, setSuccessMessage] = useState(null);

  // Admin inline edit state
  const [editingPriority, setEditingPriority] = useState(null);
  const [firstResponseInput, setFirstResponseInput] = useState('');
  const [resolutionInput, setResolutionInput] = useState('');
  const [saving, setSaving] = useState(false);

  const loadPolicies = useCallback(async () => {
    setLoading(true);
    setErrorState(null);
    try {
      const data = await listSlaPolicies();
      setPolicies(Array.isArray(data) ? data : []);
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to load SLA policies.'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadPolicies();
  }, [loadPolicies]);

  function startEditing(policy) {
    setErrorState(null);
    setSuccessMessage(null);
    setEditingPriority(policy.priority);
    setFirstResponseInput(String(policy.first_response_minutes));
    setResolutionInput(String(policy.resolution_minutes));
  }

  async function handleSave(event, policy) {
    event.preventDefault();
    if (!isAdmin) return;
    setErrorState(null);
    setSuccessMessage(null);

    const parsedFr = parseStrictPositiveInt(firstResponseInput);
    const parsedRes = parseStrictPositiveInt(resolutionInput);
    if (parsedFr === null || parsedRes === null) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'First-response and resolution targets must be positive whole numbers (minutes).',
      });
      return;
    }

    if (parsedRes < parsedFr) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Resolution target minutes must be greater than or equal to first-response minutes.',
      });
      return;
    }

    const patch = {};
    if (parsedFr !== policy.first_response_minutes) {
      patch.first_response_minutes = parsedFr;
    }
    if (parsedRes !== policy.resolution_minutes) {
      patch.resolution_minutes = parsedRes;
    }
    if (Object.keys(patch).length === 0) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Change at least one SLA target before saving.',
      });
      return;
    }

    setSaving(true);
    try {
      const updated = await updateSlaPolicy(policy.priority, patch);
      setPolicies((prev) =>
        prev.map((item) => (item.priority === updated.priority ? updated : item)),
      );
      setEditingPriority(null);
      setSuccessMessage(`SLA targets updated for ${updated.priority} priority.`);
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to update SLA policy.'));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">SLA Policies</h1>
          <p className="text-sm text-slate-500">
            {isAdmin
              ? 'Review and configure priority-based first-response and resolution SLA targets.'
              : 'Read-only priority SLA first-response and resolution targets.'}
          </p>
        </div>

        <button
          type="button"
          disabled={loading}
          onClick={() => {
            setSuccessMessage(null);
            loadPolicies();
          }}
          className="rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60"
        >
          Refresh
        </button>
      </div>

      <div className="rounded-xl border border-sky-200 bg-sky-50 px-4 py-3 text-xs leading-relaxed text-sky-900">
        <strong>Snapshot rule:</strong> Updating SLA policy targets affects only{' '}
        <strong>newly created tickets</strong> and <strong>future priority changes</strong>. Existing
        ticket SLA targets and deadlines remain unchanged at their recorded snapshot.
      </div>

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
        <LoadingSpinner label="Loading SLA policies..." />
      ) : policies.length === 0 ? (
        <EmptyState
          title="No SLA policies configured"
          description="Priority SLA policy records were not returned by the server."
        />
      ) : (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
              <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wide text-slate-600">
                <tr>
                  <th className="px-4 py-3">Priority</th>
                  <th className="px-4 py-3">First Response Target</th>
                  <th className="px-4 py-3">Resolution Target</th>
                  <th className="px-4 py-3">Last Updated</th>
                  <th className="px-4 py-3">Updated By</th>
                  {isAdmin && <th className="px-4 py-3 text-right">Actions</th>}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {policies.map((policy) => {
                  const isEditingRow = isAdmin && editingPriority === policy.priority;
                  const updaterLabel =
                    policy.updated_by_user?.full_name ||
                    (policy.updated_by_user_id ? `User #${policy.updated_by_user_id}` : 'System seed');

                  return (
                    <tr key={policy.id || policy.priority} className="align-top hover:bg-slate-50/70">
                      <td className="px-4 py-3">
                        <PriorityBadge priority={policy.priority} />
                      </td>
                      <td className="px-4 py-3">
                        {isEditingRow ? (
                          <div>
                            <label
                              htmlFor={`fr-minutes-${policy.priority}`}
                              className="sr-only"
                            >
                              {policy.priority} first-response minutes
                            </label>
                            <input
                              id={`fr-minutes-${policy.priority}`}
                              type="number"
                              min="1"
                              step="1"
                              value={firstResponseInput}
                              onChange={(e) => setFirstResponseInput(e.target.value)}
                              className="w-32 rounded-lg border border-slate-300 px-2.5 py-1 text-sm text-slate-900"
                            />
                            <p className="mt-1 text-xs text-slate-500">minutes</p>
                          </div>
                        ) : (
                          <span className="font-medium text-slate-900">
                            {formatMinutes(policy.first_response_minutes)}
                          </span>
                        )}
                      </td>
                      <td className="px-4 py-3">
                        {isEditingRow ? (
                          <div>
                            <label
                              htmlFor={`res-minutes-${policy.priority}`}
                              className="sr-only"
                            >
                              {policy.priority} resolution minutes
                            </label>
                            <input
                              id={`res-minutes-${policy.priority}`}
                              type="number"
                              min="1"
                              step="1"
                              value={resolutionInput}
                              onChange={(e) => setResolutionInput(e.target.value)}
                              className="w-32 rounded-lg border border-slate-300 px-2.5 py-1 text-sm text-slate-900"
                            />
                            <p className="mt-1 text-xs text-slate-500">minutes</p>
                          </div>
                        ) : (
                          <span className="font-medium text-slate-900">
                            {formatMinutes(policy.resolution_minutes)}
                          </span>
                        )}
                      </td>
                      <td className="px-4 py-3 text-xs text-slate-600">
                        {formatDate(policy.updated_at)}
                      </td>
                      <td className="px-4 py-3 text-xs text-slate-700">{updaterLabel}</td>
                      {isAdmin && (
                        <td className="px-4 py-3 text-right">
                          {isEditingRow ? (
                            <form
                              onSubmit={(e) => handleSave(e, policy)}
                              className="inline-flex items-center gap-2"
                            >
                              <button
                                type="submit"
                                disabled={saving}
                                className="rounded-md bg-brand-600 px-3 py-1 text-xs font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
                              >
                                {saving ? 'Saving...' : 'Save'}
                              </button>
                              <button
                                type="button"
                                onClick={() => setEditingPriority(null)}
                                className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                              >
                                Cancel
                              </button>
                            </form>
                          ) : (
                            <button
                              type="button"
                              onClick={() => startEditing(policy)}
                              className="rounded-md border border-slate-300 bg-white px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                            >
                              Edit Targets
                            </button>
                          )}
                        </td>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
