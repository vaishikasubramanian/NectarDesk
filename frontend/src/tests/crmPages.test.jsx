import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { apiClient, clearStoredToken, setStoredToken } from '../api/client';
import { USER_ROLES } from '../constants/roles';
import { AuthProvider } from '../context/AuthContext';
import { AppRouter } from '../routes/AppRouter';

function createCrmContractServer() {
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

  let nextCompanyId = 3;
  const companies = [
    {
      id: 1,
      name: 'Acme Corp',
      domain: 'acme.com',
      industry: 'SaaS',
      phone: '+1-555-0100',
      notes: 'Priority enterprise client',
      is_active: true,
      created_at: '2026-12-16T00:00:00Z',
      updated_at: '2026-12-16T09:00:00Z',
    },
    {
      id: 2,
      name: 'Dormant Co',
      domain: 'dormant.test',
      industry: 'Retail',
      phone: null,
      notes: null,
      is_active: false,
      created_at: '2026-12-15T00:00:00Z',
      updated_at: '2026-12-15T12:00:00Z',
    },
  ];

  let nextContactId = 12;
  const contacts = [
    {
      id: 11,
      company_id: 1,
      user_id: 101,
      full_name: 'Alice Customer',
      email: 'alice@acme.com',
      phone: '+1-555-0101',
      job_title: 'Billing Lead',
      is_active: true,
      created_at: '2026-12-16T00:00:00Z',
      updated_at: '2026-12-16T09:00:00Z',
    },
  ];

  const contactTickets = [
    {
      id: 801,
      company_id: 1,
      contact_id: 11,
      created_by_user_id: 101,
      assigned_to_id: 202, // Assigned to a different agent -> Support Agent gets 403 on detail
      title: 'Other agent assigned ticket',
      category: 'Technical',
      priority: 'High',
      status: 'Open',
      version: 1,
      first_response_due_at: '2026-12-16T12:00:00Z',
      resolution_due_at: '2026-12-17T12:00:00Z',
      sla_paused_at: null,
      first_responded_at: null,
      resolved_at: null,
      closed_at: null,
      created_at: '2026-12-16T08:00:00Z',
      updated_at: '2026-12-16T09:30:00Z',
      company: { id: 1, name: 'Acme Corp' },
      contact: { id: 11, full_name: 'Alice Customer', email: 'alice@acme.com' },
      assigned_to_user: { id: 202, full_name: 'Cara Agent', role: USER_ROLES.SUPPORT_AGENT },
      first_response_breached_at: null,
      resolution_breached_at: null,
      escalated_at: null,
      is_urgent_or_angry: false,
    },
  ];

  const requests = [];
  let forceNextCompanyConflict = false;
  let forceNextContactInactiveCompany = false;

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

    if (caller.role === USER_ROLES.CUSTOMER) {
      return rejectWithError(config, 403, 'INSUFFICIENT_PERMISSIONS', 'Staff role required.');
    }

    if (method === 'GET' && path === '/companies') {
      let filtered = [...companies];
      if (params.search) {
        const q = String(params.search).toLowerCase();
        filtered = filtered.filter(
          (c) =>
            c.name.toLowerCase().includes(q) ||
            (c.domain && c.domain.toLowerCase().includes(q)) ||
            (c.industry && c.industry.toLowerCase().includes(q)),
        );
      }
      if (typeof params.is_active === 'boolean') {
        filtered = filtered.filter((c) => c.is_active === params.is_active);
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

    if (method === 'POST' && path === '/companies') {
      if (caller.role === USER_ROLES.SUPPORT_AGENT) {
        return rejectWithError(config, 403, 'FORBIDDEN', 'Team Lead or Admin required.');
      }
      if (
        forceNextCompanyConflict ||
        companies.some((c) => c.name.toLowerCase() === String(parsedData.name).toLowerCase())
      ) {
        forceNextCompanyConflict = false;
        return rejectWithError(config, 409, 'CONFLICT', 'A company with this name already exists.');
      }
      const created = {
        id: nextCompanyId++,
        name: parsedData.name,
        domain: parsedData.domain ?? null,
        industry: parsedData.industry ?? null,
        phone: parsedData.phone ?? null,
        notes: parsedData.notes ?? null,
        is_active: parsedData.is_active ?? true,
        created_at: '2026-12-16T10:00:00Z',
        updated_at: '2026-12-16T10:00:00Z',
      };
      companies.push(created);
      return { status: 201, data: created, headers: {}, config };
    }

    const companyPatchMatch = path.match(/^\/companies\/(\d+)$/);
    if (method === 'PATCH' && companyPatchMatch) {
      if (caller.role === USER_ROLES.SUPPORT_AGENT) {
        return rejectWithError(config, 403, 'FORBIDDEN', 'Team Lead or Admin required.');
      }
      if (!parsedData || Object.keys(parsedData).length === 0) {
        return rejectWithError(config, 422, 'VALIDATION_ERROR', 'Empty PATCH rejected.');
      }
      const target = companies.find((c) => c.id === Number(companyPatchMatch[1]));
      if (!target) return rejectWithError(config, 404, 'NOT_FOUND', 'Company not found.');
      if ('name' in parsedData && parsedData.name === null) {
        return rejectWithError(config, 422, 'VALIDATION_ERROR', 'Company name cannot be null.');
      }
      if ('is_active' in parsedData && parsedData.is_active === null) {
        return rejectWithError(config, 422, 'VALIDATION_ERROR', 'is_active cannot be null.');
      }
      Object.assign(target, parsedData, { updated_at: '2026-12-16T11:00:00Z' });
      return { status: 200, data: { ...target }, headers: {}, config };
    }

    if (method === 'GET' && path === '/contacts') {
      let filtered = [...contacts];
      if (params.company_id) {
        filtered = filtered.filter((c) => c.company_id === Number(params.company_id));
      }
      if (typeof params.is_active === 'boolean') {
        filtered = filtered.filter((c) => c.is_active === params.is_active);
      }
      if (params.search) {
        const q = String(params.search).toLowerCase();
        filtered = filtered.filter(
          (c) =>
            c.full_name.toLowerCase().includes(q) ||
            c.email.toLowerCase().includes(q) ||
            (c.job_title && c.job_title.toLowerCase().includes(q)),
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

    if (method === 'POST' && path === '/contacts') {
      if (caller.role === USER_ROLES.SUPPORT_AGENT) {
        return rejectWithError(config, 403, 'FORBIDDEN', 'Team Lead or Admin required.');
      }
      const company = companies.find((c) => c.id === Number(parsedData.company_id));
      if (!company) return rejectWithError(config, 404, 'NOT_FOUND', 'Company not found.');
      if (forceNextContactInactiveCompany || !company.is_active) {
        forceNextContactInactiveCompany = false;
        return rejectWithError(
          config,
          422,
          'INACTIVE_COMPANY',
          'Cannot create a contact for an inactive company.',
        );
      }
      if (
        contacts.some(
          (c) =>
            c.company_id === company.id &&
            c.email.toLowerCase() === String(parsedData.email).toLowerCase(),
        )
      ) {
        return rejectWithError(
          config,
          409,
          'CONFLICT',
          'A contact with this email already exists for this company.',
        );
      }
      const created = {
        id: nextContactId++,
        company_id: company.id,
        user_id: null,
        full_name: parsedData.full_name,
        email: parsedData.email,
        phone: parsedData.phone ?? null,
        job_title: parsedData.job_title ?? null,
        is_active: parsedData.is_active ?? true,
        created_at: '2026-12-16T10:30:00Z',
        updated_at: '2026-12-16T10:30:00Z',
      };
      contacts.push(created);
      return { status: 201, data: created, headers: {}, config };
    }

    const contactPatchMatch = path.match(/^\/contacts\/(\d+)$/);
    if (method === 'PATCH' && contactPatchMatch) {
      if (caller.role === USER_ROLES.SUPPORT_AGENT) {
        return rejectWithError(config, 403, 'FORBIDDEN', 'Team Lead or Admin required.');
      }
      if ('company_id' in parsedData || 'user_id' in parsedData) {
        return rejectWithError(config, 422, 'VALIDATION_ERROR', 'Extra inputs are not permitted.');
      }
      if (!parsedData || Object.keys(parsedData).length === 0) {
        return rejectWithError(config, 422, 'VALIDATION_ERROR', 'Empty PATCH rejected.');
      }
      const target = contacts.find((c) => c.id === Number(contactPatchMatch[1]));
      if (!target) return rejectWithError(config, 404, 'NOT_FOUND', 'Contact not found.');
      Object.assign(target, parsedData, { updated_at: '2026-12-16T11:30:00Z' });
      return { status: 200, data: { ...target }, headers: {}, config };
    }

    const contactTicketsMatch = path.match(/^\/contacts\/(\d+)\/tickets$/);
    if (method === 'GET' && contactTicketsMatch) {
      const contactId = Number(contactTicketsMatch[1]);
      const items = contactTickets.filter((t) => t.contact_id === contactId);
      const limit = Number(params.limit ?? 10);
      const offset = Number(params.offset ?? 0);
      return {
        status: 200,
        data: { items: items.slice(offset, offset + limit), total: items.length, limit, offset },
        headers: {},
        config,
      };
    }

    const ticketDetailMatch = path.match(/^\/tickets\/(\d+)$/);
    if (method === 'GET' && ticketDetailMatch) {
      const ticket = contactTickets.find((t) => t.id === Number(ticketDetailMatch[1]));
      if (!ticket) return rejectWithError(config, 404, 'NOT_FOUND', 'Ticket not found.');
      if (caller.role === USER_ROLES.SUPPORT_AGENT && ticket.assigned_to_id !== caller.id) {
        return rejectWithError(
          config,
          403,
          'INSUFFICIENT_PERMISSIONS',
          'Support Agents can only access tickets assigned to them.',
        );
      }
      return { status: 200, data: ticket, headers: {}, config };
    }

    if (method === 'GET' && /^\/tickets\/\d+\/(comments|attachments)$/.test(path)) {
      return { status: 200, data: { items: [], total: 0, limit: 50, offset: 0 }, headers: {}, config };
    }

    return rejectWithError(config, 404, 'NOT_FOUND', `Unhandled mock route: ${method} ${path}`);
  }

  return {
    adapter,
    requests,
    addCompanies(count) {
      for (let i = 0; i < count; i += 1) {
        companies.push({
          id: nextCompanyId++,
          name: `Extra Corp ${i + 1}`,
          domain: `extra${i + 1}.test`,
          industry: 'Tech',
          phone: null,
          notes: null,
          is_active: true,
          created_at: '2026-12-16T00:00:00Z',
          updated_at: '2026-12-16T00:00:00Z',
        });
      }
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

describe('CRM Companies & Contacts Pages (Sub-checkpoint 6.3.A)', () => {
  const originalAdapter = apiClient.defaults.adapter;
  let server;

  beforeEach(() => {
    clearStoredToken();
    server = createCrmContractServer();
    apiClient.defaults.adapter = server.adapter;
  });

  afterEach(() => {
    apiClient.defaults.adapter = originalAdapter;
    clearStoredToken();
    vi.restoreAllMocks();
  });

  it('redirects Customers away from CRM Companies and Contacts to /unauthorized', async () => {
    const view1 = renderAppAt(['/crm/companies'], 'customer@acme.test');
    expect(
      await screen.findByRole('heading', { name: /You do not have permission to view this page/i }),
    ).toBeInTheDocument();
    view1.unmount();

    renderAppAt(['/crm/contacts'], 'customer@acme.test');
    expect(
      await screen.findByRole('heading', { name: /You do not have permission to view this page/i }),
    ).toBeInTheDocument();
  });

  it('gives Support Agent read-only access to Companies & Contacts and handles 403 on unassigned contact ticket detail gracefully', async () => {
    const user = userEvent.setup();
    renderAppAt(['/crm/companies'], 'agent@nectar.test');

    expect(await screen.findByRole('heading', { name: 'CRM Companies' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /New Company/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Edit$/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Deactivate$/i })).not.toBeInTheDocument();

    const contactsLinks = await screen.findAllByRole('link', { name: /^Contacts$/i });
    await user.click(contactsLinks[contactsLinks.length - 1]);

    expect(await screen.findByRole('heading', { name: 'CRM Contacts' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /New Contact/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Edit$/i })).not.toBeInTheDocument();

    const historyButtons = await screen.findAllByRole('button', { name: /Ticket History/i });
    await user.click(historyButtons[0]);

    expect(await screen.findByText(/Ticket History · Alice Customer/i)).toBeInTheDocument();
    const ticketLink = await screen.findByRole('link', {
      name: /#801 · Other agent assigned ticket/i,
    });
    await user.click(ticketLink);

    expect(await screen.findByText(/INSUFFICIENT_PERMISSIONS/i)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Back to tickets/i })).toBeInTheDocument();
  });

  it('allows Team Lead to search, paginate, create, edit changed fields only, handle 409, and deactivate company with confirmation', async () => {
    const user = userEvent.setup();
    server.addCompanies(20);
    renderAppAt(['/crm/companies'], 'lead@nectar.test');

    expect(await screen.findByRole('heading', { name: 'CRM Companies' })).toBeInTheDocument();
    const nextButton = await screen.findByRole('button', { name: /^Next$/i });
    await user.click(nextButton);
    expect(await screen.findByText(/Page 2 of 2/i)).toBeInTheDocument();

    // Create company -> duplicate conflict 409 then unique creation 201
    await user.click(screen.getByRole('button', { name: /New Company/i }));
    await user.type(screen.getByLabelText(/Company Name/i), 'Acme Corp');
    await user.click(screen.getByRole('button', { name: /Create Company/i }));
    expect(await screen.findByText(/already exists/i)).toBeInTheDocument();

    await user.clear(screen.getByLabelText(/Company Name/i));
    await user.type(screen.getByLabelText(/Company Name/i), 'Beta Logistics');
    await user.type(screen.getByLabelText(/Domain \(optional\)/i), 'beta.io');
    await user.click(screen.getByRole('button', { name: /Create Company/i }));
    expect(await screen.findByText(/Company "Beta Logistics" created\./i)).toBeInTheDocument();

    // Filter down to Acme Corp and edit only notes (clearing it -> null)
    await user.type(screen.getByLabelText(/Search Companies/i), 'Acme Corp');
    const editButtons = await screen.findAllByRole('button', { name: /^Edit$/i });
    await user.click(editButtons[0]);

    const notesInput = screen.getByLabelText(/^Notes$/i);
    await user.clear(notesInput);
    await user.click(screen.getByRole('button', { name: /Save Company/i }));

    expect(await screen.findByText(/Company "Acme Corp" updated\./i)).toBeInTheDocument();
    const patchReqs = server.requests.filter((r) => r.method === 'PATCH' && r.path === '/companies/1');
    expect(patchReqs[0].data).toEqual({ notes: null });

    // Deactivate company -> shows impact dialog first, then PATCH { is_active: false }
    const deactivateButtons = await screen.findAllByRole('button', { name: /^Deactivate$/i });
    await user.click(deactivateButtons[0]);
    expect(await screen.findByText(/Confirm Company Deactivation: Acme Corp/i)).toBeInTheDocument();
    expect(screen.getByText(/blocked from logging in or registering/i)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Confirm Deactivate/i }));
    expect(await screen.findByText(/Company "Acme Corp" deactivated\./i)).toBeInTheDocument();

    const deactivatePatch = server.requests.filter(
      (r) => r.method === 'PATCH' && r.path === '/companies/1',
    );
    expect(deactivatePatch[1].data).toEqual({ is_active: false });
    expect(server.requests.some((r) => r.method === 'DELETE')).toBe(false);
  });

  it('filters active companies for Contact creation, enforces immutable company_id on edit, and handles 409 duplicate email', async () => {
    const user = userEvent.setup();
    renderAppAt(['/crm/contacts'], 'admin@nectar.test');

    expect(await screen.findByRole('heading', { name: 'CRM Contacts' })).toBeInTheDocument();

    // Open New Contact -> Dormant Co (inactive) must NOT be selectable
    await user.click(screen.getByRole('button', { name: /New Contact/i }));
    const companySelect = screen.getByLabelText(/Active Company/i);
    expect(within(companySelect).getByRole('option', { name: 'Acme Corp' })).toBeInTheDocument();
    expect(within(companySelect).queryByRole('option', { name: /Dormant Co/i })).not.toBeInTheDocument();

    // Duplicate email within Acme Corp triggers 409
    await user.selectOptions(companySelect, '1');
    await user.type(screen.getByLabelText(/^Full Name$/i), 'Duplicate Alice');
    await user.type(screen.getByLabelText(/^Email$/i), 'alice@acme.com');
    await user.click(screen.getByRole('button', { name: /Create Contact/i }));
    expect(await screen.findByText(/contact with this email already exists/i)).toBeInTheDocument();

    // Valid new contact succeeds
    await user.clear(screen.getByLabelText(/^Email$/i));
    await user.type(screen.getByLabelText(/^Email$/i), 'jordan@acme.com');
    await user.type(screen.getByLabelText(/Job Title \(optional\)/i), 'Support Liaison');
    await user.click(screen.getByRole('button', { name: /Create Contact/i }));
    expect(await screen.findByText(/Contact "Duplicate Alice" created\./i)).toBeInTheDocument();

    // Edit Alice Customer -> company field is disabled/immutable, PATCH excludes company_id & user_id
    const editButtons = await screen.findAllByRole('button', { name: /^Edit$/i });
    await user.click(editButtons[0]);

    const immutableCompanyInput = screen.getByLabelText(/Company \(immutable\)/i);
    expect(immutableCompanyInput).toBeDisabled();
    expect(
      screen.getByText(/does not modify any linked Customer portal login email/i),
    ).toBeInTheDocument();

    await user.clear(screen.getByLabelText(/^Job Title$/i));
    await user.type(screen.getByLabelText(/^Job Title$/i), 'VP Finance');
    await user.click(screen.getByRole('button', { name: /Save Contact/i }));

    expect(await screen.findByText(/Contact "Alice Customer" updated\./i)).toBeInTheDocument();
    const contactPatch = server.requests.find(
      (r) => r.method === 'PATCH' && r.path === '/contacts/11',
    );
    expect(contactPatch.data).toEqual({ job_title: 'VP Finance' });
    expect('company_id' in contactPatch.data).toBe(false);
    expect('user_id' in contactPatch.data).toBe(false);
  });
});
