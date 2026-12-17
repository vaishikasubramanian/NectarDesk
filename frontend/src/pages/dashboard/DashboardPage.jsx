import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { fetchDashboard } from '../../api/dashboard';
import { extractApiError } from '../../api/client';
import { EmptyState } from '../../components/common/EmptyState';
import { ErrorBanner } from '../../components/common/ErrorBanner';
import { LoadingSpinner } from '../../components/common/LoadingSpinner';
import { RoleBadge } from '../../components/common/RoleBadge';
import { PriorityBadge, StatusBadge } from '../../components/tickets/TicketBadges';
import { USER_ROLES } from '../../constants/roles';
import { useAuth } from '../../context/AuthContext';

const STATUS_CHART_COLORS = {
  New: '#0284c7',
  Open: '#2563eb',
  'In Progress': '#4f46e5',
  'Waiting on Customer': '#d97706',
  Resolved: '#059669',
  Closed: '#64748b',
};

function formatResolutionMinutes(minutes) {
  if (minutes === null || minutes === undefined || Number.isNaN(Number(minutes))) {
    return 'N/A';
  }
  const rounded = Math.round(Number(minutes));
  if (rounded < 60) {
    return `${rounded}m`;
  }
  const hours = Math.floor(rounded / 60);
  const mins = rounded % 60;
  return mins === 0 ? `${hours}h` : `${hours}h ${mins}m`;
}

function formatCompliance(percent) {
  if (percent === null || percent === undefined || Number.isNaN(Number(percent))) {
    return 'N/A';
  }
  return `${Number(percent).toFixed(1)}%`;
}

function formatDateTime(value) {
  if (!value) return '-';
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return String(value);
  return parsed.toLocaleString();
}

function KpiCard({ label, value, subtitle, tone = 'slate' }) {
  const accentMap = {
    slate: 'border-slate-200 bg-white',
    brand: 'border-brand-200 bg-white',
    emerald: 'border-emerald-200 bg-emerald-50/40',
    amber: 'border-amber-200 bg-amber-50/40',
    red: 'border-red-200 bg-red-50/40',
  };
  return (
    <div className={`rounded-xl border p-4 shadow-sm ${accentMap[tone] || accentMap.slate}`}>
      <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</p>
      <p className="mt-1.5 text-2xl font-semibold text-slate-900">{value}</p>
      {subtitle && <p className="mt-1 text-xs text-slate-500">{subtitle}</p>}
    </div>
  );
}

export function DashboardPage() {
  const { user } = useAuth();
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState(null);

  const loadDashboard = useCallback(async ({ isRefresh = false } = {}) => {
    if (isRefresh) {
      setRefreshing(true);
    } else {
      setLoading(true);
    }
    setError(null);
    try {
      const payload = await fetchDashboard();
      setData(payload);
    } catch (err) {
      setError(extractApiError(err, 'Unable to load dashboard analytics.'));
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    loadDashboard();
  }, [loadDashboard]);

  if (loading) {
    return <LoadingSpinner label="Loading analytics dashboard..." />;
  }

  const isCustomer = data?.role === USER_ROLES.CUSTOMER;
  const isAgent = data?.role === USER_ROLES.SUPPORT_AGENT;
  const isLeadOrAdmin =
    data?.role === USER_ROLES.TEAM_LEAD || data?.role === USER_ROLES.ADMIN;
  const isAdmin = data?.role === USER_ROLES.ADMIN;

  const statusMap = Object.fromEntries(
    (data?.status_counts || []).map((item) => [item.status, item.count]),
  );

  const statusChartData = (data?.status_counts || []).map((item) => ({
    name: item.status,
    count: item.count,
  }));

  const priorityChartData = (data?.priority_counts || []).map((item) => ({
    name: item.priority,
    open: item.open_count,
    total: item.total_count,
  }));

  const agentChartData = (data?.tickets_per_agent || []).map((agent) => ({
    name: agent.full_name,
    open: agent.open_tickets,
    resolved: agent.resolved_tickets,
    breached: agent.breached_tickets,
  }));

  const headerSubtitle = isCustomer
    ? `Company ticket overview for ${data?.company_name || 'your organization'}`
    : isAgent
      ? 'Your assigned ticket workload, SLA compliance, and overdue queue'
      : isAdmin
        ? 'System-wide and company-wide ticket analytics, SLA compliance, and agent capacity'
        : 'Team ticket workload, agent distribution, SLA compliance, and escalations';

  return (
    <div className="space-y-6">
      <section className="flex flex-wrap items-start justify-between gap-4 rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-2xl font-semibold text-slate-900">Analytics Dashboard</h1>
            {user?.role && <RoleBadge role={user.role} />}
          </div>
          <p className="text-sm text-slate-600">{headerSubtitle}</p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => loadDashboard({ isRefresh: true })}
            disabled={refreshing}
            className="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60"
          >
            {refreshing ? 'Refreshing...' : 'Refresh'}
          </button>
          <Link
            to="/tickets"
            className="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            View Tickets
          </Link>
          {isCustomer && (
            <Link
              to="/tickets/new"
              className="rounded-lg bg-brand-600 px-3.5 py-2 text-sm font-medium text-white hover:bg-brand-700"
            >
              New Ticket
            </Link>
          )}
        </div>
      </section>

      <ErrorBanner
        message={error?.message}
        code={error?.code}
        onDismiss={() => setError(null)}
      />

      {data && (
        <>
          {/* Role-Specific KPI Summary Cards */}
          {isCustomer && (
            <section
              aria-label="Customer Ticket Summary"
              className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5"
            >
              <KpiCard label="Total Submitted" value={data.total_tickets} tone="brand" />
              <KpiCard
                label="New & Open"
                value={(statusMap.New || 0) + (statusMap.Open || 0)}
                subtitle={`${statusMap.New || 0} New · ${statusMap.Open || 0} Open`}
              />
              <KpiCard
                label="In Progress"
                value={statusMap['In Progress'] || 0}
              />
              <KpiCard
                label="Waiting on You"
                value={statusMap['Waiting on Customer'] || 0}
                tone="amber"
              />
              <KpiCard
                label="Resolved & Closed"
                value={(statusMap.Resolved || 0) + (statusMap.Closed || 0)}
                subtitle={`${statusMap.Resolved || 0} Resolved · ${statusMap.Closed || 0} Closed`}
                tone="emerald"
              />
            </section>
          )}

          {isAgent && (
            <section
              aria-label="Agent Workload Summary"
              className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5"
            >
              <KpiCard
                label="Assigned Tickets"
                value={data.total_tickets}
                subtitle={`${data.open_tickets} currently open`}
                tone="brand"
              />
              <KpiCard
                label="Overdue Open"
                value={data.overdue_tickets}
                subtitle={`${data.breached_tickets} SLA breached total`}
                tone={data.overdue_tickets > 0 ? 'red' : 'slate'}
              />
              <KpiCard
                label="Waiting on Customer"
                value={data.waiting_on_customer_tickets}
                subtitle="SLA timer paused"
                tone="amber"
              />
              <KpiCard
                label="SLA Compliance"
                value={formatCompliance(data.sla_compliance_percent)}
                subtitle={
                  data.sla_evaluated_tickets > 0
                    ? `${data.sla_compliant_tickets} of ${data.sla_evaluated_tickets} within SLA`
                    : 'No evaluated tickets yet'
                }
                tone="emerald"
              />
              <KpiCard
                label="Avg Resolution Time"
                value={formatResolutionMinutes(data.avg_resolution_minutes)}
                subtitle={`${data.urgent_or_angry_open_tickets} urgent/angry open`}
              />
            </section>
          )}

          {isLeadOrAdmin && (
            <section
              aria-label="Support Operations KPIs"
              className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5"
            >
              <KpiCard
                label="Total Tickets"
                value={data.total_tickets}
                subtitle={`${data.open_tickets} open · ${data.unassigned_tickets} unassigned`}
                tone="brand"
              />
              <KpiCard
                label="Overdue Open"
                value={data.overdue_tickets}
                subtitle={`${data.urgent_or_angry_open_tickets} urgent/angry open`}
                tone={data.overdue_tickets > 0 ? 'amber' : 'slate'}
              />
              <KpiCard
                label="SLA Breaches"
                value={data.breached_tickets}
                subtitle={`${data.first_response_breached_tickets} FR · ${data.resolution_breached_tickets} Res · ${data.escalated_tickets} Escalated`}
                tone={data.breached_tickets > 0 ? 'red' : 'slate'}
              />
              <KpiCard
                label="SLA Compliance"
                value={formatCompliance(data.sla_compliance_percent)}
                subtitle={
                  data.sla_evaluated_tickets > 0
                    ? `${data.sla_compliant_tickets} of ${data.sla_evaluated_tickets} within SLA`
                    : 'No evaluated tickets yet'
                }
                tone="emerald"
              />
              <KpiCard
                label="Avg Resolution Time"
                value={formatResolutionMinutes(data.avg_resolution_minutes)}
                subtitle="Excludes paused wait time"
              />
            </section>
          )}

          {/* Charts Section */}
          {data.total_tickets === 0 ? (
            <EmptyState
              title="No ticket activity yet"
              description={
                isCustomer
                  ? 'Once your company raises support tickets, status distributions and recent updates will appear here.'
                  : 'Analytics charts and SLA metrics will populate automatically as tickets are created and handled.'
              }
              action={
                isCustomer ? (
                  <Link
                    to="/tickets/new"
                    className="inline-flex rounded-lg bg-brand-600 px-4 py-2 text-sm font-medium text-white hover:bg-brand-700"
                  >
                    Create First Ticket
                  </Link>
                ) : null
              }
            />
          ) : (
            <section className="grid grid-cols-1 gap-6 lg:grid-cols-2">
              <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                <div className="mb-4">
                  <h2 className="text-base font-semibold text-slate-900">
                    Tickets by Status
                  </h2>
                  <p className="text-xs text-slate-500">
                    Distribution across all lifecycle stages
                  </p>
                </div>
                <div className="h-72 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart
                      data={statusChartData}
                      margin={{ top: 8, right: 16, left: -12, bottom: 24 }}
                    >
                      <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                      <XAxis
                        dataKey="name"
                        tick={{ fontSize: 11, fill: '#475569' }}
                        interval={0}
                        angle={-15}
                        textAnchor="end"
                      />
                      <YAxis allowDecimals={false} tick={{ fontSize: 12, fill: '#475569' }} />
                      <Tooltip />
                      <Bar dataKey="count" name="Tickets" radius={[6, 6, 0, 0]}>
                        {statusChartData.map((entry) => (
                          <Cell
                            key={entry.name}
                            fill={STATUS_CHART_COLORS[entry.name] || '#2563eb'}
                          />
                        ))}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </div>

              <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                <div className="mb-4">
                  <h2 className="text-base font-semibold text-slate-900">
                    Tickets by Priority
                  </h2>
                  <p className="text-xs text-slate-500">
                    Open queue vs. total volume by priority
                  </p>
                </div>
                <div className="h-72 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart
                      data={priorityChartData}
                      margin={{ top: 8, right: 16, left: -12, bottom: 8 }}
                    >
                      <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                      <XAxis dataKey="name" tick={{ fontSize: 12, fill: '#475569' }} />
                      <YAxis allowDecimals={false} tick={{ fontSize: 12, fill: '#475569' }} />
                      <Tooltip />
                      <Legend />
                      <Bar dataKey="open" name="Open" fill="#2563eb" radius={[6, 6, 0, 0]} />
                      <Bar dataKey="total" name="Total" fill="#94a3b8" radius={[6, 6, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </div>
            </section>
          )}

          {/* Team Lead & Admin: Agent Workload Breakdown */}
          {isLeadOrAdmin && (
            <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
              <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-base font-semibold text-slate-900">
                    Tickets per Support Agent
                  </h2>
                  <p className="text-xs text-slate-500">
                    Current open workload, completed resolutions, and SLA breaches by agent
                  </p>
                </div>
                <span className="rounded-full bg-slate-100 px-3 py-1 text-xs font-medium text-slate-700">
                  {data.unassigned_tickets} Unassigned Open
                </span>
              </div>

              {data.tickets_per_agent.length === 0 ? (
                <EmptyState
                  title="No Support Agents registered"
                  description="Create Support Agent user accounts to track per-agent ticket workload."
                />
              ) : (
                <div className="space-y-6">
                  <div className="h-64 w-full">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart
                        data={agentChartData}
                        margin={{ top: 8, right: 16, left: -12, bottom: 8 }}
                      >
                        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                        <XAxis dataKey="name" tick={{ fontSize: 12, fill: '#475569' }} />
                        <YAxis allowDecimals={false} tick={{ fontSize: 12, fill: '#475569' }} />
                        <Tooltip />
                        <Legend />
                        <Bar dataKey="open" name="Open" fill="#2563eb" radius={[6, 6, 0, 0]} />
                        <Bar
                          dataKey="resolved"
                          name="Resolved/Closed"
                          fill="#059669"
                          radius={[6, 6, 0, 0]}
                        />
                        <Bar
                          dataKey="breached"
                          name="SLA Breached"
                          fill="#dc2626"
                          radius={[6, 6, 0, 0]}
                        />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>

                  <div className="overflow-x-auto">
                    <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
                      <thead>
                        <tr className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                          <th className="py-2.5 pr-4">Agent</th>
                          <th className="px-3 py-2.5">Availability</th>
                          <th className="px-3 py-2.5">Total Assigned</th>
                          <th className="px-3 py-2.5">Open</th>
                          <th className="px-3 py-2.5">Resolved / Closed</th>
                          <th className="pl-3 py-2.5">Breached</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {data.tickets_per_agent.map((agent) => (
                          <tr key={agent.agent_id}>
                            <td className="py-2.5 pr-4">
                              <p className="font-medium text-slate-900">{agent.full_name}</p>
                              <p className="text-xs text-slate-500">{agent.email}</p>
                            </td>
                            <td className="px-3 py-2.5">
                              {!agent.is_active ? (
                                <span className="inline-flex rounded-md bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600">
                                  Inactive
                                </span>
                              ) : agent.is_available_for_assignment ? (
                                <span className="inline-flex rounded-md bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-700">
                                  Round-Robin Active
                                </span>
                              ) : (
                                <span className="inline-flex rounded-md bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-800">
                                  Paused from Auto-Assign
                                </span>
                              )}
                            </td>
                            <td className="px-3 py-2.5 font-medium text-slate-900">
                              {agent.assigned_tickets}
                            </td>
                            <td className="px-3 py-2.5 text-slate-700">{agent.open_tickets}</td>
                            <td className="px-3 py-2.5 text-slate-700">
                              {agent.resolved_tickets}
                            </td>
                            <td className="pl-3 py-2.5 font-medium text-red-700">
                              {agent.breached_tickets}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </section>
          )}

          {/* Admin-Only Company-Wide Ticket Overview */}
          {isAdmin && data.company_overview && (
            <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
              <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-base font-semibold text-slate-900">
                    Company-Wide Ticket Overview
                  </h2>
                  <p className="text-xs text-slate-500">
                    {data.company_overview.active_companies} active of{' '}
                    {data.company_overview.total_companies} total client companies
                  </p>
                </div>
                <Link
                  to="/crm/companies"
                  className="text-xs font-medium text-brand-600 hover:text-brand-700"
                >
                  Manage Companies
                </Link>
              </div>

              {data.company_overview.companies.length === 0 ? (
                <EmptyState
                  title="No companies registered"
                  description="Add customer companies in CRM Companies to view per-company ticket volume."
                />
              ) : (
                <div className="overflow-x-auto">
                  <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
                    <thead>
                      <tr className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                        <th className="py-2.5 pr-4">Company</th>
                        <th className="px-3 py-2.5">Account Status</th>
                        <th className="px-3 py-2.5">Total Tickets</th>
                        <th className="px-3 py-2.5">Open Tickets</th>
                        <th className="pl-3 py-2.5">SLA Breached</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {data.company_overview.companies.map((company) => (
                        <tr key={company.company_id}>
                          <td className="py-2.5 pr-4 font-medium text-slate-900">
                            {company.company_name}
                          </td>
                          <td className="px-3 py-2.5">
                            <span
                              className={`inline-flex rounded-md px-2 py-0.5 text-xs font-medium ${
                                company.is_active
                                  ? 'bg-emerald-50 text-emerald-700'
                                  : 'bg-slate-100 text-slate-600'
                              }`}
                            >
                              {company.is_active ? 'Active' : 'Inactive'}
                            </span>
                          </td>
                          <td className="px-3 py-2.5 text-slate-900">{company.total_tickets}</td>
                          <td className="px-3 py-2.5 text-slate-700">{company.open_tickets}</td>
                          <td className="pl-3 py-2.5 font-medium text-red-700">
                            {company.breached_tickets}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          )}

          {/* Recent Tickets */}
          <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-base font-semibold text-slate-900">Recent Tickets</h2>
                <p className="text-xs text-slate-500">
                  Most recently updated tickets within your authorized scope
                </p>
              </div>
              <Link
                to="/tickets"
                className="text-xs font-medium text-brand-600 hover:text-brand-700"
              >
                Open Full Ticket List
              </Link>
            </div>

            {data.recent_tickets.length === 0 ? (
              <EmptyState
                title="No recent tickets"
                description="Tickets matching your access scope will appear here as soon as they exist."
              />
            ) : (
              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
                  <thead>
                    <tr className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                      <th className="py-2.5 pr-4">Ticket</th>
                      {!isCustomer && <th className="px-3 py-2.5">Company</th>}
                      <th className="px-3 py-2.5">Category</th>
                      <th className="px-3 py-2.5">Priority</th>
                      <th className="px-3 py-2.5">Status</th>
                      {!isCustomer && <th className="px-3 py-2.5">Assignee</th>}
                      <th className="pl-3 py-2.5">Updated</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {data.recent_tickets.map((ticket) => (
                      <tr key={ticket.id} className="hover:bg-slate-50/70">
                        <td className="py-2.5 pr-4">
                          <Link
                            to={`/tickets/${ticket.id}`}
                            className="font-medium text-brand-700 hover:underline"
                          >
                            #{ticket.id} · {ticket.title}
                          </Link>
                          {!isCustomer && (ticket.is_overdue || ticket.is_urgent_or_angry) && (
                            <div className="mt-1 flex flex-wrap gap-1.5">
                              {ticket.is_overdue && (
                                <span className="inline-flex rounded bg-red-50 px-1.5 py-0.5 text-[11px] font-medium text-red-700">
                                  {ticket.is_breached ? 'SLA Breached' : 'Overdue'}
                                </span>
                              )}
                              {ticket.is_urgent_or_angry && (
                                <span className="inline-flex rounded bg-amber-50 px-1.5 py-0.5 text-[11px] font-medium text-amber-800">
                                  Urgent/Angry Tone
                                </span>
                              )}
                            </div>
                          )}
                        </td>
                        {!isCustomer && (
                          <td className="px-3 py-2.5 text-slate-700">{ticket.company_name}</td>
                        )}
                        <td className="px-3 py-2.5 text-slate-600">{ticket.category}</td>
                        <td className="px-3 py-2.5">
                          <PriorityBadge priority={ticket.priority} />
                        </td>
                        <td className="px-3 py-2.5">
                          <StatusBadge status={ticket.status} />
                        </td>
                        {!isCustomer && (
                          <td className="px-3 py-2.5 text-slate-700">
                            {ticket.assigned_to_name || 'Unassigned'}
                          </td>
                        )}
                        <td className="pl-3 py-2.5 text-xs text-slate-500">
                          {formatDateTime(ticket.updated_at)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
