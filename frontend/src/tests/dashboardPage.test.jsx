import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import * as authApi from '../api/auth';
import { apiClient, clearStoredToken, setStoredToken } from '../api/client';
import * as dashboardApi from '../api/dashboard';
import { USER_ROLES } from '../constants/roles';
import { AuthProvider } from '../context/AuthContext';
import { AppRouter } from '../routes/AppRouter';

vi.mock('recharts', async () => {
  const actual = await vi.importActual('recharts');
  return {
    ...actual,
    ResponsiveContainer: ({ children }) => (
      <div data-testid="recharts-container" style={{ width: 600, height: 300 }}>
        {children}
      </div>
    ),
  };
});

vi.mock('../api/auth', () => ({
  loginRequest: vi.fn(),
  registerCustomerRequest: vi.fn(),
  fetchCurrentUser: vi.fn(),
}));

beforeAll(() => {
  globalThis.ResizeObserver = class ResizeObserver {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});

function makeUser(role, overrides = {}) {
  return {
    id: 42,
    full_name: `Demo ${role}`,
    email: `${role.toLowerCase().replace(/\s+/g, '.')}@nectardesk.test`,
    role,
    company_id: role === USER_ROLES.CUSTOMER ? 1 : null,
    is_active: true,
    is_available_for_assignment: role === USER_ROLES.SUPPORT_AGENT,
    created_at: '2026-12-17T00:00:00Z',
    ...overrides,
  };
}

function renderDashboardWithRouter(initialEntries = ['/dashboard']) {
  return render(
    <MemoryRouter initialEntries={initialEntries}>
      <AuthProvider>
        <AppRouter />
      </AuthProvider>
    </MemoryRouter>,
  );
}

const SAMPLE_STATUSES = [
  { status: 'New', count: 1 },
  { status: 'Open', count: 2 },
  { status: 'In Progress', count: 1 },
  { status: 'Waiting on Customer', count: 1 },
  { status: 'Resolved', count: 2 },
  { status: 'Closed', count: 1 },
];

const SAMPLE_PRIORITIES = [
  { priority: 'Urgent', open_count: 1, total_count: 1 },
  { priority: 'High', open_count: 2, total_count: 3 },
  { priority: 'Medium', open_count: 2, total_count: 3 },
  { priority: 'Low', open_count: 0, total_count: 1 },
];

describe('Phase 2 Role-Scoped Dashboard', () => {
  beforeEach(() => {
    clearStoredToken();
    vi.restoreAllMocks();
    vi.clearAllMocks();
  });

  it('calls GET /dashboard through apiClient in fetchDashboard wrapper', async () => {
    const getSpy = vi.spyOn(apiClient, 'get').mockResolvedValueOnce({
      data: { role: 'Customer', total_tickets: 0 },
    });
    const res = await dashboardApi.fetchDashboard();
    expect(getSpy).toHaveBeenCalledWith('/dashboard');
    expect(res).toEqual({ role: 'Customer', total_tickets: 0 });
  });

  it('renders Customer Dashboard scoped to company without staff-only sections', async () => {
    setStoredToken('cust-token');
    authApi.fetchCurrentUser.mockResolvedValueOnce(makeUser(USER_ROLES.CUSTOMER));
    vi.spyOn(dashboardApi, 'fetchDashboard').mockResolvedValueOnce({
      role: 'Customer',
      company_id: 1,
      company_name: 'Acme Cloud Corp',
      total_tickets: 8,
      open_tickets: 5,
      status_counts: SAMPLE_STATUSES,
      priority_counts: SAMPLE_PRIORITIES,
      recent_tickets: [
        {
          id: 101,
          title: 'SSO callback 502 error',
          category: 'Technical',
          priority: 'Urgent',
          status: 'Open',
          created_at: '2026-12-17T08:00:00Z',
          updated_at: '2026-12-17T09:00:00Z',
        },
      ],
    });

    renderDashboardWithRouter(['/dashboard']);

    expect(await screen.findByText(/Company ticket overview for Acme Cloud Corp/i)).toBeInTheDocument();
    const summary = screen.getByLabelText('Customer Ticket Summary');
    expect(within(summary).getByText('8')).toBeInTheDocument();
    expect(within(summary).getByText('1 New · 2 Open')).toBeInTheDocument();
    expect(within(summary).getByText('2 Resolved · 1 Closed')).toBeInTheDocument();

    expect(screen.getByText('#101 · SSO callback 502 error')).toBeInTheDocument();
    expect(screen.queryByText('Tickets per Support Agent')).not.toBeInTheDocument();
    expect(screen.queryByText('Company-Wide Ticket Overview')).not.toBeInTheDocument();
    expect(screen.queryByText('SLA Breaches')).not.toBeInTheDocument();

    const nav = screen.getByRole('navigation', { name: /Primary Navigation/i });
    expect(within(nav).getByText('Dashboard')).toBeInTheDocument();
  });

  it('renders Support Agent Dashboard with overdue count, SLA compliance, and formatted pause-adjusted resolution time', async () => {
    setStoredToken('agent-token');
    authApi.fetchCurrentUser.mockResolvedValueOnce(makeUser(USER_ROLES.SUPPORT_AGENT));
    vi.spyOn(dashboardApi, 'fetchDashboard').mockResolvedValueOnce({
      role: 'Support Agent',
      total_tickets: 5,
      open_tickets: 3,
      overdue_tickets: 1,
      breached_tickets: 1,
      waiting_on_customer_tickets: 1,
      urgent_or_angry_open_tickets: 1,
      sla_compliance_percent: 80.0,
      sla_evaluated_tickets: 5,
      sla_compliant_tickets: 4,
      avg_resolution_minutes: 135.0,
      status_counts: SAMPLE_STATUSES,
      priority_counts: SAMPLE_PRIORITIES,
      recent_tickets: [
        {
          id: 205,
          title: 'Webhook TLS timeout',
          category: 'Technical',
          priority: 'High',
          status: 'Open',
          company_name: 'Acme Cloud Corp',
          assigned_to_name: 'Demo Support Agent',
          is_overdue: true,
          is_breached: true,
          is_urgent_or_angry: true,
          created_at: '2026-12-17T07:00:00Z',
          updated_at: '2026-12-17T09:10:00Z',
        },
      ],
    });

    renderDashboardWithRouter(['/dashboard']);

    expect(
      await screen.findByText(/Your assigned ticket workload, SLA compliance, and overdue queue/i),
    ).toBeInTheDocument();
    const summary = screen.getByLabelText('Agent Workload Summary');
    expect(within(summary).getByText('80.0%')).toBeInTheDocument();
    expect(within(summary).getByText('4 of 5 within SLA')).toBeInTheDocument();
    expect(within(summary).getByText('2h 15m')).toBeInTheDocument();
    expect(screen.getByText('SLA Breached')).toBeInTheDocument();
    expect(screen.getByText('Urgent/Angry Tone')).toBeInTheDocument();
    expect(screen.queryByText('Tickets per Support Agent')).not.toBeInTheDocument();
    expect(screen.queryByText('Company-Wide Ticket Overview')).not.toBeInTheDocument();
  });

  it('renders Team Lead Dashboard with agent workload breakdown and SLA breach counts', async () => {
    setStoredToken('lead-token');
    authApi.fetchCurrentUser.mockResolvedValueOnce(makeUser(USER_ROLES.TEAM_LEAD));
    vi.spyOn(dashboardApi, 'fetchDashboard').mockResolvedValueOnce({
      role: 'Team Lead',
      total_tickets: 10,
      open_tickets: 6,
      unassigned_tickets: 2,
      overdue_tickets: 3,
      breached_tickets: 2,
      first_response_breached_tickets: 1,
      resolution_breached_tickets: 1,
      escalated_tickets: 2,
      urgent_or_angry_open_tickets: 1,
      sla_compliance_percent: 80.0,
      sla_evaluated_tickets: 10,
      sla_compliant_tickets: 8,
      avg_resolution_minutes: 90.0,
      status_counts: SAMPLE_STATUSES,
      priority_counts: SAMPLE_PRIORITIES,
      tickets_per_agent: [
        {
          agent_id: 3,
          full_name: 'Jordan Lee',
          email: 'agent1@nectardesk.demo',
          is_active: true,
          is_available_for_assignment: true,
          assigned_tickets: 6,
          open_tickets: 4,
          resolved_tickets: 2,
          breached_tickets: 1,
        },
        {
          agent_id: 4,
          full_name: 'Samira Khan',
          email: 'agent2@nectardesk.demo',
          is_active: true,
          is_available_for_assignment: false,
          assigned_tickets: 2,
          open_tickets: 0,
          resolved_tickets: 2,
          breached_tickets: 1,
        },
      ],
      recent_tickets: [],
    });

    renderDashboardWithRouter(['/dashboard']);

    expect(await screen.findByText('Tickets per Support Agent')).toBeInTheDocument();
    expect(screen.getByText('2 Unassigned Open')).toBeInTheDocument();
    expect(screen.getByText('Jordan Lee')).toBeInTheDocument();
    expect(screen.getByText('Samira Khan')).toBeInTheDocument();
    expect(screen.getByText('Round-Robin Active')).toBeInTheDocument();
    expect(screen.getByText('Paused from Auto-Assign')).toBeInTheDocument();
    expect(screen.getByText('1 FR · 1 Res · 2 Escalated')).toBeInTheDocument();
    expect(screen.queryByText('Company-Wide Ticket Overview')).not.toBeInTheDocument();
  });

  it('renders Admin Dashboard including Company-Wide Ticket Overview', async () => {
    setStoredToken('admin-token');
    authApi.fetchCurrentUser.mockResolvedValueOnce(makeUser(USER_ROLES.ADMIN));
    vi.spyOn(dashboardApi, 'fetchDashboard').mockResolvedValueOnce({
      role: 'Admin',
      total_tickets: 8,
      open_tickets: 5,
      unassigned_tickets: 1,
      overdue_tickets: 1,
      breached_tickets: 1,
      first_response_breached_tickets: 1,
      resolution_breached_tickets: 0,
      escalated_tickets: 1,
      urgent_or_angry_open_tickets: 1,
      sla_compliance_percent: 87.5,
      sla_evaluated_tickets: 8,
      sla_compliant_tickets: 7,
      avg_resolution_minutes: 45.0,
      status_counts: SAMPLE_STATUSES,
      priority_counts: SAMPLE_PRIORITIES,
      tickets_per_agent: [],
      company_overview: {
        total_companies: 2,
        active_companies: 2,
        companies: [
          {
            company_id: 1,
            company_name: 'Acme Cloud Corp',
            is_active: true,
            total_tickets: 7,
            open_tickets: 4,
            breached_tickets: 1,
          },
          {
            company_id: 2,
            company_name: 'Beacon Retail Ltd',
            is_active: true,
            total_tickets: 1,
            open_tickets: 1,
            breached_tickets: 0,
          },
        ],
      },
      recent_tickets: [],
    });

    renderDashboardWithRouter(['/dashboard']);

    expect(await screen.findByText('Company-Wide Ticket Overview')).toBeInTheDocument();
    expect(screen.getByText('Acme Cloud Corp')).toBeInTheDocument();
    expect(screen.getByText('Beacon Retail Ltd')).toBeInTheDocument();
    expect(screen.getByText('45m')).toBeInTheDocument();
  });

  it('handles empty datasets, API errors, and manual refresh gracefully', async () => {
    const user = userEvent.setup();
    setStoredToken('agent-token');
    authApi.fetchCurrentUser.mockResolvedValue(makeUser(USER_ROLES.SUPPORT_AGENT));

    const fetchMock = vi
      .spyOn(dashboardApi, 'fetchDashboard')
      .mockRejectedValueOnce({
        response: {
          status: 500,
          data: { error: { code: 'SERVER_ERROR', message: 'Analytics temporarily unavailable.' } },
        },
      })
      .mockResolvedValueOnce({
        role: 'Support Agent',
        total_tickets: 0,
        open_tickets: 0,
        overdue_tickets: 0,
        breached_tickets: 0,
        waiting_on_customer_tickets: 0,
        urgent_or_angry_open_tickets: 0,
        sla_compliance_percent: null,
        sla_evaluated_tickets: 0,
        sla_compliant_tickets: 0,
        avg_resolution_minutes: null,
        status_counts: SAMPLE_STATUSES.map((s) => ({ ...s, count: 0 })),
        priority_counts: SAMPLE_PRIORITIES.map((p) => ({ ...p, open_count: 0, total_count: 0 })),
        recent_tickets: [],
      });

    renderDashboardWithRouter(['/dashboard']);

    expect(await screen.findByRole('alert')).toHaveTextContent('Analytics temporarily unavailable.');

    await user.click(screen.getByRole('button', { name: 'Refresh' }));

    expect(await screen.findByText('No ticket activity yet')).toBeInTheDocument();
    expect(screen.getAllByText('N/A').length).toBeGreaterThanOrEqual(2);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
