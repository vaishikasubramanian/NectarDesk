import { useCallback, useEffect, useState } from 'react';
import { extractApiError } from '../../api/client';
import {
  createStaffUser,
  listUsers,
  updateAgentAvailability,
  updateUser,
} from '../../api/users';
import { EmptyState } from '../../components/common/EmptyState';
import { ErrorBanner } from '../../components/common/ErrorBanner';
import { LoadingSpinner } from '../../components/common/LoadingSpinner';
import { Pagination } from '../../components/common/Pagination';
import { RoleBadge } from '../../components/common/RoleBadge';
import { ALL_ROLES, USER_ROLES } from '../../constants/roles';
import { useAuth } from '../../context/AuthContext';

const PAGE_LIMIT = 20;

const INTERNAL_STAFF_ROLES = Object.freeze([
  USER_ROLES.SUPPORT_AGENT,
  USER_ROLES.TEAM_LEAD,
  USER_ROLES.ADMIN,
]);

const EMPTY_CREATE_USER = {
  full_name: '',
  email: '',
  password: '',
  role: USER_ROLES.SUPPORT_AGENT,
  is_active: true,
  is_available_for_assignment: false,
};

function formatDate(isoString) {
  if (!isoString) return '—';
  const date = new Date(isoString);
  return Number.isNaN(date.getTime()) ? isoString : date.toLocaleString();
}

function buildUserPatchPayload(original, draft) {
  const patch = {};
  const trimmedName = draft.full_name.trim();
  if (trimmedName !== original.full_name) {
    patch.full_name = trimmedName;
  }
  if (draft.role !== original.role) {
    patch.role = draft.role;
  }
  if (Boolean(draft.is_active) !== Boolean(original.is_active)) {
    patch.is_active = Boolean(draft.is_active);
  }
  if (draft.role === USER_ROLES.SUPPORT_AGENT) {
    if (
      Boolean(draft.is_available_for_assignment) !==
      Boolean(original.is_available_for_assignment)
    ) {
      patch.is_available_for_assignment = Boolean(draft.is_available_for_assignment);
    }
  }
  return patch;
}

export function UsersPage() {
  const { user: currentUser } = useAuth();

  const [search, setSearch] = useState('');
  const [roleFilter, setRoleFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [availabilityFilter, setAvailabilityFilter] = useState('');
  const [offset, setOffset] = useState(0);

  const [users, setUsers] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [errorState, setErrorState] = useState(null);
  const [successMessage, setSuccessMessage] = useState(null);

  // Create internal staff form
  const [showCreateForm, setShowCreateForm] = useState(false);
  const [createForm, setCreateForm] = useState(EMPTY_CREATE_USER);
  const [creating, setCreating] = useState(false);

  // Edit user form
  const [editingUser, setEditingUser] = useState(null);
  const [editForm, setEditForm] = useState({
    full_name: '',
    role: USER_ROLES.SUPPORT_AGENT,
    is_active: true,
    is_available_for_assignment: false,
  });
  const [savingEdit, setSavingEdit] = useState(false);
  const [togglingAvailabilityId, setTogglingAvailabilityId] = useState(null);

  const loadUsers = useCallback(async () => {
    setLoading(true);
    setErrorState(null);
    try {
      const query = {
        search,
        limit: PAGE_LIMIT,
        offset,
      };
      if (roleFilter) query.role = roleFilter;
      if (statusFilter === 'true') query.is_active = true;
      if (statusFilter === 'false') query.is_active = false;
      if (availabilityFilter === 'true') query.is_available_for_assignment = true;
      if (availabilityFilter === 'false') query.is_available_for_assignment = false;

      const data = await listUsers(query);
      setUsers(data.items || []);
      setTotal(data.total ?? 0);
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to load user directory.'));
    } finally {
      setLoading(false);
    }
  }, [availabilityFilter, offset, roleFilter, search, statusFilter]);

  useEffect(() => {
    loadUsers();
  }, [loadUsers]);

  function startEditing(target) {
    setErrorState(null);
    setSuccessMessage(null);
    setShowCreateForm(false);
    setEditingUser(target);
    setEditForm({
      full_name: target.full_name || '',
      role: target.role,
      is_active: Boolean(target.is_active),
      is_available_for_assignment: Boolean(target.is_available_for_assignment),
    });
  }

  async function handleCreateSubmit(event) {
    event.preventDefault();
    setErrorState(null);
    setSuccessMessage(null);

    const trimmedName = createForm.full_name.trim();
    if (trimmedName.length < 2 || trimmedName.length > 150) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Full name must be between 2 and 150 characters.',
      });
      return;
    }

    const normalizedEmail = createForm.email.trim().toLowerCase();
    if (!normalizedEmail || !normalizedEmail.includes('@')) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Enter a valid email address.',
      });
      return;
    }

    if (
      createForm.password.length < 8 ||
      createForm.password.length > 128 ||
      !createForm.password.trim()
    ) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Password must be 8–128 characters and cannot be whitespace only.',
      });
      return;
    }

    if (!INTERNAL_STAFF_ROLES.includes(createForm.role)) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Admin user creation is restricted to internal staff roles.',
      });
      return;
    }

    setCreating(true);
    try {
      const created = await createStaffUser(createForm);
      setCreateForm(EMPTY_CREATE_USER);
      setShowCreateForm(false);
      setSuccessMessage(`Staff account "${created.full_name}" (${created.role}) created.`);
      setOffset(0);
      await loadUsers();
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to create staff account.'));
    } finally {
      setCreating(false);
    }
  }

  async function handleEditSubmit(event) {
    event.preventDefault();
    if (!editingUser) return;
    setErrorState(null);
    setSuccessMessage(null);

    const trimmedName = editForm.full_name.trim();
    if (trimmedName.length < 2 || trimmedName.length > 150) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Full name must be between 2 and 150 characters.',
      });
      return;
    }

    const patchPayload = buildUserPatchPayload(editingUser, editForm);
    if (Object.keys(patchPayload).length === 0) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Change at least one user field before saving.',
      });
      return;
    }

    setSavingEdit(true);
    try {
      const updated = await updateUser(editingUser.id, patchPayload);
      setUsers((prev) => prev.map((u) => (u.id === updated.id ? updated : u)));
      setEditingUser(null);
      setSuccessMessage(`User "${updated.full_name}" updated.`);
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to update user.'));
    } finally {
      setSavingEdit(false);
    }
  }

  async function handleToggleAvailability(target) {
    setErrorState(null);
    setSuccessMessage(null);
    setTogglingAvailabilityId(target.id);
    try {
      const updated = await updateAgentAvailability(
        target.id,
        !target.is_available_for_assignment,
      );
      setUsers((prev) => prev.map((u) => (u.id === updated.id ? updated : u)));
      setSuccessMessage(
        `${updated.full_name} is now ${
          updated.is_available_for_assignment
            ? 'available for round-robin assignment'
            : 'paused from round-robin assignment'
        }.`,
      );
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to update Support Agent availability.'));
    } finally {
      setTogglingAvailabilityId(null);
    }
  }

  const editingIsSelf = editingUser && currentUser && editingUser.id === currentUser.id;
  const editingIsCustomer = editingUser?.role === USER_ROLES.CUSTOMER;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">User Management</h1>
          <p className="text-sm text-slate-500">
            Admin directory for internal support staff, role controls, and round-robin
            availability.
          </p>
        </div>

        <button
          type="button"
          onClick={() => {
            setErrorState(null);
            setSuccessMessage(null);
            setEditingUser(null);
            setShowCreateForm((prev) => !prev);
          }}
          className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700"
        >
          {showCreateForm ? 'Close Form' : 'New Staff User'}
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

      {showCreateForm && (
        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <h2 className="text-base font-semibold text-slate-900">Create Internal Staff Account</h2>
          <p className="mt-1 text-xs text-slate-500">
            Only Support Agent, Team Lead, and Admin accounts can be created here. Customer
            accounts register through Company Invitations. Support Agent round-robin availability
            defaults to disabled (<code>false</code>).
          </p>

          <form onSubmit={handleCreateSubmit} noValidate className="mt-4 space-y-4">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="create-user-name" className="block text-xs font-medium text-slate-700">
                  Full Name
                </label>
                <input
                  id="create-user-name"
                  type="text"
                  required
                  value={createForm.full_name}
                  onChange={(e) => setCreateForm((p) => ({ ...p, full_name: e.target.value }))}
                  placeholder="Alex Support"
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                />
              </div>
              <div>
                <label htmlFor="create-user-email" className="block text-xs font-medium text-slate-700">
                  Email
                </label>
                <input
                  id="create-user-email"
                  type="email"
                  required
                  value={createForm.email}
                  onChange={(e) => setCreateForm((p) => ({ ...p, email: e.target.value }))}
                  placeholder="alex@nectardesk.com"
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                />
              </div>
              <div>
                <label htmlFor="create-user-password" className="block text-xs font-medium text-slate-700">
                  Temporary Password
                </label>
                <input
                  id="create-user-password"
                  type="password"
                  required
                  value={createForm.password}
                  onChange={(e) => setCreateForm((p) => ({ ...p, password: e.target.value }))}
                  placeholder="Minimum 8 characters"
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                />
              </div>
              <div>
                <label htmlFor="create-user-role" className="block text-xs font-medium text-slate-700">
                  Staff Role
                </label>
                <select
                  id="create-user-role"
                  value={createForm.role}
                  onChange={(e) => {
                    const nextRole = e.target.value;
                    setCreateForm((p) => ({
                      ...p,
                      role: nextRole,
                      is_available_for_assignment:
                        nextRole === USER_ROLES.SUPPORT_AGENT ? p.is_available_for_assignment : false,
                    }));
                  }}
                  className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900"
                >
                  {INTERNAL_STAFF_ROLES.map((r) => (
                    <option key={r} value={r}>
                      {r}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-4">
              <div className="flex flex-wrap items-center gap-4">
                <label className="inline-flex items-center gap-2 text-sm text-slate-700">
                  <input
                    type="checkbox"
                    checked={createForm.is_active}
                    onChange={(e) => setCreateForm((p) => ({ ...p, is_active: e.target.checked }))}
                    className="h-4 w-4 rounded border-slate-300 text-brand-600"
                  />
                  <span>Active account</span>
                </label>

                {createForm.role === USER_ROLES.SUPPORT_AGENT && (
                  <label className="inline-flex items-center gap-2 text-sm text-slate-700">
                    <input
                      type="checkbox"
                      checked={createForm.is_available_for_assignment}
                      onChange={(e) =>
                        setCreateForm((p) => ({
                          ...p,
                          is_available_for_assignment: e.target.checked,
                        }))
                      }
                      className="h-4 w-4 rounded border-slate-300 text-brand-600"
                    />
                    <span>Available for round-robin assignment</span>
                  </label>
                )}
              </div>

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
                  {creating ? 'Creating...' : 'Create Staff User'}
                </button>
              </div>
            </div>
          </form>
        </section>
      )}

      {editingUser && (
        <section className="rounded-xl border border-brand-200 bg-white p-5 shadow-sm">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-slate-900">
              Edit User: {editingUser.full_name}
            </h2>
            <button
              type="button"
              onClick={() => setEditingUser(null)}
              className="text-xs font-medium text-slate-500 hover:text-slate-800"
            >
              Close
            </button>
          </div>

          {editingIsSelf && (
            <p className="mt-1 text-xs text-amber-800">
              Self-protection active: Administrators cannot demote or deactivate their own account.
            </p>
          )}
          {editingIsCustomer && (
            <p className="mt-1 text-xs text-slate-500">
              Customer accounts cannot be converted to internal staff roles.
            </p>
          )}

          <form onSubmit={handleEditSubmit} noValidate className="mt-4 space-y-4">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="edit-user-name" className="block text-xs font-medium text-slate-700">
                  Full Name
                </label>
                <input
                  id="edit-user-name"
                  type="text"
                  required
                  value={editForm.full_name}
                  onChange={(e) => setEditForm((p) => ({ ...p, full_name: e.target.value }))}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                />
              </div>

              <div>
                <label htmlFor="edit-user-role" className="block text-xs font-medium text-slate-700">
                  Role
                </label>
                <select
                  id="edit-user-role"
                  disabled={editingIsCustomer || editingIsSelf}
                  value={editForm.role}
                  onChange={(e) => {
                    const nextRole = e.target.value;
                    setEditForm((p) => ({
                      ...p,
                      role: nextRole,
                      is_available_for_assignment:
                        nextRole === USER_ROLES.SUPPORT_AGENT ? p.is_available_for_assignment : false,
                    }));
                  }}
                  className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 disabled:cursor-not-allowed disabled:bg-slate-100"
                >
                  {editingIsCustomer ? (
                    <option value={USER_ROLES.CUSTOMER}>{USER_ROLES.CUSTOMER}</option>
                  ) : (
                    INTERNAL_STAFF_ROLES.map((r) => (
                      <option key={r} value={r}>
                        {r}
                      </option>
                    ))
                  )}
                </select>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-4">
              <div className="flex flex-wrap items-center gap-4">
                <label className="inline-flex items-center gap-2 text-sm text-slate-700">
                  <input
                    type="checkbox"
                    disabled={editingIsSelf}
                    checked={editForm.is_active}
                    onChange={(e) => setEditForm((p) => ({ ...p, is_active: e.target.checked }))}
                    className="h-4 w-4 rounded border-slate-300 text-brand-600 disabled:cursor-not-allowed"
                  />
                  <span>Active account</span>
                </label>

                {editForm.role === USER_ROLES.SUPPORT_AGENT && (
                  <label className="inline-flex items-center gap-2 text-sm text-slate-700">
                    <input
                      type="checkbox"
                      checked={editForm.is_available_for_assignment}
                      onChange={(e) =>
                        setEditForm((p) => ({
                          ...p,
                          is_available_for_assignment: e.target.checked,
                        }))
                      }
                      className="h-4 w-4 rounded border-slate-300 text-brand-600"
                    />
                    <span>Available for round-robin assignment</span>
                  </label>
                )}
              </div>

              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => setEditingUser(null)}
                  className="rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={savingEdit}
                  className="rounded-lg bg-brand-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
                >
                  {savingEdit ? 'Saving...' : 'Save User'}
                </button>
              </div>
            </div>
          </form>
        </section>
      )}

      <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <div>
            <label htmlFor="user-search" className="block text-xs font-medium text-slate-600">
              Search Users
            </label>
            <input
              id="user-search"
              type="search"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setOffset(0);
              }}
              placeholder="Name or email..."
              className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
            />
          </div>

          <div>
            <label htmlFor="user-role-filter" className="block text-xs font-medium text-slate-600">
              Role
            </label>
            <select
              id="user-role-filter"
              value={roleFilter}
              onChange={(e) => {
                setRoleFilter(e.target.value);
                setOffset(0);
              }}
              className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900"
            >
              <option value="">All roles</option>
              {ALL_ROLES.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="user-status-filter" className="block text-xs font-medium text-slate-600">
              Active Status
            </label>
            <select
              id="user-status-filter"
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

          <div>
            <label htmlFor="user-availability-filter" className="block text-xs font-medium text-slate-600">
              Agent Availability
            </label>
            <select
              id="user-availability-filter"
              value={availabilityFilter}
              onChange={(e) => {
                setAvailabilityFilter(e.target.value);
                setOffset(0);
              }}
              className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900"
            >
              <option value="">All availability states</option>
              <option value="true">Available for assignment</option>
              <option value="false">Unavailable</option>
            </select>
          </div>

          <div className="flex items-end justify-end">
            <button
              type="button"
              onClick={() => {
                setSearch('');
                setRoleFilter('');
                setStatusFilter('');
                setAvailabilityFilter('');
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
        <LoadingSpinner label="Loading user directory..." />
      ) : users.length === 0 ? (
        <EmptyState
          title="No users found"
          description="No user accounts match the active search or filter criteria."
        />
      ) : (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
          <div className="hidden overflow-x-auto md:block">
            <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
              <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wide text-slate-600">
                <tr>
                  <th className="px-4 py-3">User</th>
                  <th className="px-4 py-3">Role</th>
                  <th className="px-4 py-3">Status</th>
                  <th className="px-4 py-3">Round-Robin</th>
                  <th className="px-4 py-3">Created</th>
                  <th className="px-4 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {users.map((item) => {
                  const isSelf = currentUser && item.id === currentUser.id;
                  const isAgent = item.role === USER_ROLES.SUPPORT_AGENT;
                  return (
                    <tr key={item.id} className="hover:bg-slate-50/70">
                      <td className="px-4 py-3">
                        <p className="font-medium text-slate-900">
                          {item.full_name}
                          {isSelf ? ' (You)' : ''}
                        </p>
                        <p className="text-xs text-slate-500">
                          {item.email}
                          {item.company_id ? ` · Company #${item.company_id}` : ''}
                        </p>
                      </td>
                      <td className="px-4 py-3">
                        <RoleBadge role={item.role} />
                      </td>
                      <td className="px-4 py-3">
                        <span
                          className={`inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${
                            item.is_active
                              ? 'bg-emerald-50 text-emerald-700 ring-emerald-200'
                              : 'bg-slate-100 text-slate-600 ring-slate-200'
                          }`}
                        >
                          {item.is_active ? 'Active' : 'Inactive'}
                        </span>
                      </td>
                      <td className="px-4 py-3 text-xs">
                        {isAgent ? (
                          <span
                            className={`inline-flex items-center rounded-md px-2 py-0.5 font-medium ring-1 ring-inset ${
                              item.is_available_for_assignment
                                ? 'bg-sky-50 text-sky-700 ring-sky-200'
                                : 'bg-slate-100 text-slate-600 ring-slate-200'
                            }`}
                          >
                            {item.is_available_for_assignment ? 'Available' : 'Unavailable'}
                          </span>
                        ) : (
                          <span className="text-slate-400">N/A</span>
                        )}
                      </td>
                      <td className="px-4 py-3 text-xs text-slate-500">
                        {formatDate(item.created_at)}
                      </td>
                      <td className="px-4 py-3 text-right">
                        <div className="inline-flex items-center gap-2">
                          {isAgent && (
                            <button
                              type="button"
                              disabled={togglingAvailabilityId === item.id}
                              onClick={() => handleToggleAvailability(item)}
                              className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                            >
                              {item.is_available_for_assignment
                                ? 'Pause Availability'
                                : 'Enable Availability'}
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => startEditing(item)}
                            className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                          >
                            Edit
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <ul className="divide-y divide-slate-100 md:hidden">
            {users.map((item) => {
              const isAgent = item.role === USER_ROLES.SUPPORT_AGENT;
              return (
                <li key={item.id} className="space-y-2 p-4">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <p className="font-medium text-slate-900">{item.full_name}</p>
                      <p className="text-xs text-slate-500">{item.email}</p>
                    </div>
                    <RoleBadge role={item.role} />
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {isAgent && (
                      <button
                        type="button"
                        disabled={togglingAvailabilityId === item.id}
                        onClick={() => handleToggleAvailability(item)}
                        className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700"
                      >
                        {item.is_available_for_assignment
                          ? 'Pause Availability'
                          : 'Enable Availability'}
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => startEditing(item)}
                      className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700"
                    >
                      Edit
                    </button>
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
