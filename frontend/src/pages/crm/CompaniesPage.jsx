import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { extractApiError } from '../../api/client';
import { createCompany, listCompanies, updateCompany } from '../../api/crm';
import { EmptyState } from '../../components/common/EmptyState';
import { ErrorBanner } from '../../components/common/ErrorBanner';
import { LoadingSpinner } from '../../components/common/LoadingSpinner';
import { Pagination } from '../../components/common/Pagination';
import { USER_ROLES } from '../../constants/roles';
import { useAuth } from '../../context/AuthContext';

const PAGE_LIMIT = 20;

const EMPTY_CREATE_FORM = {
  name: '',
  domain: '',
  industry: '',
  phone: '',
  notes: '',
  is_active: true,
};

function formatDate(isoString) {
  if (!isoString) return '—';
  const date = new Date(isoString);
  return Number.isNaN(date.getTime()) ? isoString : date.toLocaleString();
}

function buildCompanyPatchPayload(original, draft) {
  const patch = {};
  const trimmedName = draft.name.trim();
  if (trimmedName !== original.name) {
    patch.name = trimmedName;
  }

  for (const field of ['domain', 'industry', 'phone', 'notes']) {
    const nextVal = draft[field].trim();
    const prevVal = (original[field] ?? '').trim();
    if (nextVal !== prevVal) {
      patch[field] = nextVal ? nextVal : null;
    }
  }

  if (Boolean(draft.is_active) !== Boolean(original.is_active)) {
    patch.is_active = Boolean(draft.is_active);
  }
  return patch;
}

export function CompaniesPage() {
  const { user } = useAuth();
  const role = user?.role;
  const isLeadOrAdmin = role === USER_ROLES.TEAM_LEAD || role === USER_ROLES.ADMIN;

  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [offset, setOffset] = useState(0);

  const [companies, setCompanies] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [errorState, setErrorState] = useState(null);
  const [successMessage, setSuccessMessage] = useState(null);

  // Create form state (Team Lead / Admin only)
  const [showCreateForm, setShowCreateForm] = useState(false);
  const [createForm, setCreateForm] = useState(EMPTY_CREATE_FORM);
  const [creating, setCreating] = useState(false);

  // Edit form state (Team Lead / Admin only)
  const [editingCompany, setEditingCompany] = useState(null);
  const [editForm, setEditForm] = useState(EMPTY_CREATE_FORM);
  const [savingEdit, setSavingEdit] = useState(false);

  // Pending deactivation confirmation target
  const [pendingDeactivate, setPendingDeactivate] = useState(null);
  const [togglingId, setTogglingId] = useState(null);

  const loadCompanies = useCallback(async () => {
    setLoading(true);
    setErrorState(null);
    try {
      const query = {
        search,
        limit: PAGE_LIMIT,
        offset,
      };
      if (statusFilter === 'true') query.is_active = true;
      if (statusFilter === 'false') query.is_active = false;

      const data = await listCompanies(query);
      setCompanies(data.items || []);
      setTotal(data.total ?? 0);
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to load companies.'));
    } finally {
      setLoading(false);
    }
  }, [offset, search, statusFilter]);

  useEffect(() => {
    loadCompanies();
  }, [loadCompanies]);

  function startEditing(company) {
    setErrorState(null);
    setSuccessMessage(null);
    setShowCreateForm(false);
    setPendingDeactivate(null);
    setEditingCompany(company);
    setEditForm({
      name: company.name || '',
      domain: company.domain || '',
      industry: company.industry || '',
      phone: company.phone || '',
      notes: company.notes || '',
      is_active: Boolean(company.is_active),
    });
  }

  async function handleCreateSubmit(event) {
    event.preventDefault();
    if (!isLeadOrAdmin) return;
    setErrorState(null);
    setSuccessMessage(null);

    const trimmedName = createForm.name.trim();
    if (trimmedName.length < 2 || trimmedName.length > 150) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Company name must be between 2 and 150 characters.',
      });
      return;
    }

    setCreating(true);
    try {
      const created = await createCompany(createForm);
      setCreateForm(EMPTY_CREATE_FORM);
      setShowCreateForm(false);
      setSuccessMessage(`Company "${created.name}" created.`);
      setOffset(0);
      await loadCompanies();
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to create company.'));
    } finally {
      setCreating(false);
    }
  }

  async function submitCompanyUpdate(companyId, patchPayload, feedbackMessage) {
    const updated = await updateCompany(companyId, patchPayload);
    setCompanies((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
    if (editingCompany?.id === updated.id) {
      setEditingCompany(null);
    }
    setPendingDeactivate(null);
    setSuccessMessage(feedbackMessage || `Company "${updated.name}" updated.`);
    return updated;
  }

  async function handleEditSubmit(event) {
    event.preventDefault();
    if (!isLeadOrAdmin || !editingCompany) return;
    setErrorState(null);
    setSuccessMessage(null);

    const trimmedName = editForm.name.trim();
    if (trimmedName.length < 2 || trimmedName.length > 150) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Company name must be between 2 and 150 characters.',
      });
      return;
    }

    const patchPayload = buildCompanyPatchPayload(editingCompany, editForm);
    if (Object.keys(patchPayload).length === 0) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Change at least one field before saving.',
      });
      return;
    }

    if (editingCompany.is_active && patchPayload.is_active === false) {
      setPendingDeactivate({
        company: editingCompany,
        patchPayload,
      });
      return;
    }

    setSavingEdit(true);
    try {
      await submitCompanyUpdate(editingCompany.id, patchPayload);
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to update company.'));
    } finally {
      setSavingEdit(false);
    }
  }

  function handleQuickToggle(company) {
    if (!isLeadOrAdmin) return;
    setErrorState(null);
    setSuccessMessage(null);

    if (company.is_active) {
      setPendingDeactivate({
        company,
        patchPayload: { is_active: false },
      });
      return;
    }

    setTogglingId(company.id);
    submitCompanyUpdate(
      company.id,
      { is_active: true },
      `Company "${company.name}" reactivated.`,
    )
      .catch((error) => {
        setErrorState(extractApiError(error, 'Failed to reactivate company.'));
      })
      .finally(() => {
        setTogglingId(null);
      });
  }

  async function confirmDeactivate() {
    if (!pendingDeactivate) return;
    const { company, patchPayload } = pendingDeactivate;
    setErrorState(null);
    setSuccessMessage(null);
    setTogglingId(company.id);
    setSavingEdit(true);
    try {
      await submitCompanyUpdate(
        company.id,
        patchPayload,
        `Company "${company.name}" deactivated.`,
      );
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to deactivate company.'));
    } finally {
      setTogglingId(null);
      setSavingEdit(false);
    }
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">CRM Companies</h1>
          <p className="text-sm text-slate-500">
            {isLeadOrAdmin
              ? 'Manage client organizations, contact directories, and active portal status.'
              : 'Read-only directory of client organizations visible to support staff.'}
          </p>
        </div>

        {isLeadOrAdmin && (
          <button
            type="button"
            onClick={() => {
              setErrorState(null);
              setSuccessMessage(null);
              setEditingCompany(null);
              setPendingDeactivate(null);
              setShowCreateForm((prev) => !prev);
            }}
            className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700"
          >
            {showCreateForm ? 'Close Form' : 'New Company'}
          </button>
        )}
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

      {pendingDeactivate && (
        <div
          role="alertdialog"
          aria-labelledby="deactivate-company-title"
          className="rounded-xl border border-amber-300 bg-amber-50 p-4 shadow-sm"
        >
          <h2 id="deactivate-company-title" className="text-sm font-semibold text-amber-950">
            Confirm Company Deactivation: {pendingDeactivate.company.name}
          </h2>
          <p className="mt-1 text-xs leading-relaxed text-amber-900">
            Deactivating this company sets <code>is_active = false</code> without deleting records.
            Customers belonging to this company will be blocked from logging in or registering, and
            staff cannot create new CRM contacts, invitations, or tickets for an inactive company.
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            <button
              type="button"
              disabled={togglingId === pendingDeactivate.company.id}
              onClick={confirmDeactivate}
              className="rounded-lg bg-amber-700 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-amber-800 disabled:opacity-60"
            >
              {togglingId === pendingDeactivate.company.id
                ? 'Deactivating...'
                : 'Confirm Deactivate'}
            </button>
            <button
              type="button"
              onClick={() => setPendingDeactivate(null)}
              className="rounded-lg border border-amber-300 bg-white px-3.5 py-1.5 text-xs font-medium text-amber-900 hover:bg-amber-100"
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {isLeadOrAdmin && showCreateForm && (
        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <h2 className="text-base font-semibold text-slate-900">Create Client Company</h2>
          <form onSubmit={handleCreateSubmit} noValidate className="mt-4 space-y-4">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="create-company-name" className="block text-xs font-medium text-slate-700">
                  Company Name
                </label>
                <input
                  id="create-company-name"
                  type="text"
                  required
                  value={createForm.name}
                  onChange={(e) => setCreateForm((p) => ({ ...p, name: e.target.value }))}
                  placeholder="Acme Corporation"
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                />
              </div>
              <div>
                <label htmlFor="create-company-domain" className="block text-xs font-medium text-slate-700">
                  Domain (optional)
                </label>
                <input
                  id="create-company-domain"
                  type="text"
                  value={createForm.domain}
                  onChange={(e) => setCreateForm((p) => ({ ...p, domain: e.target.value }))}
                  placeholder="acme.com"
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                />
              </div>
              <div>
                <label htmlFor="create-company-industry" className="block text-xs font-medium text-slate-700">
                  Industry (optional)
                </label>
                <input
                  id="create-company-industry"
                  type="text"
                  value={createForm.industry}
                  onChange={(e) => setCreateForm((p) => ({ ...p, industry: e.target.value }))}
                  placeholder="SaaS / FinTech"
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                />
              </div>
              <div>
                <label htmlFor="create-company-phone" className="block text-xs font-medium text-slate-700">
                  Phone (optional)
                </label>
                <input
                  id="create-company-phone"
                  type="text"
                  value={createForm.phone}
                  onChange={(e) => setCreateForm((p) => ({ ...p, phone: e.target.value }))}
                  placeholder="+1-555-0100"
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                />
              </div>
            </div>
            <div>
              <label htmlFor="create-company-notes" className="block text-xs font-medium text-slate-700">
                Notes (optional)
              </label>
              <textarea
                id="create-company-notes"
                rows={2}
                value={createForm.notes}
                onChange={(e) => setCreateForm((p) => ({ ...p, notes: e.target.value }))}
                className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
              />
            </div>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <label className="inline-flex items-center gap-2 text-sm text-slate-700">
                <input
                  type="checkbox"
                  checked={createForm.is_active}
                  onChange={(e) => setCreateForm((p) => ({ ...p, is_active: e.target.checked }))}
                  className="h-4 w-4 rounded border-slate-300 text-brand-600"
                />
                <span>Active company</span>
              </label>
              <div className="flex gap-2">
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
                  {creating ? 'Creating...' : 'Create Company'}
                </button>
              </div>
            </div>
          </form>
        </section>
      )}

      {isLeadOrAdmin && editingCompany && (
        <section className="rounded-xl border border-brand-200 bg-white p-5 shadow-sm">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-slate-900">
              Edit Company: {editingCompany.name}
            </h2>
            <button
              type="button"
              onClick={() => setEditingCompany(null)}
              className="text-xs font-medium text-slate-500 hover:text-slate-800"
            >
              Close
            </button>
          </div>
          <form onSubmit={handleEditSubmit} noValidate className="mt-4 space-y-4">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="edit-company-name" className="block text-xs font-medium text-slate-700">
                  Company Name
                </label>
                <input
                  id="edit-company-name"
                  type="text"
                  required
                  value={editForm.name}
                  onChange={(e) => setEditForm((p) => ({ ...p, name: e.target.value }))}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                />
              </div>
              <div>
                <label htmlFor="edit-company-domain" className="block text-xs font-medium text-slate-700">
                  Domain
                </label>
                <input
                  id="edit-company-domain"
                  type="text"
                  value={editForm.domain}
                  onChange={(e) => setEditForm((p) => ({ ...p, domain: e.target.value }))}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                />
              </div>
              <div>
                <label htmlFor="edit-company-industry" className="block text-xs font-medium text-slate-700">
                  Industry
                </label>
                <input
                  id="edit-company-industry"
                  type="text"
                  value={editForm.industry}
                  onChange={(e) => setEditForm((p) => ({ ...p, industry: e.target.value }))}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                />
              </div>
              <div>
                <label htmlFor="edit-company-phone" className="block text-xs font-medium text-slate-700">
                  Phone
                </label>
                <input
                  id="edit-company-phone"
                  type="text"
                  value={editForm.phone}
                  onChange={(e) => setEditForm((p) => ({ ...p, phone: e.target.value }))}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                />
              </div>
            </div>
            <div>
              <label htmlFor="edit-company-notes" className="block text-xs font-medium text-slate-700">
                Notes
              </label>
              <textarea
                id="edit-company-notes"
                rows={2}
                value={editForm.notes}
                onChange={(e) => setEditForm((p) => ({ ...p, notes: e.target.value }))}
                className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
              />
            </div>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <label className="inline-flex items-center gap-2 text-sm text-slate-700">
                <input
                  type="checkbox"
                  checked={editForm.is_active}
                  onChange={(e) => setEditForm((p) => ({ ...p, is_active: e.target.checked }))}
                  className="h-4 w-4 rounded border-slate-300 text-brand-600"
                />
                <span>Active company</span>
              </label>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => setEditingCompany(null)}
                  className="rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={savingEdit}
                  className="rounded-lg bg-brand-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
                >
                  {savingEdit ? 'Saving...' : 'Save Company'}
                </button>
              </div>
            </div>
          </form>
        </section>
      )}

      <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div>
            <label htmlFor="company-search" className="block text-xs font-medium text-slate-600">
              Search Companies
            </label>
            <input
              id="company-search"
              type="search"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setOffset(0);
              }}
              placeholder="Name, domain, or industry..."
              className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
            />
          </div>

          <div>
            <label htmlFor="company-status-filter" className="block text-xs font-medium text-slate-600">
              Active Status
            </label>
            <select
              id="company-status-filter"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                setOffset(0);
              }}
              className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900"
            >
              <option value="">All statuses</option>
              <option value="true">Active only</option>
              <option value="false">Inactive only</option>
            </select>
          </div>

          <div className="flex items-end justify-between sm:justify-end">
            <button
              type="button"
              onClick={() => {
                setSearch('');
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
        <LoadingSpinner label="Loading companies..." />
      ) : companies.length === 0 ? (
        <EmptyState
          title="No companies found"
          description="No client organizations match the current search or status filters."
          action={
            isLeadOrAdmin ? (
              <button
                type="button"
                onClick={() => setShowCreateForm(true)}
                className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700"
              >
                Create Company
              </button>
            ) : null
          }
        />
      ) : (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
          <div className="hidden overflow-x-auto md:block">
            <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
              <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wide text-slate-600">
                <tr>
                  <th className="px-4 py-3">Company</th>
                  <th className="px-4 py-3">Industry / Phone</th>
                  <th className="px-4 py-3">Status</th>
                  <th className="px-4 py-3">Updated</th>
                  <th className="px-4 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {companies.map((company) => (
                  <tr key={company.id} className="hover:bg-slate-50/70">
                    <td className="px-4 py-3">
                      <p className="font-medium text-slate-900">{company.name}</p>
                      <p className="text-xs text-slate-500">
                        {company.domain || 'No domain'}
                        {company.notes ? ` · ${company.notes}` : ''}
                      </p>
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-700">
                      <p>{company.industry || '—'}</p>
                      <p className="text-slate-500">{company.phone || '—'}</p>
                    </td>
                    <td className="px-4 py-3">
                      <span
                        className={`inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${
                          company.is_active
                            ? 'bg-emerald-50 text-emerald-700 ring-emerald-200'
                            : 'bg-slate-100 text-slate-600 ring-slate-200'
                        }`}
                      >
                        {company.is_active ? 'Active' : 'Inactive'}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-500">
                      {formatDate(company.updated_at)}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <div className="inline-flex items-center gap-2">
                        <Link
                          to={`/crm/contacts?company_id=${company.id}`}
                          className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                        >
                          Contacts
                        </Link>
                        {isLeadOrAdmin && (
                          <>
                            <button
                              type="button"
                              onClick={() => startEditing(company)}
                              className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                            >
                              Edit
                            </button>
                            <button
                              type="button"
                              disabled={togglingId === company.id}
                              onClick={() => handleQuickToggle(company)}
                              className={`rounded-md border px-2.5 py-1 text-xs font-medium disabled:opacity-50 ${
                                company.is_active
                                  ? 'border-amber-300 bg-amber-50 text-amber-900 hover:bg-amber-100'
                                  : 'border-emerald-300 bg-emerald-50 text-emerald-800 hover:bg-emerald-100'
                              }`}
                            >
                              {company.is_active ? 'Deactivate' : 'Reactivate'}
                            </button>
                          </>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <ul className="divide-y divide-slate-100 md:hidden">
            {companies.map((company) => (
              <li key={company.id} className="space-y-2 p-4">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <p className="font-medium text-slate-900">{company.name}</p>
                    <p className="text-xs text-slate-500">{company.domain || 'No domain'}</p>
                  </div>
                  <span
                    className={`inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${
                      company.is_active
                        ? 'bg-emerald-50 text-emerald-700 ring-emerald-200'
                        : 'bg-slate-100 text-slate-600 ring-slate-200'
                    }`}
                  >
                    {company.is_active ? 'Active' : 'Inactive'}
                  </span>
                </div>
                <div className="flex flex-wrap gap-2">
                  <Link
                    to={`/crm/contacts?company_id=${company.id}`}
                    className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700"
                  >
                    Contacts
                  </Link>
                  {isLeadOrAdmin && (
                    <>
                      <button
                        type="button"
                        onClick={() => startEditing(company)}
                        className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700"
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        disabled={togglingId === company.id}
                        onClick={() => handleQuickToggle(company)}
                        className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700"
                      >
                        {company.is_active ? 'Deactivate' : 'Reactivate'}
                      </button>
                    </>
                  )}
                </div>
              </li>
            ))}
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
