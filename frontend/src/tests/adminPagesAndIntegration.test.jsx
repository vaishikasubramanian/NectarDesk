import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  apiClient,
  clearStoredToken,
  setStoredToken,
  TOKEN_STORAGE_KEY,
} from '../api/client';
import { USER_ROLES } from '../constants/roles';
import { AuthProvider } from '../context/AuthContext';
import { AppRouter } from '../routes/AppRouter';

function createAdminContractServer() {
  let nextUserId = 500;
  const users = [
    {
      id: 101,
      full_name: 'Alice Customer',
      email: 'customer@acme.test',
      role: USER_ROLES.CUSTOMER,
      company_id: 1,
      is_active: true,
      is_available_for_assignment: false,
      created_at: '2026-12-16T00:00:00Z',
    },
    {
      id: 201,
      full_name: 'Bob Agent',
      email: 'agent@nectar.test',
      role: USER_ROLES.SUPPORT_AGENT,
      company_id: null,
      is_active: true,
      is_available_for_assignment: false,
      created_at: '2026-12-16T00:00:00Z',
    },
    {
      id: 301,
      full_name: 'Dana Lead',
      email: 'lead@nectar.test',
      role: USER_ROLES.TEAM_LEAD,
      company_id: null,
      is_active: true,
      is_available_for_assignment: false,
      created_at: '2026-12-16T00:00:00Z',
    },
    {
      id: 401,
      full_name: 'Evan Admin',
      email: 'admin@nectar.test',
      role: USER_ROLES.ADMIN,
      company_id: null,
      is_active: true,
      is_available_for_assignment: false,
      created_at: '2026-12-16T00:00:00Z',
    },
    {
      id: 402,
      full_name: 'Fay SecondAdmin',
      email: 'admin2@nectar.test',
      role: USER_ROLES.ADMIN,
      company_id: null,
      is_active: true,
      is_available_for_assignment: false,
      created_at: '2026-12-16T00:00:00Z',
    },
  ];

  const companies = [
    {
      id: 1,
      name: 'Acme Corp',
      domain: 'acme.com',
      industry: 'SaaS',
      phone: null,
      notes: null,
      is_active: true,
      created_at: '2026-12-16T00:00:00Z',
      updated_at: '2026-12-16T00:00:00Z',
    },
    {
      id: 2,
      name: 'Dormant Co',
      domain: 'dormant.test',
      industry: 'Retail',
      phone: null,
      notes: null,
      is_active: false,
      created_at: '2026-12-16T00:00:00Z',
      updated_at: '2026-12-16T00:00:00Z',
    },
  ];

  let nextInvId = 90;
  const invitations = [
    {
      id: 80,
      company_id: 1,
      label: 'Expired Batch',
      created_by_user_id: 401,
      max_uses: 5,
      used_count: 1,
      expires_at: '2026-12-01T00:00:00Z',
      is_active: true,
      is_expired: true,
      is_exhausted: false,
      created_at: '2026-11-20T00:00:00Z',
    },
    {
      id: 81,
      company_id: 1,
      label: 'Exhausted Batch',
      created_by_user_id: 401,
      max_uses: 2,
      used_count: 2,
      expires_at: '2027-01-01T00:00:00Z',
      is_active: true,
      is_expired: false,
      is_exhausted: true,
      created_at: '2026-12-10T00:00:00Z',
    },
    {
      id: 82,
      company_id: 1,
      label: 'Revoked Batch',
      created_by_user_id: 401,
      max_uses: null,
      used_count: 0,
      expires_at: null,
      is_active: false,
      is_expired: false,
      is_exhausted: false,
      created_at: '2026-12-12T00:00:00Z',
    },
  ];

  const requests = [];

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
    const callerEmail = authHeader.replace('Bearer jwt-for-', '');
    const caller = users.find((u) => u.email === callerEmail);
    if (!caller) return rejectWithError(config, 401, 'INVALID_TOKEN', 'Invalid token.');

    if (method === 'GET' && path === '/auth/me') {
      return { status: 200, data: caller, headers: {}, config };
    }

    // Supporting Module 6.3 cross-route navigation checks
    if (method === 'GET' && path === '/companies') {
      return { status: 200, data: { items: companies, total: companies.length, limit: 100, offset: 0 }, headers: {}, config };
    }
    if (method === 'GET' && path === '/contacts') {
      return { status: 200, data: { items: [], total: 0, limit: 20, offset: 0 }, headers: {}, config };
    }
    if (method === 'GET' && path === '/notifications') {
      return { status: 200, data: { items: [], total: 0, limit: 20, offset: 0 }, headers: {}, config };
    }
    if (method === 'GET' && path === '/notifications/unread-count') {
      return { status: 200, data: { unread_count: 0 }, headers: {}, config };
    }
    if (method === 'GET' && path === '/sla-policies') {
      return { status: 200, data: [], headers: {}, config };
    }

    // Admin-only routes
    if (caller.role !== USER_ROLES.ADMIN) {
      return rejectWithError(config, 403, 'INSUFFICIENT_PERMISSIONS', 'Admin privileges required.');
    }

    if (method === 'GET' && path === '/users') {
      let filtered = [...users];
      if (params.role) filtered = filtered.filter((u) => u.role === params.role);
      if (typeof params.is_active === 'boolean') {
        filtered = filtered.filter((u) => u.is_active === params.is_active);
      }
      if (typeof params.is_available_for_assignment === 'boolean') {
        filtered = filtered.filter(
          (u) => u.is_available_for_assignment === params.is_available_for_assignment,
        );
      }
      if (params.search) {
        const q = String(params.search).toLowerCase();
        filtered = filtered.filter(
          (u) => u.full_name.toLowerCase().includes(q) || u.email.toLowerCase().includes(q),
        );
      }
      const limit = Number(params.limit ?? 20);
      const offset = Number(params.offset ?? 0);
      return {
        status: 200,
        data: { items: filtered.slice(offset, offset + limit), total: filtered.length, limit, offset },
        headers: {},
        config,
      };
    }

    if (method === 'POST' && path === '/users') {
      if (parsedData.role === USER_ROLES.CUSTOMER) {
        return rejectWithError(config, 422, 'VALIDATION_ERROR', 'Internal staff roles only.');
      }
      if (users.some((u) => u.email.toLowerCase() === String(parsedData.email).toLowerCase())) {
        return rejectWithError(config, 409, 'CONFLICT', 'An account with this email already exists.');
      }
      const created = {
        id: nextUserId++,
        full_name: parsedData.full_name,
        email: parsedData.email,
        role: parsedData.role,
        company_id: null,
        is_active: parsedData.is_active ?? true,
        is_available_for_assignment:
          parsedData.role === USER_ROLES.SUPPORT_AGENT
            ? Boolean(parsedData.is_available_for_assignment)
            : false,
        created_at: '2026-12-16T11:00:00Z',
      };
      users.push(created);
      return { status: 201, data: created, headers: {}, config };
    }

    const userAvailMatch = path.match(/^\/users\/(\d+)\/availability$/);
    if (method === 'PATCH' && userAvailMatch) {
      const target = users.find((u) => u.id === Number(userAvailMatch[1]));
      if (!target) return rejectWithError(config, 404, 'NOT_FOUND', 'User not found.');
      if (target.role !== USER_ROLES.SUPPORT_AGENT) {
        return rejectWithError(
          config,
          422,
          'INVALID_AVAILABILITY',
          'Only Support Agent accounts can have assignment availability updated.',
        );
      }
      target.is_available_for_assignment = Boolean(parsedData.is_available_for_assignment);
      return { status: 200, data: { ...target }, headers: {}, config };
    }

    const userPatchMatch = path.match(/^\/users\/(\d+)$/);
    if (method === 'PATCH' && userPatchMatch) {
      const target = users.find((u) => u.id === Number(userPatchMatch[1]));
      if (!target) return rejectWithError(config, 404, 'NOT_FOUND', 'User not found.');
      if (target.id === caller.id && parsedData.is_active === false) {
        return rejectWithError(
          config,
          422,
          'SELF_DEACTIVATION_FORBIDDEN',
          'Administrators cannot deactivate their own account.',
        );
      }
      if (target.id === caller.id && parsedData.role && parsedData.role !== USER_ROLES.ADMIN) {
        return rejectWithError(
          config,
          422,
          'SELF_DEMOTION_FORBIDDEN',
          'Administrators cannot demote their own role.',
        );
      }
      const nextRole = parsedData.role ?? target.role;
      const nextActive = parsedData.is_active ?? target.is_active;
      const wasActiveAdmin = target.role === USER_ROLES.ADMIN && target.is_active;
      const remainsActiveAdmin = nextRole === USER_ROLES.ADMIN && nextActive;
      if (wasActiveAdmin && !remainsActiveAdmin) {
        const remainingActiveAdmins = users.filter(
          (u) => u.id !== target.id && u.role === USER_ROLES.ADMIN && u.is_active,
        );
        if (remainingActiveAdmins.length === 0) {
          return rejectWithError(
            config,
            422,
            'LAST_ADMIN_PROTECTED',
            'Cannot deactivate or demote the last active Admin.',
          );
        }
      }
      if (parsedData.full_name !== undefined) target.full_name = parsedData.full_name;
      if (parsedData.role !== undefined) target.role = parsedData.role;
      if (parsedData.is_active !== undefined) target.is_active = parsedData.is_active;
      if (parsedData.is_available_for_assignment !== undefined) {
        target.is_available_for_assignment = Boolean(parsedData.is_available_for_assignment);
      }
      return { status: 200, data: { ...target }, headers: {}, config };
    }

    if (method === 'GET' && path === '/invitations') {
      let filtered = [...invitations];
      if (params.company_id) {
        filtered = filtered.filter((i) => i.company_id === Number(params.company_id));
      }
      if (typeof params.is_active === 'boolean') {
        filtered = filtered.filter((i) => i.is_active === params.is_active);
      }
      const limit = Number(params.limit ?? 20);
      const offset = Number(params.offset ?? 0);
      return {
        status: 200,
        data: { items: filtered.slice(offset, offset + limit), total: filtered.length, limit, offset },
        headers: {},
        config,
      };
    }

    if (method === 'POST' && path === '/invitations') {
      const company = companies.find((c) => c.id === Number(parsedData.company_id));
      if (!company) return rejectWithError(config, 404, 'NOT_FOUND', 'Company not found.');
      if (!company.is_active) {
        return rejectWithError(
          config,
          422,
          'INACTIVE_COMPANY',
          'Cannot create an invitation for an inactive company.',
        );
      }
      const created = {
        id: nextInvId++,
        company_id: company.id,
        label: parsedData.label ?? null,
        created_by_user_id: caller.id,
        max_uses: parsedData.max_uses ?? null,
        used_count: 0,
        expires_at: parsedData.expires_at ?? null,
        is_active: true,
        is_expired: false,
        is_exhausted: false,
        created_at: '2026-12-16T11:30:00Z',
      };
      invitations.unshift(created);
      return {
        status: 201,
        data: { ...created, invitation_code: 'ND-TEST-CODE-9999' },
        headers: {},
        config,
      };
    }

    const revokeMatch = path.match(/^\/invitations\/(\d+)\/revoke$/);
    if (method === 'POST' && revokeMatch) {
      const inv = invitations.find((i) => i.id === Number(revokeMatch[1]));
      if (!inv) return rejectWithError(config, 404, 'NOT_FOUND', 'Invitation not found.');
      inv.is_active = false;
      return { status: 200, data: { ...inv }, headers: {}, config };
    }

    return rejectWithError(config, 404, 'NOT_FOUND', `Unhandled mock route: ${method} ${path}`);
  }

  return {
    adapter,
    requests,
    deactivateUser(userId) {
      const target = users.find((u) => u.id === userId);
      if (target) target.is_active = false;
    },
    deactivateSecondAdmin() {
      const second = users.find((u) => u.id === 402);
      if (second) second.is_active = false;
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

describe('Admin Users, Invitations & Module 6.3 Integration (Sub-checkpoint 6.3.C)', () => {
  const originalAdapter = apiClient.defaults.adapter;
  let server;

  beforeEach(() => {
    clearStoredToken();
    server = createAdminContractServer();
    apiClient.defaults.adapter = server.adapter;
  });

  afterEach(() => {
    apiClient.defaults.adapter = originalAdapter;
    clearStoredToken();
    vi.restoreAllMocks();
  });

  it('blocks Customer, Support Agent, and Team Lead from /admin/users and /admin/invitations', async () => {
    for (const email of ['customer@acme.test', 'agent@nectar.test', 'lead@nectar.test']) {
      clearStoredToken();
      const view = renderAppAt(['/admin/users'], email);
      expect(
        await screen.findByRole('heading', { name: /You do not have permission to view this page/i }),
      ).toBeInTheDocument();
      view.unmount();
    }

    clearStoredToken();
    renderAppAt(['/admin/invitations'], 'lead@nectar.test');
    expect(
      await screen.findByRole('heading', { name: /You do not have permission to view this page/i }),
    ).toBeInTheDocument();
  });

  it('enforces staff-only creation (availability default false), agent availability toggle, self-protection, and LAST_ADMIN_PROTECTED', async () => {
    const user = userEvent.setup();
    renderAppAt(['/admin/users'], 'admin@nectar.test');

    expect(await screen.findByRole('heading', { name: 'User Management' })).toBeInTheDocument();
    expect((await screen.findAllByText('Bob Agent')).length).toBeGreaterThanOrEqual(1);

    // Create internal staff -> Customer role is NOT available; Support Agent availability defaults false
    await user.click(screen.getByRole('button', { name: /New Staff User/i }));
    const roleSelect = screen.getByLabelText(/^Staff Role$/i);
    expect(within(roleSelect).queryByRole('option', { name: 'Customer' })).not.toBeInTheDocument();

    const availCheckbox = screen.getByLabelText(/Available for round-robin assignment/i);
    expect(availCheckbox).not.toBeChecked();

    await user.type(screen.getByLabelText(/^Full Name$/i), 'New Support Agent');
    await user.type(screen.getByLabelText(/^Email$/i), 'new.agent@nectar.test');
    await user.type(screen.getByLabelText(/Temporary Password/i), 'StrongPass!1');
    await user.click(screen.getByRole('button', { name: /Create Staff User/i }));

    expect(
      await screen.findByText(/Staff account "New Support Agent" \(Support Agent\) created\./i),
    ).toBeInTheDocument();

    const createReq = server.requests.find((r) => r.method === 'POST' && r.path === '/users');
    expect(createReq.data.is_available_for_assignment).toBe(false);

    // Toggle availability on Bob Agent
    const enableButtons = await screen.findAllByRole('button', { name: /Enable Availability/i });
    await user.click(enableButtons[0]);
    expect(
      await screen.findByText(/Bob Agent is now available for round-robin assignment\./i),
    ).toBeInTheDocument();

    // Self-edit disables role demotion and self-deactivation; Customer edit locks role select
    await user.type(screen.getByLabelText(/Search Users/i), 'Evan Admin');
    const evanEdit = await screen.findAllByRole('button', { name: /^Edit$/i });
    await user.click(evanEdit[0]);
    const editSection = screen.getByRole('heading', { name: /Edit User:/i }).closest('section');
    expect(screen.getByText(/Self-protection active/i)).toBeInTheDocument();
    expect(within(editSection).getByLabelText(/^Role$/i)).toBeDisabled();
    expect(within(editSection).getByLabelText(/Active account/i)).toBeDisabled();
    await user.click(within(editSection).getByRole('button', { name: /^Cancel$/i }));

    // Clear search and test Customer role lock + Support Agent role update
    await user.clear(screen.getByLabelText(/Search Users/i));
    const filterSection = screen.getByLabelText(/Search Users/i).closest('section');
    await user.selectOptions(within(filterSection).getByLabelText(/^Role$/i), USER_ROLES.CUSTOMER);
    const customerEdit = await screen.findAllByRole('button', { name: /^Edit$/i });
    await user.click(customerEdit[0]);
    const customerEditSection = screen
      .getByRole('heading', { name: /Edit User:/i })
      .closest('section');
    expect(within(customerEditSection).getByLabelText(/^Role$/i)).toBeDisabled();
    expect(
      screen.getByText(/Customer accounts cannot be converted to internal staff roles\./i),
    ).toBeInTheDocument();
    await user.click(within(customerEditSection).getByRole('button', { name: /^Cancel$/i }));

    await user.selectOptions(within(filterSection).getByLabelText(/^Role$/i), USER_ROLES.SUPPORT_AGENT);
    const agentEdits = await screen.findAllByRole('button', { name: /^Edit$/i });
    await user.click(agentEdits[0]);
    const agentEditSection = screen
      .getByRole('heading', { name: /Edit User:/i })
      .closest('section');
    await user.selectOptions(within(agentEditSection).getByLabelText(/^Role$/i), USER_ROLES.TEAM_LEAD);
    await user.click(within(agentEditSection).getByRole('button', { name: /Save User/i }));
    expect(await screen.findByText(/User "Bob Agent" updated\./i)).toBeInTheDocument();
  });

  it('displays LAST_ADMIN_PROTECTED in UsersPage when backend rejects demoting/deactivating last active Admin', async () => {
    const user = userEvent.setup();
    renderAppAt(['/admin/users'], 'admin@nectar.test');
    expect((await screen.findAllByText('Fay SecondAdmin')).length).toBeGreaterThanOrEqual(1);

    // Open Edit for Fay SecondAdmin (#402), then simulate concurrent deactivation of Evan (#401)
    await user.type(screen.getByLabelText(/Search Users/i), 'Fay SecondAdmin');
    const fayEditButtons = await screen.findAllByRole('button', { name: /^Edit$/i });
    await user.click(fayEditButtons[0]);

    server.deactivateUser(401);
    const editSection = screen.getByRole('heading', { name: /Edit User:/i }).closest('section');
    await user.selectOptions(within(editSection).getByLabelText(/^Role$/i), USER_ROLES.TEAM_LEAD);
    await user.click(within(editSection).getByRole('button', { name: /Save User/i }));

    expect(await screen.findByText(/LAST_ADMIN_PROTECTED/i)).toBeInTheDocument();
    expect(
      screen.getByText(/Cannot deactivate or demote the last active Admin\./i),
    ).toBeInTheDocument();
  });

  it('manages Company Invitations: active-only selector, UTC expiry conversion, one-time plaintext code banner, statuses, and revocation', async () => {
    const user = userEvent.setup();
    const clipboardSpy = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText: clipboardSpy },
      configurable: true,
    });

    renderAppAt(['/admin/invitations'], 'admin@nectar.test');

    expect(await screen.findByRole('heading', { name: 'Company Invitations' })).toBeInTheDocument();
    // Existing Expired, Exhausted, and Revoked status pills render accurately
    expect((await screen.findAllByText('Expired')).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Exhausted').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Revoked').length).toBeGreaterThanOrEqual(1);

    // Open Generate Invitation -> Dormant Co (inactive) must NOT be selectable
    await user.click(screen.getByRole('button', { name: /Generate Invitation/i }));
    const companySelect = screen.getByLabelText(/Active Company/i);
    expect(within(companySelect).getByRole('option', { name: 'Acme Corp' })).toBeInTheDocument();
    expect(within(companySelect).queryByRole('option', { name: /Dormant Co/i })).not.toBeInTheDocument();

    await user.selectOptions(companySelect, '1');
    await user.type(screen.getByLabelText(/Label \(optional\)/i), 'VIP Onboarding');
    await user.type(screen.getByLabelText(/Max Uses \(optional\)/i), '3');

    // Past expiration is blocked locally
    await user.type(screen.getByLabelText(/Expires At/i), '2020-01-01T10:00');
    await user.click(screen.getByRole('button', { name: /Create Invitation/i }));
    expect(
      await screen.findByText(/Expiration date and time must be strictly in the future\./i),
    ).toBeInTheDocument();

    // Valid future expiration converts cleanly to UTC ISO string ending in 'Z'
    const expiryInput = screen.getByLabelText(/Expires At/i);
    await user.clear(expiryInput);
    await user.type(expiryInput, '2028-06-15T14:30');
    await user.click(screen.getByRole('button', { name: /Create Invitation/i }));

    // One-time plaintext code banner appears with Copy Code & non-recoverable warning
    expect(await screen.findByText(/Invitation Created for Acme Corp/i)).toBeInTheDocument();
    expect(screen.getByText('ND-TEST-CODE-9999')).toBeInTheDocument();
    expect(screen.getByText(/it cannot be recovered/i)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Copy Code/i }));
    expect(clipboardSpy).toHaveBeenCalledWith('ND-TEST-CODE-9999');
    expect(await screen.findByText('Copied!')).toBeInTheDocument();

    // Plaintext code is never persisted in localStorage
    const storedKeys = Object.keys(window.localStorage);
    expect(storedKeys).toEqual([TOKEN_STORAGE_KEY]);

    const invitePost = server.requests.find((r) => r.method === 'POST' && r.path === '/invitations');
    expect(invitePost.data.expires_at).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/);
    expect(invitePost.data.max_uses).toBe(3);

    // Dismiss one-time banner -> plaintext code is gone from DOM
    await user.click(screen.getByRole('button', { name: /^Dismiss$/i }));
    expect(screen.queryByText('ND-TEST-CODE-9999')).not.toBeInTheDocument();

    // Revoke newly created active invitation with confirmation
    const revokeButtons = await screen.findAllByRole('button', { name: /^Revoke$/i });
    await user.click(revokeButtons[0]);
    expect(await screen.findByText(/Confirm Invitation Revocation: #90/i)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Confirm Revoke/i }));
    expect(await screen.findByText('Invitation #90 revoked.')).toBeInTheDocument();
  });

  it('navigates across all six Module 6.3 routes cleanly as Admin with zero placeholders remaining', async () => {
    const user = userEvent.setup();
    renderAppAt(['/workspace'], 'admin@nectar.test');

    const nav = await screen.findByRole('navigation', { name: 'Primary Navigation' });

    const routeExpectations = [
      { link: /^Companies$/i, heading: 'CRM Companies' },
      { link: /^Contacts$/i, heading: 'CRM Contacts' },
      { link: /^Notifications$/i, heading: 'Notifications' },
      { link: /^SLA Policies$/i, heading: 'SLA Policies' },
      { link: /^Users$/i, heading: 'User Management' },
      { link: /^Invitations$/i, heading: 'Company Invitations' },
    ];

    for (const step of routeExpectations) {
      await user.click(within(nav).getByRole('link', { name: step.link }));
      expect(await screen.findByRole('heading', { name: step.heading })).toBeInTheDocument();
      expect(screen.queryByText(/Planned for Checkpoint 6\.3/i)).not.toBeInTheDocument();
    }
  });
});
