import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { apiClient, clearStoredToken, setStoredToken } from '../api/client';
import { USER_ROLES } from '../constants/roles';
import { AuthProvider } from '../context/AuthContext';
import { AppRouter } from '../routes/AppRouter';

function createNotificationsAndSlaServer() {
  const usersByEmail = {
    'customer@acme.test': {
      id: 101,
      full_name: 'Alice Customer',
      email: 'customer@acme.test',
      role: USER_ROLES.CUSTOMER,
      company_id: 1,
      is_active: true,
      is_available_for_assignment: false,
      created_at: '2026-12-16T00:00:00Z',
    },
    'agent@nectar.test': {
      id: 201,
      full_name: 'Bob Agent',
      email: 'agent@nectar.test',
      role: USER_ROLES.SUPPORT_AGENT,
      company_id: null,
      is_active: true,
      is_available_for_assignment: true,
      created_at: '2026-12-16T00:00:00Z',
    },
    'lead@nectar.test': {
      id: 301,
      full_name: 'Dana Lead',
      email: 'lead@nectar.test',
      role: USER_ROLES.TEAM_LEAD,
      company_id: null,
      is_active: true,
      is_available_for_assignment: false,
      created_at: '2026-12-16T00:00:00Z',
    },
    'admin@nectar.test': {
      id: 401,
      full_name: 'Evan Admin',
      email: 'admin@nectar.test',
      role: USER_ROLES.ADMIN,
      company_id: null,
      is_active: true,
      is_available_for_assignment: false,
      created_at: '2026-12-16T00:00:00Z',
    },
  };

  const notificationsByUserId = {
    101: [
      {
        id: 1,
        recipient_user_id: 101,
        ticket_id: 500,
        event_type: 'ticket_reply',
        title: 'New reply on #500',
        message: 'Support Agent posted an update.',
        is_read: false,
        read_at: null,
        created_at: '2026-12-16T10:00:00Z',
      },
      {
        id: 2,
        recipient_user_id: 101,
        ticket_id: 501,
        event_type: 'ticket_reply',
        title: 'Reply on #501',
        message: 'We have queued your request.',
        is_read: true,
        read_at: '2026-12-16T09:00:00Z',
        created_at: '2026-12-16T08:00:00Z',
      },
    ],
    201: [
      {
        id: 3,
        recipient_user_id: 201,
        ticket_id: 500,
        event_type: 'ticket_assigned',
        title: 'Ticket #500 assigned to you',
        message: 'You have been assigned a High priority ticket.',
        is_read: false,
        read_at: null,
        created_at: '2026-12-16T10:15:00Z',
      },
    ],
    301: [],
    401: [],
  };

  const slaPolicies = [
    {
      id: 1,
      priority: 'Urgent',
      first_response_minutes: 60,
      resolution_minutes: 240,
      updated_by_user_id: 401,
      updated_at: '2026-12-16T08:00:00Z',
      updated_by_user: { id: 401, full_name: 'Evan Admin', role: USER_ROLES.ADMIN },
    },
    {
      id: 2,
      priority: 'High',
      first_response_minutes: 240,
      resolution_minutes: 1440,
      updated_by_user_id: null,
      updated_at: '2026-12-16T00:00:00Z',
      updated_by_user: null,
    },
    {
      id: 3,
      priority: 'Medium',
      first_response_minutes: 480,
      resolution_minutes: 2880,
      updated_by_user_id: null,
      updated_at: '2026-12-16T00:00:00Z',
      updated_by_user: null,
    },
    {
      id: 4,
      priority: 'Low',
      first_response_minutes: 1440,
      resolution_minutes: 4320,
      updated_by_user_id: null,
      updated_at: '2026-12-16T00:00:00Z',
      updated_by_user: null,
    },
  ];

  const requests = [];
  let failNextNotificationFetch = false;

  function rejectWithError(config, status, code, message) {
    const error = new Error(message);
    error.config = config;
    error.response = {
      status,
      statusText: String(status),
      headers: {},
      data: { error: { code, message, details: null } },
      config,
    };
    return Promise.reject(error);
  }

  async function adapter(config) {
    const method = String(config.method || 'get').toUpperCase();
    const path = String(config.url || '').replace(/^\/api\/v1/, '');
    const params = config.params || {};
    const authHeader = config.headers?.Authorization || config.headers?.authorization || '';
    const parsedData = typeof config.data === 'string' ? JSON.parse(config.data) : config.data;

    requests.push({ method, path, params, data: parsedData });

    if (!authHeader.startsWith('Bearer jwt-for-')) {
      return rejectWithError(config, 401, 'UNAUTHORIZED', 'Authentication required.');
    }
    const caller = usersByEmail[authHeader.replace('Bearer jwt-for-', '')];
    if (!caller) return rejectWithError(config, 401, 'INVALID_TOKEN', 'Invalid token.');

    if (method === 'GET' && path === '/auth/me') {
      return { status: 200, data: caller, headers: {}, config };
    }

    if (method === 'GET' && path === '/notifications') {
      if (failNextNotificationFetch) {
        failNextNotificationFetch = false;
        return rejectWithError(config, 500, 'INTERNAL_ERROR', 'Notification feed temporarily unavailable.');
      }
      const owned = notificationsByUserId[caller.id] || [];
      const filtered = params.unread_only ? owned.filter((n) => !n.is_read) : owned;
      const limit = Number(params.limit ?? 20);
      const offset = Number(params.offset ?? 0);
      return {
        status: 200,
        data: { items: filtered.slice(offset, offset + limit), total: filtered.length, limit, offset },
        headers: {},
        config,
      };
    }

    if (method === 'GET' && path === '/notifications/unread-count') {
      const owned = notificationsByUserId[caller.id] || [];
      return {
        status: 200,
        data: { unread_count: owned.filter((n) => !n.is_read).length },
        headers: {},
        config,
      };
    }

    const markReadMatch = path.match(/^\/notifications\/(\d+)\/read$/);
    if (method === 'POST' && markReadMatch) {
      const targetId = Number(markReadMatch[1]);
      const owned = notificationsByUserId[caller.id] || [];
      const found = owned.find((n) => n.id === targetId);
      if (!found) {
        return rejectWithError(config, 403, 'INSUFFICIENT_PERMISSIONS', 'Access denied.');
      }
      found.is_read = true;
      found.read_at = found.read_at || '2026-12-16T11:00:00Z';
      return { status: 200, data: { ...found }, headers: {}, config };
    }

    if (method === 'POST' && path === '/notifications/read-all') {
      const owned = notificationsByUserId[caller.id] || [];
      let markedCount = 0;
      for (const n of owned) {
        if (!n.is_read) {
          n.is_read = true;
          n.read_at = '2026-12-16T11:05:00Z';
          markedCount += 1;
        }
      }
      return { status: 200, data: { marked_count: markedCount }, headers: {}, config };
    }

    if (method === 'GET' && path === '/sla-policies') {
      if (caller.role === USER_ROLES.CUSTOMER) {
        return rejectWithError(config, 403, 'INSUFFICIENT_PERMISSIONS', 'Staff role required.');
      }
      return { status: 200, data: slaPolicies, headers: {}, config };
    }

    const slaPatchMatch = path.match(/^\/sla-policies\/([^/]+)$/);
    if (method === 'PATCH' && slaPatchMatch) {
      if (caller.role !== USER_ROLES.ADMIN) {
        return rejectWithError(config, 403, 'INSUFFICIENT_PERMISSIONS', 'Admin required.');
      }
      const priority = decodeURIComponent(slaPatchMatch[1]);
      const policy = slaPolicies.find((p) => p.priority === priority);
      if (!policy) return rejectWithError(config, 404, 'NOT_FOUND', 'Policy not found.');
      const nextFr = parsedData.first_response_minutes ?? policy.first_response_minutes;
      const nextRes = parsedData.resolution_minutes ?? policy.resolution_minutes;
      if (nextRes < nextFr) {
        return rejectWithError(
          config,
          422,
          'VALIDATION_ERROR',
          'resolution_minutes must be greater than or equal to first_response_minutes.',
        );
      }
      policy.first_response_minutes = nextFr;
      policy.resolution_minutes = nextRes;
      policy.updated_at = '2026-12-16T12:00:00Z';
      policy.updated_by_user_id = caller.id;
      policy.updated_by_user = { id: caller.id, full_name: caller.full_name, role: caller.role };
      return { status: 200, data: { ...policy }, headers: {}, config };
    }

    return rejectWithError(config, 404, 'NOT_FOUND', `Unhandled mock route: ${method} ${path}`);
  }

  return {
    adapter,
    requests,
    seedCustomerNotifications(extra) {
      notificationsByUserId[101].push(...extra);
    },
    triggerNextFeedError() {
      failNextNotificationFetch = true;
    },
  };
}

function renderAppAt(initialEntries, email) {
  if (email) {
    setStoredToken(`jwt-for-${email}`);
  }
  return render(
    <MemoryRouter initialEntries={initialEntries}>
      <AuthProvider>
        <AppRouter />
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe('Notifications & SLA Policies Pages (Sub-checkpoint 6.3.B)', () => {
  const originalAdapter = apiClient.defaults.adapter;
  let server;

  beforeEach(() => {
    clearStoredToken();
    server = createNotificationsAndSlaServer();
    apiClient.defaults.adapter = server.adapter;
  });

  afterEach(() => {
    apiClient.defaults.adapter = originalAdapter;
    clearStoredToken();
    vi.restoreAllMocks();
  });

  describe('NotificationsPage', () => {
    it('supports Customer unread count, All/Unread filter, pagination, ticket links, mark-read, mark-all-read, and error recovery', async () => {
      const user = userEvent.setup();
      // Add 20 extra notifications so pagination renders (22 total)
      const extra = Array.from({ length: 20 }, (_, idx) => ({
        id: 10 + idx,
        recipient_user_id: 101,
        ticket_id: 600 + idx,
        event_type: 'new_ticket',
        title: `Notification ${idx + 1}`,
        message: `Body ${idx + 1}`,
        is_read: idx > 0, // id=10 is unread (2 unread total: id=1 and id=10)
        read_at: idx > 0 ? '2026-12-16T08:00:00Z' : null,
        created_at: '2026-12-16T07:00:00Z',
      }));
      server.seedCustomerNotifications(extra);

      renderAppAt(['/notifications'], 'customer@acme.test');

      expect(await screen.findByRole('heading', { name: 'Notifications' })).toBeInTheDocument();
      expect(await screen.findByText('2 unread')).toBeInTheDocument();
      expect(screen.getByText('New reply on #500')).toBeInTheDocument();
      expect(screen.getByRole('link', { name: 'View Ticket #500' })).toHaveAttribute(
        'href',
        '/tickets/500',
      );
      expect(screen.queryByText(/Ticket #500 assigned to you/i)).not.toBeInTheDocument();

      // Paginate to page 2
      await user.click(screen.getByRole('button', { name: /^Next$/i }));
      expect(await screen.findByText(/Page 2 of 2/i)).toBeInTheDocument();

      // Filter Unread only -> resets to page 1 and displays 2 unread items
      await user.click(screen.getByRole('button', { name: /Unread only/i }));
      await waitFor(() => {
        expect(screen.getByText('New reply on #500')).toBeInTheDocument();
        expect(screen.queryByText('Reply on #501')).not.toBeInTheDocument();
      });

      // Mark one unread item as read -> unread count drops to 1
      const markReadButtons = screen.getAllByRole('button', { name: /Mark as read/i });
      await user.click(markReadButtons[0]);
      expect(await screen.findByText('1 unread')).toBeInTheDocument();

      // Mark all as read -> unread count drops to 0 and empty unread state renders
      await user.click(screen.getByRole('button', { name: /Mark all as read/i }));
      expect(await screen.findByText('Marked 1 notification as read.')).toBeInTheDocument();
      expect(screen.getByText('0 unread')).toBeInTheDocument();
      expect(screen.getByText('No unread notifications')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: /Mark all as read/i })).toBeDisabled();

      // Refresh error preserves navigation without crashing
      server.triggerNextFeedError();
      await user.click(screen.getByRole('button', { name: /^Refresh$/i }));
      expect(await screen.findByText(/Notification feed temporarily unavailable\./i)).toBeInTheDocument();
      expect(screen.getByRole('navigation', { name: 'Primary Navigation' })).toBeInTheDocument();
    });

    it('lets Support Agent view their own notifications cleanly', async () => {
      renderAppAt(['/notifications'], 'agent@nectar.test');
      expect(await screen.findByText('Ticket #500 assigned to you')).toBeInTheDocument();
      expect(screen.getByText('1 unread')).toBeInTheDocument();
    });
  });

  describe('SlaPoliciesPage', () => {
    it('blocks Customer from /sla-policies via /unauthorized', async () => {
      renderAppAt(['/sla-policies'], 'customer@acme.test');
      expect(
        await screen.findByRole('heading', { name: /You do not have permission to view this page/i }),
      ).toBeInTheDocument();
    });

    it('gives Support Agent and Team Lead read-only access with snapshot explanation', async () => {
      const agentView = renderAppAt(['/sla-policies'], 'agent@nectar.test');
      expect(await screen.findByRole('heading', { name: 'SLA Policies' })).toBeInTheDocument();
      expect(await screen.findByText('60 min (1h)')).toBeInTheDocument();
      expect(screen.getByText('Evan Admin')).toBeInTheDocument();
      expect(screen.getAllByText('System seed').length).toBeGreaterThanOrEqual(1);
      expect(screen.getByText(/Snapshot rule:/i)).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /Edit Targets/i })).not.toBeInTheDocument();
      agentView.unmount();

      clearStoredToken();
      renderAppAt(['/sla-policies'], 'lead@nectar.test');
      expect(await screen.findByText('60 min (1h)')).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /Edit Targets/i })).not.toBeInTheDocument();
    });

    it('allows Admin to validate and update SLA targets without mutating invalid inputs', async () => {
      const user = userEvent.setup();
      renderAppAt(['/sla-policies'], 'admin@nectar.test');

      expect(await screen.findByRole('heading', { name: 'SLA Policies' })).toBeInTheDocument();
      const editButtons = await screen.findAllByRole('button', { name: /Edit Targets/i });
      await user.click(editButtons[0]); // Urgent (60 / 240)

      const frInput = screen.getByLabelText(/Urgent first-response minutes/i);
      const resInput = screen.getByLabelText(/Urgent resolution minutes/i);

      // Invalid resolution < first_response is rejected client-side without sending PATCH
      await user.clear(frInput);
      await user.type(frInput, '300');
      await user.click(screen.getByRole('button', { name: /^Save$/i }));
      expect(
        await screen.findByText(/Resolution target minutes must be greater than or equal/i),
      ).toBeInTheDocument();
      expect(server.requests.some((r) => r.method === 'PATCH')).toBe(false);

      // Valid update (45 / 240) sends only changed field in PATCH
      await user.clear(frInput);
      await user.type(frInput, '45');
      await user.clear(resInput);
      await user.type(resInput, '240');
      await user.click(screen.getByRole('button', { name: /^Save$/i }));

      expect(await screen.findByText('SLA targets updated for Urgent priority.')).toBeInTheDocument();
      expect(await screen.findByText('45 min')).toBeInTheDocument();
      const patchReq = server.requests.find((r) => r.method === 'PATCH' && r.path === '/sla-policies/Urgent');
      expect(patchReq.data).toEqual({ first_response_minutes: 45 });
    });
  });
});
