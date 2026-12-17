import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { extractApiError } from '../../api/client';
import {
  createContact,
  listCompanies,
  listContacts,
  listContactTickets,
  updateContact,
} from '../../api/crm';
import { EmptyState } from '../../components/common/EmptyState';
import { ErrorBanner } from '../../components/common/ErrorBanner';
import { LoadingSpinner } from '../../components/common/LoadingSpinner';
import { Pagination } from '../../components/common/Pagination';
import { PriorityBadge, StatusBadge } from '../../components/tickets/TicketBadges';
import { USER_ROLES } from '../../constants/roles';
import { useAuth } from '../../context/AuthContext';

const PAGE_LIMIT = 20;
const HISTORY_LIMIT = 10;

const EMPTY_CREATE_CONTACT = {
  company_id: '',
  full_name: '',
  email: '',
  phone: '',
  job_title: '',
  is_active: true,
};

function formatDate(isoString) {
  if (!isoString) return '—';
  const date = new Date(isoString);
  return Number.isNaN(date.getTime()) ? isoString : date.toLocaleString();
}

function buildContactPatchPayload(original, draft) {
  const patch = {};
  const trimmedName = draft.full_name.trim();
  const normalizedEmail = draft.email.trim().toLowerCase();

  if (trimmedName !== original.full_name) {
    patch.full_name = trimmedName;
  }
  if (normalizedEmail !== original.email.trim().toLowerCase()) {
    patch.email = normalizedEmail;
  }

  for (const field of ['phone', 'job_title']) {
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

export function ContactsPage() {
  const { user } = useAuth();
  const role = user?.role;
  const isLeadOrAdmin = role === USER_ROLES.TEAM_LEAD || role === USER_ROLES.ADMIN;
  const isAgent = role === USER_ROLES.SUPPORT_AGENT;
  const [searchParams, setSearchParams] = useSearchParams();

  const [companies, setCompanies] = useState([]);
  const [search, setSearch] = useState('');
  const [companyFilter, setCompanyFilter] = useState(() => searchParams.get('company_id') || '');
  const [statusFilter, setStatusFilter] = useState('');
  const [offset, setOffset] = useState(0);

  const [contacts, setContacts] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [errorState, setErrorState] = useState(null);
  const [successMessage, setSuccessMessage] = useState(null);

  // Create contact form state
  const [showCreateForm, setShowCreateForm] = useState(false);
  const [createForm, setCreateForm] = useState(EMPTY_CREATE_CONTACT);
  const [creating, setCreating] = useState(false);

  // Edit contact form state (`company_id` is strictly immutable)
  const [editingContact, setEditingContact] = useState(null);
  const [editForm, setEditForm] = useState(EMPTY_CREATE_CONTACT);
  const [savingEdit, setSavingEdit] = useState(false);
  const [togglingId, setTogglingId] = useState(null);

  // Contact ticket history panel state
  const [historyContact, setHistoryContact] = useState(null);
  const [historyTickets, setHistoryTickets] = useState([]);
  const [historyTotal, setHistoryTotal] = useState(0);
  const [historyOffset, setHistoryOffset] = useState(0);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState(null);

  useEffect(() => {
    let active = true;
    listCompanies({ limit: 100 })
      .then((data) => {
        if (active) setCompanies(data.items || []);
      })
      .catch(() => {
        // Non-blocking fallback: directory still works with company ID labels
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

  const loadContacts = useCallback(async () => {
    setLoading(true);
    setErrorState(null);
    try {
      const query = {
        search,
        limit: PAGE_LIMIT,
        offset,
      };
      if (companyFilter) query.company_id = Number(companyFilter);
      if (statusFilter === 'true') query.is_active = true;
      if (statusFilter === 'false') query.is_active = false;

      const data = await listContacts(query);
      setContacts(data.items || []);
      setTotal(data.total ?? 0);
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to load contacts.'));
    } finally {
      setLoading(false);
    }
  }, [companyFilter, offset, search, statusFilter]);

  useEffect(() => {
    loadContacts();
  }, [loadContacts]);

  const loadHistory = useCallback(async (contactId, nextOffset) => {
    setHistoryLoading(true);
    setHistoryError(null);
    try {
      const data = await listContactTickets(contactId, {
        limit: HISTORY_LIMIT,
        offset: nextOffset,
      });
      setHistoryTickets(data.items || []);
      setHistoryTotal(data.total ?? 0);
    } catch (error) {
      setHistoryError(extractApiError(error, 'Failed to load contact ticket history.'));
    } finally {
      setHistoryLoading(false);
    }
  }, []);

  function openTicketHistory(contact) {
    setHistoryContact(contact);
    setHistoryOffset(0);
    loadHistory(contact.id, 0);
  }

  function handleCompanyFilterChange(nextValue) {
    setCompanyFilter(nextValue);
    setOffset(0);
    const nextParams = new URLSearchParams(searchParams);
    if (nextValue) {
      nextParams.set('company_id', nextValue);
    } else {
      nextParams.delete('company_id');
    }
    setSearchParams(nextParams, { replace: true });
  }

  function startEditing(contact) {
    setErrorState(null);
    setSuccessMessage(null);
    setShowCreateForm(false);
    setEditingContact(contact);
    setEditForm({
      company_id: String(contact.company_id),
      full_name: contact.full_name || '',
      email: contact.email || '',
      phone: contact.phone || '',
      job_title: contact.job_title || '',
      is_active: Boolean(contact.is_active),
    });
  }

  async function handleCreateSubmit(event) {
    event.preventDefault();
    if (!isLeadOrAdmin) return;
    setErrorState(null);
    setSuccessMessage(null);

    if (!createForm.company_id) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Select an active company for this CRM contact.',
      });
      return;
    }

    const trimmedName = createForm.full_name.trim();
    if (trimmedName.length < 2 || trimmedName.length > 150) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Contact full name must be between 2 and 150 characters.',
      });
      return;
    }

    const normalizedEmail = createForm.email.trim().toLowerCase();
    if (!normalizedEmail || !normalizedEmail.includes('@')) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Enter a valid contact email address.',
      });
      return;
    }

    setCreating(true);
    try {
      const created = await createContact(createForm);
      setCreateForm(EMPTY_CREATE_CONTACT);
      setShowCreateForm(false);
      setSuccessMessage(`Contact "${created.full_name}" created.`);
      setOffset(0);
      await loadContacts();
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to create contact.'));
    } finally {
      setCreating(false);
    }
  }

  async function handleEditSubmit(event) {
    event.preventDefault();
    if (!isLeadOrAdmin || !editingContact) return;
    setErrorState(null);
    setSuccessMessage(null);

    const trimmedName = editForm.full_name.trim();
    if (trimmedName.length < 2 || trimmedName.length > 150) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Contact full name must be between 2 and 150 characters.',
      });
      return;
    }

    const normalizedEmail = editForm.email.trim().toLowerCase();
    if (!normalizedEmail || !normalizedEmail.includes('@')) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Enter a valid contact email address.',
      });
      return;
    }

    const patchPayload = buildContactPatchPayload(editingContact, editForm);
    if (Object.keys(patchPayload).length === 0) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Change at least one field before saving.',
      });
      return;
    }

    setSavingEdit(true);
    try {
      const updated = await updateContact(editingContact.id, patchPayload);
      setContacts((prev) => prev.map((c) => (c.id === updated.id ? updated : c)));
      if (historyContact?.id === updated.id) {
        setHistoryContact(updated);
      }
      setEditingContact(null);
      setSuccessMessage(`Contact "${updated.full_name}" updated.`);
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to update contact.'));
    } finally {
      setSavingEdit(false);
    }
  }

  async function handleToggleActive(contact) {
    if (!isLeadOrAdmin) return;
    setErrorState(null);
    setSuccessMessage(null);
    setTogglingId(contact.id);
    try {
      const updated = await updateContact(contact.id, { is_active: !contact.is_active });
      setContacts((prev) => prev.map((c) => (c.id === updated.id ? updated : c)));
      setSuccessMessage(
        `Contact "${updated.full_name}" ${updated.is_active ? 'reactivated' : 'deactivated'}.`,
      );
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to update contact status.'));
    } finally {
      setTogglingId(null);
    }
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">CRM Contacts</h1>
          <p className="text-sm text-slate-500">
            {isLeadOrAdmin
              ? 'Manage customer contacts and inspect chronological contact ticket history.'
              : 'Read-only CRM contact directory and contact ticket summaries.'}
          </p>
        </div>

        {isLeadOrAdmin && (
          <button
            type="button"
            onClick={() => {
              setErrorState(null);
              setSuccessMessage(null);
              setEditingContact(null);
              setShowCreateForm((prev) => !prev);
            }}
            className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700"
          >
            {showCreateForm ? 'Close Form' : 'New Contact'}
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

      {isLeadOrAdmin && showCreateForm && (
        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <h2 className="text-base font-semibold text-slate-900">Create CRM Contact</h2>
          {activeCompanies.length === 0 ? (
            <p className="mt-2 text-sm text-amber-800">
              An active company is required before creating a CRM contact.
            </p>
          ) : (
            <form onSubmit={handleCreateSubmit} noValidate className="mt-4 space-y-4">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div>
                  <label htmlFor="create-contact-company" className="block text-xs font-medium text-slate-700">
                    Active Company
                  </label>
                  <select
                    id="create-contact-company"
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
                  <label htmlFor="create-contact-name" className="block text-xs font-medium text-slate-700">
                    Full Name
                  </label>
                  <input
                    id="create-contact-name"
                    type="text"
                    required
                    value={createForm.full_name}
                    onChange={(e) => setCreateForm((p) => ({ ...p, full_name: e.target.value }))}
                    placeholder="Jordan Lee"
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                  />
                </div>
                <div>
                  <label htmlFor="create-contact-email" className="block text-xs font-medium text-slate-700">
                    Email
                  </label>
                  <input
                    id="create-contact-email"
                    type="email"
                    required
                    value={createForm.email}
                    onChange={(e) => setCreateForm((p) => ({ ...p, email: e.target.value }))}
                    placeholder="jordan@acme.com"
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                  />
                </div>
                <div>
                  <label htmlFor="create-contact-phone" className="block text-xs font-medium text-slate-700">
                    Phone (optional)
                  </label>
                  <input
                    id="create-contact-phone"
                    type="text"
                    value={createForm.phone}
                    onChange={(e) => setCreateForm((p) => ({ ...p, phone: e.target.value }))}
                    placeholder="+1-555-0199"
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                  />
                </div>
                <div>
                  <label htmlFor="create-contact-title" className="block text-xs font-medium text-slate-700">
                    Job Title (optional)
                  </label>
                  <input
                    id="create-contact-title"
                    type="text"
                    value={createForm.job_title}
                    onChange={(e) => setCreateForm((p) => ({ ...p, job_title: e.target.value }))}
                    placeholder="Billing Operations Lead"
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                  />
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3">
                <label className="inline-flex items-center gap-2 text-sm text-slate-700">
                  <input
                    type="checkbox"
                    checked={createForm.is_active}
                    onChange={(e) => setCreateForm((p) => ({ ...p, is_active: e.target.checked }))}
                    className="h-4 w-4 rounded border-slate-300 text-brand-600"
                  />
                  <span>Active contact</span>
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
                    {creating ? 'Creating...' : 'Create Contact'}
                  </button>
                </div>
              </div>
            </form>
          )}
        </section>
      )}

      {isLeadOrAdmin && editingContact && (
        <section className="rounded-xl border border-brand-200 bg-white p-5 shadow-sm">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-slate-900">
              Edit Contact: {editingContact.full_name}
            </h2>
            <button
              type="button"
              onClick={() => setEditingContact(null)}
              className="text-xs font-medium text-slate-500 hover:text-slate-800"
            >
              Close
            </button>
          </div>
          <p className="mt-1 text-xs text-slate-500">
            Company assignment is immutable. Updating a CRM contact does not modify any linked
            Customer portal login email, password, or account active status.
          </p>
          <form onSubmit={handleEditSubmit} noValidate className="mt-4 space-y-4">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="edit-contact-company" className="block text-xs font-medium text-slate-700">
                  Company (immutable)
                </label>
                <input
                  id="edit-contact-company"
                  type="text"
                  disabled
                  readOnly
                  value={
                    companyNameById[editingContact.company_id] ||
                    `Company #${editingContact.company_id}`
                  }
                  className="mt-1 block w-full cursor-not-allowed rounded-lg border border-slate-200 bg-slate-100 px-3 py-1.5 text-sm text-slate-600"
                />
              </div>
              <div>
                <label htmlFor="edit-contact-name" className="block text-xs font-medium text-slate-700">
                  Full Name
                </label>
                <input
                  id="edit-contact-name"
                  type="text"
                  required
                  value={editForm.full_name}
                  onChange={(e) => setEditForm((p) => ({ ...p, full_name: e.target.value }))}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                />
              </div>
              <div>
                <label htmlFor="edit-contact-email" className="block text-xs font-medium text-slate-700">
                  CRM Email
                </label>
                <input
                  id="edit-contact-email"
                  type="email"
                  required
                  value={editForm.email}
                  onChange={(e) => setEditForm((p) => ({ ...p, email: e.target.value }))}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                />
              </div>
              <div>
                <label htmlFor="edit-contact-phone" className="block text-xs font-medium text-slate-700">
                  Phone
                </label>
                <input
                  id="edit-contact-phone"
                  type="text"
                  value={editForm.phone}
                  onChange={(e) => setEditForm((p) => ({ ...p, phone: e.target.value }))}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                />
              </div>
              <div>
                <label htmlFor="edit-contact-title" className="block text-xs font-medium text-slate-700">
                  Job Title
                </label>
                <input
                  id="edit-contact-title"
                  type="text"
                  value={editForm.job_title}
                  onChange={(e) => setEditForm((p) => ({ ...p, job_title: e.target.value }))}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                />
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3">
              <label className="inline-flex items-center gap-2 text-sm text-slate-700">
                <input
                  type="checkbox"
                  checked={editForm.is_active}
                  onChange={(e) => setEditForm((p) => ({ ...p, is_active: e.target.checked }))}
                  className="h-4 w-4 rounded border-slate-300 text-brand-600"
                />
                <span>Active contact</span>
              </label>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => setEditingContact(null)}
                  className="rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={savingEdit}
                  className="rounded-lg bg-brand-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
                >
                  {savingEdit ? 'Saving...' : 'Save Contact'}
                </button>
              </div>
            </div>
          </form>
        </section>
      )}

      <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-4">
          <div>
            <label htmlFor="contact-search" className="block text-xs font-medium text-slate-600">
              Search Contacts
            </label>
            <input
              id="contact-search"
              type="search"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setOffset(0);
              }}
              placeholder="Name, email, or job title..."
              className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
            />
          </div>

          <div>
            <label htmlFor="contact-company-filter" className="block text-xs font-medium text-slate-600">
              Company
            </label>
            <select
              id="contact-company-filter"
              value={companyFilter}
              onChange={(e) => handleCompanyFilterChange(e.target.value)}
              className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900"
            >
              <option value="">All companies</option>
              {companies.map((co) => (
                <option key={co.id} value={co.id}>
                  {co.name}
                  {co.is_active ? '' : ' (Inactive)'}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="contact-status-filter" className="block text-xs font-medium text-slate-600">
              Active Status
            </label>
            <select
              id="contact-status-filter"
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

          <div className="flex items-end justify-end">
            <button
              type="button"
              onClick={() => {
                setSearch('');
                setStatusFilter('');
                handleCompanyFilterChange('');
              }}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              Reset filters
            </button>
          </div>
        </div>
      </section>

      {loading ? (
        <LoadingSpinner label="Loading contacts..." />
      ) : contacts.length === 0 ? (
        <EmptyState
          title="No contacts found"
          description="No CRM contacts match the active search or company filters."
          action={
            isLeadOrAdmin && activeCompanies.length > 0 ? (
              <button
                type="button"
                onClick={() => setShowCreateForm(true)}
                className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700"
              >
                Create Contact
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
                  <th className="px-4 py-3">Contact</th>
                  <th className="px-4 py-3">Company</th>
                  <th className="px-4 py-3">Portal Link</th>
                  <th className="px-4 py-3">Status</th>
                  <th className="px-4 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {contacts.map((contact) => (
                  <tr key={contact.id} className="hover:bg-slate-50/70">
                    <td className="px-4 py-3">
                      <p className="font-medium text-slate-900">{contact.full_name}</p>
                      <p className="text-xs text-slate-500">
                        {contact.email}
                        {contact.job_title ? ` · ${contact.job_title}` : ''}
                        {contact.phone ? ` · ${contact.phone}` : ''}
                      </p>
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-700">
                      {companyNameById[contact.company_id] || `Company #${contact.company_id}`}
                    </td>
                    <td className="px-4 py-3 text-xs">
                      {contact.user_id ? (
                        <span className="inline-flex items-center rounded-md bg-sky-50 px-2 py-0.5 font-medium text-sky-700 ring-1 ring-inset ring-sky-200">
                          Linked User #{contact.user_id}
                        </span>
                      ) : (
                        <span className="text-slate-500">CRM only</span>
                      )}
                    </td>
                    <td className="px-4 py-3">
                      <span
                        className={`inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${
                          contact.is_active
                            ? 'bg-emerald-50 text-emerald-700 ring-emerald-200'
                            : 'bg-slate-100 text-slate-600 ring-slate-200'
                        }`}
                      >
                        {contact.is_active ? 'Active' : 'Inactive'}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-right">
                      <div className="inline-flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => openTicketHistory(contact)}
                          className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                        >
                          Ticket History
                        </button>
                        {isLeadOrAdmin && (
                          <>
                            <button
                              type="button"
                              onClick={() => startEditing(contact)}
                              className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                            >
                              Edit
                            </button>
                            <button
                              type="button"
                              disabled={togglingId === contact.id}
                              onClick={() => handleToggleActive(contact)}
                              className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                            >
                              {contact.is_active ? 'Deactivate' : 'Reactivate'}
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
            {contacts.map((contact) => (
              <li key={contact.id} className="space-y-2 p-4">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <p className="font-medium text-slate-900">{contact.full_name}</p>
                    <p className="text-xs text-slate-500">{contact.email}</p>
                    <p className="text-xs text-slate-500">
                      {companyNameById[contact.company_id] || `Company #${contact.company_id}`}
                    </p>
                  </div>
                  <span
                    className={`inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${
                      contact.is_active
                        ? 'bg-emerald-50 text-emerald-700 ring-emerald-200'
                        : 'bg-slate-100 text-slate-600 ring-slate-200'
                    }`}
                  >
                    {contact.is_active ? 'Active' : 'Inactive'}
                  </span>
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() => openTicketHistory(contact)}
                    className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700"
                  >
                    Ticket History
                  </button>
                  {isLeadOrAdmin && (
                    <>
                      <button
                        type="button"
                        onClick={() => startEditing(contact)}
                        className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700"
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        disabled={togglingId === contact.id}
                        onClick={() => handleToggleActive(contact)}
                        className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700"
                      >
                        {contact.is_active ? 'Deactivate' : 'Reactivate'}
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

      {historyContact && (
        <section
          aria-labelledby="contact-history-heading"
          className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm"
        >
          <div className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-100 pb-3">
            <div>
              <h2 id="contact-history-heading" className="text-base font-semibold text-slate-900">
                Ticket History · {historyContact.full_name}
              </h2>
              <p className="text-xs text-slate-500">
                {companyNameById[historyContact.company_id] ||
                  `Company #${historyContact.company_id}`}
                {' · '}
                {historyContact.email}
              </p>
              {isAgent && (
                <p className="mt-1 text-xs text-amber-800">
                  Note: Support Agents can view contact ticket summaries here, while full ticket
                  details remain restricted to assigned tickets.
                </p>
              )}
            </div>
            <button
              type="button"
              onClick={() => setHistoryContact(null)}
              className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              Close History
            </button>
          </div>

          {historyError && (
            <div className="mt-3">
              <ErrorBanner
                code={historyError.code}
                message={historyError.message}
                onDismiss={() => setHistoryError(null)}
              />
            </div>
          )}

          {historyLoading ? (
            <LoadingSpinner label="Loading contact tickets..." />
          ) : historyTickets.length === 0 ? (
            <div className="mt-3">
              <EmptyState
                title="No tickets found"
                description="This contact has no associated support tickets yet."
              />
            </div>
          ) : (
            <div className="mt-3 overflow-hidden rounded-lg border border-slate-200">
              <ul className="divide-y divide-slate-100">
                {historyTickets.map((ticket) => (
                  <li
                    key={ticket.id}
                    className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-sm"
                  >
                    <div className="min-w-0 flex-1">
                      <Link
                        to={`/tickets/${ticket.id}`}
                        className="font-medium text-slate-900 hover:text-brand-700"
                      >
                        #{ticket.id} · {ticket.title}
                      </Link>
                      <p className="mt-0.5 text-xs text-slate-500">
                        {ticket.category} · Assignee:{' '}
                        {ticket.assigned_to_user?.full_name || 'Unassigned'} · Updated{' '}
                        {formatDate(ticket.updated_at)}
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <StatusBadge status={ticket.status} />
                      <PriorityBadge priority={ticket.priority} />
                    </div>
                  </li>
                ))}
              </ul>
              <Pagination
                total={historyTotal}
                limit={HISTORY_LIMIT}
                offset={historyOffset}
                onPageChange={(nextOffset) => {
                  setHistoryOffset(nextOffset);
                  loadHistory(historyContact.id, nextOffset);
                }}
              />
            </div>
          )}
        </section>
      )}
    </div>
  );
}
