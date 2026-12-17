import { useCallback, useEffect, useMemo, useState } from 'react';
import { extractApiError } from '../../api/client';
import { listCompanies } from '../../api/crm';
import {
  createInvitation,
  listInvitations,
  revokeInvitation,
} from '../../api/invitations';
import { EmptyState } from '../../components/common/EmptyState';
import { ErrorBanner } from '../../components/common/ErrorBanner';
import { LoadingSpinner } from '../../components/common/LoadingSpinner';
import { Pagination } from '../../components/common/Pagination';

const PAGE_LIMIT = 20;

const EMPTY_CREATE_INVITATION = {
  company_id: '',
  label: '',
  max_uses: '',
  expires_at_local: '',
};

function formatDate(isoString) {
  if (!isoString) return 'Never';
  const date = new Date(isoString);
  return Number.isNaN(date.getTime()) ? isoString : date.toLocaleString();
}

function getEffectiveInvitationStatus(inv) {
  if (!inv.is_active) {
    return {
      label: 'Revoked',
      badgeClass: 'bg-slate-100 text-slate-700 ring-slate-200',
    };
  }
  const expired =
    Boolean(inv.is_expired) ||
    (inv.expires_at ? new Date(inv.expires_at).getTime() <= Date.now() : false);
  if (expired) {
    return {
      label: 'Expired',
      badgeClass: 'bg-amber-50 text-amber-800 ring-amber-200',
    };
  }
  const exhausted =
    Boolean(inv.is_exhausted) ||
    (inv.max_uses !== null && inv.max_uses !== undefined && inv.used_count >= inv.max_uses);
  if (exhausted) {
    return {
      label: 'Exhausted',
      badgeClass: 'bg-orange-50 text-orange-800 ring-orange-200',
    };
  }
  return {
    label: 'Active',
    badgeClass: 'bg-emerald-50 text-emerald-700 ring-emerald-200',
  };
}

export function InvitationsPage() {
  const [companies, setCompanies] = useState([]);
  const [companyFilter, setCompanyFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [offset, setOffset] = useState(0);

  const [invitations, setInvitations] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [errorState, setErrorState] = useState(null);
  const [successMessage, setSuccessMessage] = useState(null);

  // Create form state
  const [showCreateForm, setShowCreateForm] = useState(false);
  const [createForm, setCreateForm] = useState(EMPTY_CREATE_INVITATION);
  const [creating, setCreating] = useState(false);

  // One-time plaintext invitation code held in memory only until dismissed/unmounted
  const [createdReveal, setCreatedReveal] = useState(null);
  const [copiedCode, setCopiedCode] = useState(false);

  // Pending revocation target
  const [pendingRevoke, setPendingRevoke] = useState(null);
  const [revokingId, setRevokingId] = useState(null);

  useEffect(() => {
    let active = true;
    listCompanies({ limit: 100 })
      .then((data) => {
        if (active) setCompanies(data.items || []);
      })
      .catch(() => {
        // Fallback: company IDs still render if directory lookup fails
      });
    return () => {
      active = false;
    };
  }, []);

  const companyNameById = useMemo(() => {
    const map = {};
    for (const co of companies) {
      map[co.id] = co.name;
    }
    return map;
  }, [companies]);

  const activeCompanies = useMemo(
    () => companies.filter((co) => Boolean(co.is_active)),
    [companies],
  );

  const loadInvitations = useCallback(async () => {
    setLoading(true);
    setErrorState(null);
    try {
      const query = {
        limit: PAGE_LIMIT,
        offset,
      };
      if (companyFilter) query.company_id = Number(companyFilter);
      if (statusFilter === 'true') query.is_active = true;
      if (statusFilter === 'false') query.is_active = false;

      const data = await listInvitations(query);
      setInvitations(data.items || []);
      setTotal(data.total ?? 0);
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to load company invitations.'));
    } finally {
      setLoading(false);
    }
  }, [companyFilter, offset, statusFilter]);

  useEffect(() => {
    loadInvitations();
  }, [loadInvitations]);

  async function handleCreateSubmit(event) {
    event.preventDefault();
    setErrorState(null);
    setSuccessMessage(null);
    setCopiedCode(false);

    if (!createForm.company_id) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Select an active company for this invitation.',
      });
      return;
    }

    let parsedMaxUses;
    if (String(createForm.max_uses).trim() !== '') {
      const trimmed = String(createForm.max_uses).trim();
      if (!/^\d+$/.test(trimmed) || Number(trimmed) < 1) {
        setErrorState({
          code: 'VALIDATION_ERROR',
          message: 'Max uses must be a positive whole number.',
        });
        return;
      }
      parsedMaxUses = Number(trimmed);
    }

    let utcExpiresAt;
    if (String(createForm.expires_at_local).trim() !== '') {
      const parsedDate = new Date(createForm.expires_at_local);
      if (Number.isNaN(parsedDate.getTime()) || parsedDate.getTime() <= Date.now()) {
        setErrorState({
          code: 'VALIDATION_ERROR',
          message: 'Expiration date and time must be strictly in the future.',
        });
        return;
      }
      utcExpiresAt = parsedDate.toISOString();
    }

    setCreating(true);
    try {
      const created = await createInvitation({
        company_id: createForm.company_id,
        label: createForm.label,
        max_uses: parsedMaxUses,
        expires_at: utcExpiresAt,
      });
      setCreatedReveal({
        id: created.id,
        companyName:
          companyNameById[created.company_id] || `Company #${created.company_id}`,
        label: created.label,
        invitationCode: created.invitation_code,
      });
      setCreateForm(EMPTY_CREATE_INVITATION);
      setShowCreateForm(false);
      setOffset(0);
      await loadInvitations();
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to generate invitation.'));
    } finally {
      setCreating(false);
    }
  }

  async function handleCopyCode() {
    if (!createdReveal?.invitationCode) return;
    try {
      await navigator.clipboard?.writeText(createdReveal.invitationCode);
      setCopiedCode(true);
    } catch {
      setCopiedCode(false);
    }
  }

  async function confirmRevoke() {
    if (!pendingRevoke) return;
    setErrorState(null);
    setSuccessMessage(null);
    setRevokingId(pendingRevoke.id);
    try {
      const updated = await revokeInvitation(pendingRevoke.id);
      setInvitations((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
      setPendingRevoke(null);
      setSuccessMessage(`Invitation #${updated.id} revoked.`);
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to revoke invitation.'));
    } finally {
      setRevokingId(null);
    }
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Company Invitations</h1>
          <p className="text-sm text-slate-500">
            Generate single-display customer registration codes and revoke active invitations.
          </p>
        </div>

        <button
          type="button"
          onClick={() => {
            setErrorState(null);
            setSuccessMessage(null);
            setPendingRevoke(null);
            setShowCreateForm((prev) => !prev);
          }}
          className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700"
        >
          {showCreateForm ? 'Close Form' : 'Generate Invitation'}
        </button>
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

      {createdReveal && (
        <section
          role="status"
          aria-labelledby="one-time-code-heading"
          className="rounded-xl border border-emerald-300 bg-emerald-50 p-5 shadow-sm"
        >
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h2 id="one-time-code-heading" className="text-base font-semibold text-emerald-950">
                Invitation Created for {createdReveal.companyName}
              </h2>
              <p className="mt-1 text-xs text-emerald-900">
                Copy and share this plaintext invitation code now. Only its cryptographic HMAC hash
                is stored on the server — <strong>it cannot be recovered</strong> once dismissed or
                after reloading the page.
              </p>
            </div>
            <button
              type="button"
              onClick={() => {
                setCreatedReveal(null);
                setCopiedCode(false);
              }}
              className="rounded-md border border-emerald-300 bg-white px-3 py-1 text-xs font-medium text-emerald-900 hover:bg-emerald-100"
            >
              Dismiss
            </button>
          </div>

          <div className="mt-3 flex flex-wrap items-center gap-3">
            <code className="rounded-lg border border-emerald-300 bg-white px-3 py-2 font-mono text-sm font-bold tracking-wide text-slate-900">
              {createdReveal.invitationCode}
            </code>
            <button
              type="button"
              onClick={handleCopyCode}
              className="rounded-lg bg-emerald-700 px-3.5 py-2 text-xs font-semibold text-white hover:bg-emerald-800"
            >
              {copiedCode ? 'Copied!' : 'Copy Code'}
            </button>
          </div>
        </section>
      )}

      {pendingRevoke && (
        <div
          role="alertdialog"
          aria-labelledby="revoke-invitation-title"
          className="rounded-xl border border-amber-300 bg-amber-50 p-4 shadow-sm"
        >
          <h2 id="revoke-invitation-title" className="text-sm font-semibold text-amber-950">
            Confirm Invitation Revocation: #{pendingRevoke.id}
            {pendingRevoke.label ? ` (${pendingRevoke.label})` : ''}
          </h2>
          <p className="mt-1 text-xs text-amber-900">
            Revoking sets <code>is_active = false</code> immediately so no additional Customers can
            register with this code. Existing Customer accounts remain unaffected.
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            <button
              type="button"
              disabled={revokingId === pendingRevoke.id}
              onClick={confirmRevoke}
              className="rounded-lg bg-amber-700 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-amber-800 disabled:opacity-60"
            >
              {revokingId === pendingRevoke.id ? 'Revoking...' : 'Confirm Revoke'}
            </button>
            <button
              type="button"
              onClick={() => setPendingRevoke(null)}
              className="rounded-lg border border-amber-300 bg-white px-3.5 py-1.5 text-xs font-medium text-amber-900 hover:bg-amber-100"
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {showCreateForm && (
        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <h2 className="text-base font-semibold text-slate-900">Generate Company Invitation</h2>
          {activeCompanies.length === 0 ? (
            <p className="mt-2 text-sm text-amber-800">
              An active company is required before generating an invitation code.
            </p>
          ) : (
            <form onSubmit={handleCreateSubmit} noValidate className="mt-4 space-y-4">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div>
                  <label htmlFor="invite-company" className="block text-xs font-medium text-slate-700">
                    Active Company
                  </label>
                  <select
                    id="invite-company"
                    required
                    value={createForm.company_id}
                    onChange={(e) => setCreateForm((p) => ({ ...p, company_id: e.target.value }))}
                    className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900"
                  >
                    <option value="">Select active company...</option>
                    {activeCompanies.map((co) => (
                      <option key={co.id} value={co.id}>
                        {co.name}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="invite-label" className="block text-xs font-medium text-slate-700">
                    Label (optional)
                  </label>
                  <input
                    id="invite-label"
                    type="text"
                    maxLength={100}
                    value={createForm.label}
                    onChange={(e) => setCreateForm((p) => ({ ...p, label: e.target.value }))}
                    placeholder="Q4 Customer Onboarding"
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                  />
                </div>
                <div>
                  <label htmlFor="invite-max-uses" className="block text-xs font-medium text-slate-700">
                    Max Uses (optional)
                  </label>
                  <input
                    id="invite-max-uses"
                    type="number"
                    min="1"
                    step="1"
                    value={createForm.max_uses}
                    onChange={(e) => setCreateForm((p) => ({ ...p, max_uses: e.target.value }))}
                    placeholder="Leave blank for unlimited"
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                  />
                </div>
                <div>
                  <label htmlFor="invite-expires-at" className="block text-xs font-medium text-slate-700">
                    Expires At (optional, converted to UTC)
                  </label>
                  <input
                    id="invite-expires-at"
                    type="datetime-local"
                    value={createForm.expires_at_local}
                    onChange={(e) =>
                      setCreateForm((p) => ({ ...p, expires_at_local: e.target.value }))
                    }
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                  />
                </div>
              </div>

              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setShowCreateForm(false)}
                  className="rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={creating}
                  className="rounded-lg bg-brand-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
                >
                  {creating ? 'Generating...' : 'Create Invitation'}
                </button>
              </div>
            </form>
          )}
        </section>
      )}

      <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div>
            <label htmlFor="invite-company-filter" className="block text-xs font-medium text-slate-600">
              Company
            </label>
            <select
              id="invite-company-filter"
              value={companyFilter}
              onChange={(e) => {
                setCompanyFilter(e.target.value);
                setOffset(0);
              }}
              className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900"
            >
              <option value="">All companies</option>
              {companies.map((co) => (
                <option key={co.id} value={co.id}>
                  {co.name}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="invite-status-filter" className="block text-xs font-medium text-slate-600">
              Active Flag
            </label>
            <select
              id="invite-status-filter"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                setOffset(0);
              }}
              className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900"
            >
              <option value="">All invitations</option>
              <option value="true">Active flag true</option>
              <option value="false">Revoked (inactive)</option>
            </select>
          </div>

          <div className="flex items-end justify-end">
            <button
              type="button"
              onClick={() => {
                setCompanyFilter('');
                setStatusFilter('');
                setOffset(0);
              }}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              Reset filters
            </button>
          </div>
        </div>
      </section>

      {loading ? (
        <LoadingSpinner label="Loading invitations..." />
      ) : invitations.length === 0 ? (
        <EmptyState
          title="No invitations found"
          description="Generate a company invitation code so customers can register."
        />
      ) : (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
          <div className="hidden overflow-x-auto md:block">
            <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
              <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wide text-slate-600">
                <tr>
                  <th className="px-4 py-3">Invitation</th>
                  <th className="px-4 py-3">Company</th>
                  <th className="px-4 py-3">Status</th>
                  <th className="px-4 py-3">Usage</th>
                  <th className="px-4 py-3">Expires</th>
                  <th className="px-4 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {invitations.map((inv) => {
                  const status = getEffectiveInvitationStatus(inv);
                  return (
                    <tr key={inv.id} className="hover:bg-slate-50/70">
                      <td className="px-4 py-3">
                        <p className="font-medium text-slate-900">
                          {inv.label || `Invitation #${inv.id}`}
                        </p>
                        <p className="text-xs text-slate-500">
                          ID #{inv.id} · Created {formatDate(inv.created_at)}
                        </p>
                      </td>
                      <td className="px-4 py-3 text-xs text-slate-700">
                        {companyNameById[inv.company_id] || `Company #${inv.company_id}`}
                      </td>
                      <td className="px-4 py-3">
                        <span
                          className={`inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${status.badgeClass}`}
                        >
                          {status.label}
                        </span>
                      </td>
                      <td className="px-4 py-3 text-xs text-slate-700">
                        {inv.max_uses !== null && inv.max_uses !== undefined
                          ? `${inv.used_count} / ${inv.max_uses}`
                          : `${inv.used_count} (unlimited)`}
                      </td>
                      <td className="px-4 py-3 text-xs text-slate-600">
                        {formatDate(inv.expires_at)}
                      </td>
                      <td className="px-4 py-3 text-right">
                        {inv.is_active ? (
                          <button
                            type="button"
                            disabled={revokingId === inv.id}
                            onClick={() => {
                              setErrorState(null);
                              setSuccessMessage(null);
                              setPendingRevoke(inv);
                            }}
                            className="rounded-md border border-amber-300 bg-amber-50 px-2.5 py-1 text-xs font-medium text-amber-900 hover:bg-amber-100 disabled:opacity-50"
                          >
                            Revoke
                          </button>
                        ) : (
                          <span className="text-xs text-slate-400">Revoked</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <ul className="divide-y divide-slate-100 md:hidden">
            {invitations.map((inv) => {
              const status = getEffectiveInvitationStatus(inv);
              return (
                <li key={inv.id} className="space-y-2 p-4">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <p className="font-medium text-slate-900">
                        {inv.label || `Invitation #${inv.id}`}
                      </p>
                      <p className="text-xs text-slate-500">
                        {companyNameById[inv.company_id] || `Company #${inv.company_id}`}
                      </p>
                    </div>
                    <span
                      className={`inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${status.badgeClass}`}
                    >
                      {status.label}
                    </span>
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600">
                    <span>
                      Uses:{' '}
                      {inv.max_uses !== null && inv.max_uses !== undefined
                        ? `${inv.used_count} / ${inv.max_uses}`
                        : `${inv.used_count} (unlimited)`}
                    </span>
                    {inv.is_active && (
                      <button
                        type="button"
                        onClick={() => setPendingRevoke(inv)}
                        className="rounded-md border border-amber-300 bg-amber-50 px-2.5 py-1 font-medium text-amber-900"
                      >
                        Revoke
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
