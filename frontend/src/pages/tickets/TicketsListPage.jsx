import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { extractApiError } from '../../api/client';
import { listCompanies } from '../../api/crm';
import { listTickets } from '../../api/tickets';
import { EmptyState } from '../../components/common/EmptyState';
import { ErrorBanner } from '../../components/common/ErrorBanner';
import { LoadingSpinner } from '../../components/common/LoadingSpinner';
import { Pagination } from '../../components/common/Pagination';
import {
  PriorityBadge,
  SlaTimerBadge,
  StatusBadge,
} from '../../components/tickets/TicketBadges';
import { TICKET_CREATOR_ROLES, USER_ROLES } from '../../constants/roles';
import {
  TICKET_CATEGORIES,
  TICKET_PRIORITIES,
  TICKET_STATUSES,
} from '../../constants/tickets';
import { useAuth } from '../../context/AuthContext';

const PAGE_LIMIT = 20;

const INITIAL_FILTERS = {
  search: '',
  status: '',
  priority: '',
  category: '',
  sla_breached: '',
  is_urgent_or_angry: false,
  unassigned_only: false,
  company_id: '',
  offset: 0,
};

function formatDate(isoString) {
  if (!isoString) return '—';
  const date = new Date(isoString);
  return Number.isNaN(date.getTime()) ? isoString : date.toLocaleString();
}

export function TicketsListPage() {
  const { user } = useAuth();
  const role = user?.role;
  const isCustomer = role === USER_ROLES.CUSTOMER;
  const isLeadOrAdmin = role === USER_ROLES.TEAM_LEAD || role === USER_ROLES.ADMIN;
  const canCreateTicket = TICKET_CREATOR_ROLES.includes(role);

  const [filters, setFilters] = useState(INITIAL_FILTERS);
  const [companies, setCompanies] = useState([]);
  const [tickets, setTickets] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [errorState, setErrorState] = useState(null);

  useEffect(() => {
    let active = true;
    if (!isLeadOrAdmin) return undefined;
    listCompanies({ limit: 100 })
      .then((data) => {
        if (active) setCompanies(data.items || []);
      })
      .catch(() => {
        // Optional filter dropdown; ignore failure so ticket listing still renders.
      });
    return () => {
      active = false;
    };
  }, [isLeadOrAdmin]);

  const loadTickets = useCallback(async () => {
    if (!role) return;
    setLoading(true);
    setErrorState(null);
    try {
      const query = {
        search: filters.search,
        status: filters.status || undefined,
        priority: filters.priority || undefined,
        category: filters.category || undefined,
        limit: PAGE_LIMIT,
        offset: filters.offset,
      };
      if (!isCustomer) {
        if (filters.sla_breached === 'true') query.sla_breached = true;
        if (filters.sla_breached === 'false') query.sla_breached = false;
        if (filters.is_urgent_or_angry) query.is_urgent_or_angry = true;
      }
      if (isLeadOrAdmin) {
        if (filters.unassigned_only) query.unassigned_only = true;
        if (filters.company_id) query.company_id = Number(filters.company_id);
      }

      const result = await listTickets(query, role);
      setTickets(result.items || []);
      setTotal(result.total ?? 0);
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to load tickets.'));
    } finally {
      setLoading(false);
    }
  }, [filters, isCustomer, isLeadOrAdmin, role]);

  useEffect(() => {
    loadTickets();
  }, [loadTickets]);

  function updateFilter(patch) {
    setFilters((prev) => ({
      ...prev,
      ...patch,
      offset: 0,
    }));
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">
            {isCustomer
              ? 'My Company Tickets'
              : role === USER_ROLES.SUPPORT_AGENT
                ? 'My Assigned Tickets'
                : 'Support Ticket Queue'}
          </h1>
          <p className="text-sm text-slate-500">
            {isCustomer
              ? 'Track active and resolved requests for your organization.'
              : 'Filter, inspect SLA states, and manage active support tickets.'}
          </p>
        </div>

        {canCreateTicket && (
          <Link
            to="/tickets/new"
            className="inline-flex items-center rounded-lg bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700"
          >
            New Ticket
          </Link>
        )}
      </div>

      <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <label htmlFor="ticket-search" className="block text-xs font-medium text-slate-600">
              Search
            </label>
            <input
              id="ticket-search"
              type="search"
              value={filters.search}
              onChange={(e) => updateFilter({ search: e.target.value })}
              placeholder="Title or description..."
              className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600"
            />
          </div>

          <div>
            <label htmlFor="filter-status" className="block text-xs font-medium text-slate-600">
              Status
            </label>
            <select
              id="filter-status"
              value={filters.status}
              onChange={(e) => updateFilter({ status: e.target.value })}
              className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600"
            >
              <option value="">All statuses</option>
              {TICKET_STATUSES.map((st) => (
                <option key={st} value={st}>
                  {st}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="filter-priority" className="block text-xs font-medium text-slate-600">
              Priority
            </label>
            <select
              id="filter-priority"
              value={filters.priority}
              onChange={(e) => updateFilter({ priority: e.target.value })}
              className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600"
            >
              <option value="">All priorities</option>
              {TICKET_PRIORITIES.map((pr) => (
                <option key={pr} value={pr}>
                  {pr}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="filter-category" className="block text-xs font-medium text-slate-600">
              Category
            </label>
            <select
              id="filter-category"
              value={filters.category}
              onChange={(e) => updateFilter({ category: e.target.value })}
              className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600"
            >
              <option value="">All categories</option>
              {TICKET_CATEGORIES.map((cat) => (
                <option key={cat} value={cat}>
                  {cat}
                </option>
              ))}
            </select>
          </div>

          {!isCustomer && (
            <div>
              <label htmlFor="filter-sla" className="block text-xs font-medium text-slate-600">
                SLA Breach
              </label>
              <select
                id="filter-sla"
                value={filters.sla_breached}
                onChange={(e) => updateFilter({ sla_breached: e.target.value })}
                className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600"
              >
                <option value="">All SLA states</option>
                <option value="true">Breached only</option>
                <option value="false">Not breached</option>
              </select>
            </div>
          )}

          {isLeadOrAdmin && (
            <div>
              <label htmlFor="filter-company" className="block text-xs font-medium text-slate-600">
                Company
              </label>
              <select
                id="filter-company"
                value={filters.company_id}
                onChange={(e) => updateFilter({ company_id: e.target.value })}
                className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600"
              >
                <option value="">All companies</option>
                {companies.map((co) => (
                  <option key={co.id} value={co.id}>
                    {co.name}
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>

        <div className="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-3">
          <div className="flex flex-wrap items-center gap-4">
            {!isCustomer && (
              <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700">
                <input
                  type="checkbox"
                  checked={filters.is_urgent_or_angry}
                  onChange={(e) => updateFilter({ is_urgent_or_angry: e.target.checked })}
                  className="h-4 w-4 rounded border-slate-300 text-brand-600"
                />
                <span>Urgent / Angry only</span>
              </label>
            )}
            {isLeadOrAdmin && (
              <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700">
                <input
                  type="checkbox"
                  checked={filters.unassigned_only}
                  onChange={(e) => updateFilter({ unassigned_only: e.target.checked })}
                  className="h-4 w-4 rounded border-slate-300 text-brand-600"
                />
                <span>Unassigned only</span>
              </label>
            )}
          </div>

          <button
            type="button"
            onClick={() => setFilters(INITIAL_FILTERS)}
            className="text-xs font-medium text-slate-600 hover:text-slate-900"
          >
            Reset filters
          </button>
        </div>
      </section>

      {errorState && (
        <ErrorBanner
          code={errorState.code}
          message={errorState.message}
          onDismiss={() => setErrorState(null)}
        />
      )}

      {loading ? (
        <LoadingSpinner label="Loading tickets..." />
      ) : tickets.length === 0 ? (
        <EmptyState
          title="No tickets match your criteria"
          description={
            canCreateTicket
              ? 'Adjust your filters or submit a new support ticket.'
              : 'No assigned tickets match the active filters.'
          }
          action={
            canCreateTicket ? (
              <Link
                to="/tickets/new"
                className="inline-flex rounded-lg bg-brand-600 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-700"
              >
                Create ticket
              </Link>
            ) : null
          }
        />
      ) : (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
          <div className="hidden overflow-x-auto md:block">
            <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
              <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wide text-slate-600">
                <tr>
                  <th className="px-4 py-3">Ticket</th>
                  <th className="px-4 py-3">Status</th>
                  <th className="px-4 py-3">Priority</th>
                  <th className="px-4 py-3">SLA</th>
                  <th className="px-4 py-3">Assignee</th>
                  <th className="px-4 py-3">Updated</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {tickets.map((ticket) => (
                  <tr key={ticket.id} className="hover:bg-slate-50/70">
                    <td className="px-4 py-3">
                      <Link
                        to={`/tickets/${ticket.id}`}
                        className="font-medium text-slate-900 hover:text-brand-700"
                      >
                        #{ticket.id} · {ticket.title}
                      </Link>
                      <p className="mt-0.5 text-xs text-slate-500">
                        {ticket.category}
                        {!isCustomer && ticket.company?.name ? ` · ${ticket.company.name}` : ''}
                        {!isCustomer ? ` · v${ticket.version}` : ''}
                      </p>
                    </td>
                    <td className="px-4 py-3">
                      <StatusBadge status={ticket.status} />
                    </td>
                    <td className="px-4 py-3">
                      <PriorityBadge priority={ticket.priority} />
                    </td>
                    <td className="px-4 py-3">
                      <SlaTimerBadge ticket={ticket} isStaff={!isCustomer} />
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-700">
                      {ticket.assigned_to_user?.full_name || 'Unassigned'}
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-500">
                      {formatDate(ticket.updated_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <ul className="divide-y divide-slate-100 md:hidden">
            {tickets.map((ticket) => (
              <li key={ticket.id} className="p-4">
                <Link
                  to={`/tickets/${ticket.id}`}
                  className="block font-medium text-slate-900 hover:text-brand-700"
                >
                  #{ticket.id} · {ticket.title}
                </Link>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  <StatusBadge status={ticket.status} />
                  <PriorityBadge priority={ticket.priority} />
                  <SlaTimerBadge ticket={ticket} isStaff={!isCustomer} />
                </div>
                <p className="mt-2 text-xs text-slate-500">
                  {ticket.category} · {ticket.assigned_to_user?.full_name || 'Unassigned'}
                </p>
              </li>
            ))}
          </ul>

          <Pagination
            total={total}
            limit={PAGE_LIMIT}
            offset={filters.offset}
            onPageChange={(nextOffset) =>
              setFilters((prev) => ({ ...prev, offset: nextOffset }))
            }
          />
        </div>
      )}
    </div>
  );
}
