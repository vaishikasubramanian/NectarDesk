import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import * as authApi from '../api/auth';
import { clearStoredToken, getStoredToken, setStoredToken } from '../api/client';
import * as usersApi from '../api/users';
import { USER_ROLES } from '../constants/roles';
import { AuthProvider } from '../context/AuthContext';
import { AppRouter } from '../routes/AppRouter';

vi.mock('../api/auth', () => ({
  loginRequest: vi.fn(),
  registerCustomerRequest: vi.fn(),
  fetchCurrentUser: vi.fn(),
}));

vi.mock('../api/users', () => ({
  listUsers: vi.fn(),
}));

function renderAppAt(initialEntries = ['/login']) {
  return render(
    <MemoryRouter initialEntries={initialEntries}>
      <AuthProvider>
        <AppRouter />
      </AuthProvider>
    </MemoryRouter>,
  );
}

function makeUser(role, overrides = {}) {
  return {
    id: 10,
    full_name: `Test ${role}`,
    email: `${role.toLowerCase().replace(/\s+/g, '-')}@nectardesk.test`,
    role,
    company_id: role === USER_ROLES.CUSTOMER ? 3 : null,
    is_active: true,
    is_available_for_assignment: role === USER_ROLES.SUPPORT_AGENT,
    created_at: '2026-12-16T00:00:00Z',
    ...overrides,
  };
}

describe('Authentication & role-based routing (Checkpoint 6.1)', () => {
  beforeEach(() => {
    clearStoredToken();
    vi.clearAllMocks();
  });

  it('redirects unauthenticated users from protected routes to /login', async () => {
    renderAppAt(['/admin/users']);
    expect(await screen.findByRole('heading', { name: /Sign in to NectarDesk/i })).toBeInTheDocument();
  });

  it('logs in a user, persists token, and lands in role workspace', async () => {
    const user = userEvent.setup();
    const leadUser = makeUser(USER_ROLES.TEAM_LEAD);
    authApi.loginRequest.mockResolvedValueOnce({
      access_token: 'lead-jwt-token',
      token_type: 'bearer',
      expires_in: 3600,
      user: leadUser,
    });

    renderAppAt(['/login']);
    await user.type(screen.getByLabelText(/Email address/i), 'lead@nectardesk.test');
    await user.type(screen.getByLabelText(/Password/i), 'StrongPass!1');
    await user.click(screen.getByRole('button', { name: /^Sign in$/i }));

    expect(await screen.findByText(/Welcome, Test Team Lead/i)).toBeInTheDocument();
    expect(getStoredToken()).toBe('lead-jwt-token');
    expect(authApi.loginRequest).toHaveBeenCalledWith({
      email: 'lead@nectardesk.test',
      password: 'StrongPass!1',
    });
  });

  it('displays backend error message when login credentials fail', async () => {
    const user = userEvent.setup();
    authApi.loginRequest.mockRejectedValueOnce({
      response: {
        status: 401,
        data: { error: { code: 'INVALID_CREDENTIALS', message: 'Invalid email or password.' } },
      },
    });

    renderAppAt(['/login']);
    await user.type(screen.getByLabelText(/Email address/i), 'bad@nectardesk.test');
    await user.type(screen.getByLabelText(/Password/i), 'wrongpass');
    await user.click(screen.getByRole('button', { name: /^Sign in$/i }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('INVALID_CREDENTIALS');
    expect(alert).toHaveTextContent('Invalid email or password.');
    expect(getStoredToken()).toBeNull();
  });

  it('registers a Customer with an invitation code and handles invalid invitation errors', async () => {
    const user = userEvent.setup();
    authApi.registerCustomerRequest.mockRejectedValueOnce({
      response: {
        status: 400,
        data: { error: { code: 'INVALID_INVITATION', message: 'Invitation code is invalid.' } },
      },
    });

    renderAppAt(['/register']);
    await user.type(screen.getByLabelText(/Full name/i), 'Alice Customer');
    await user.type(screen.getByLabelText(/Work email/i), 'alice@acme.com');
    await user.type(screen.getByLabelText(/^Password/i), 'CustomerPass!1');
    await user.type(screen.getByLabelText(/Company invitation code/i), 'BAD-CODE');
    await user.click(screen.getByRole('button', { name: /Create Customer account/i }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Invitation code is invalid.');

    const customerUser = makeUser(USER_ROLES.CUSTOMER, { full_name: 'Alice Customer' });
    authApi.registerCustomerRequest.mockResolvedValueOnce({
      access_token: 'cust-jwt-token',
      token_type: 'bearer',
      expires_in: 3600,
      user: customerUser,
    });

    await user.clear(screen.getByLabelText(/Company invitation code/i));
    await user.type(screen.getByLabelText(/Company invitation code/i), 'ACME-VALID-2026');
    await user.click(screen.getByRole('button', { name: /Create Customer account/i }));

    expect(await screen.findByText(/Welcome, Alice Customer/i)).toBeInTheDocument();
    expect(getStoredToken()).toBe('cust-jwt-token');
  });

  it('clears expired token during /auth/me hydration and shows session notice on login', async () => {
    setStoredToken('expired-jwt-token');
    authApi.fetchCurrentUser.mockRejectedValueOnce({
      response: {
        status: 401,
        data: { error: { code: 'TOKEN_EXPIRED', message: 'Token has expired.' } },
      },
    });

    renderAppAt(['/workspace']);
    expect(await screen.findByRole('heading', { name: /Sign in to NectarDesk/i })).toBeInTheDocument();
    expect(await screen.findByRole('alert')).toHaveTextContent('Token has expired.');
    expect(getStoredToken()).toBeNull();
  });

  it('enforces Customer navigation and blocks staff/admin routes cleanly', async () => {
    setStoredToken('valid-cust-token');
    authApi.fetchCurrentUser.mockResolvedValue(makeUser(USER_ROLES.CUSTOMER));

    renderAppAt(['/crm/companies']);
    expect(
      await screen.findByText(/You do not have permission to view this page/i),
    ).toBeInTheDocument();

    const nav = screen.getByRole('navigation', { name: /Primary Navigation/i });
    expect(within(nav).getByText('Workspace')).toBeInTheDocument();
    expect(within(nav).getByText('Tickets')).toBeInTheDocument();
    expect(within(nav).getByText('New Ticket')).toBeInTheDocument();
    expect(within(nav).getByText('Notifications')).toBeInTheDocument();
    expect(within(nav).queryByText('Companies')).not.toBeInTheDocument();
    expect(within(nav).queryByText('SLA Policies')).not.toBeInTheDocument();
    expect(within(nav).queryByText('Users')).not.toBeInTheDocument();
  });

  it('blocks Support Agent from /tickets/new and Admin-only pages while allowing CRM', async () => {
    setStoredToken('valid-agent-token');
    authApi.fetchCurrentUser.mockResolvedValue(makeUser(USER_ROLES.SUPPORT_AGENT));

    renderAppAt(['/tickets/new']);
    expect(
      await screen.findByText(/You do not have permission to view this page/i),
    ).toBeInTheDocument();

    const nav = screen.getByRole('navigation', { name: /Primary Navigation/i });
    expect(within(nav).getByText('Companies')).toBeInTheDocument();
    expect(within(nav).getByText('Contacts')).toBeInTheDocument();
    expect(within(nav).getByText('SLA Policies')).toBeInTheDocument();
    expect(within(nav).queryByText('New Ticket')).not.toBeInTheDocument();
    expect(within(nav).queryByText('Users')).not.toBeInTheDocument();
  });

  it('allows Admin access to Admin pages and logs out cleanly', async () => {
    const user = userEvent.setup();
    setStoredToken('valid-admin-token');
    authApi.fetchCurrentUser.mockResolvedValue(makeUser(USER_ROLES.ADMIN));
    usersApi.listUsers.mockResolvedValue({ items: [], total: 0, limit: 20, offset: 0 });

    renderAppAt(['/admin/users']);
    expect(await screen.findByRole('heading', { name: 'User Management' })).toBeInTheDocument();

    const nav = screen.getByRole('navigation', { name: /Primary Navigation/i });
    expect(within(nav).getByText('Users')).toBeInTheDocument();
    expect(within(nav).getByText('Invitations')).toBeInTheDocument();
    expect(within(nav).getByText('SLA Policies')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Sign out/i }));
    await waitFor(() => {
      expect(getStoredToken()).toBeNull();
    });
    expect(await screen.findByRole('heading', { name: /Sign in to NectarDesk/i })).toBeInTheDocument();
  });
});
