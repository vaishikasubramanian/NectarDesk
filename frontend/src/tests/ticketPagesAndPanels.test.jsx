import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import * as attachmentsApi from '../api/attachments';
import * as authApi from '../api/auth';
import { clearStoredToken, setStoredToken } from '../api/client';
import * as crmApi from '../api/crm';
import * as ticketsApi from '../api/tickets';
import { AttachmentPanel } from '../components/tickets/AttachmentPanel';
import { CommentThread } from '../components/tickets/CommentThread';
import { USER_ROLES } from '../constants/roles';
import { AuthProvider } from '../context/AuthContext';
import { AppRouter } from '../routes/AppRouter';

vi.mock('../api/auth', () => ({
  loginRequest: vi.fn(),
  registerCustomerRequest: vi.fn(),
  fetchCurrentUser: vi.fn(),
}));

vi.mock('../api/tickets', () => ({
  listTickets: vi.fn(),
  createTicket: vi.fn(),
  getTicketDetail: vi.fn(),
  updateTicket: vi.fn(),
  transitionTicketStatus: vi.fn(),
  reopenTicket: vi.fn(),
  assignTicket: vi.fn(),
  listTicketComments: vi.fn(),
  addTicketComment: vi.fn(),
}));

vi.mock('../api/attachments', async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    listTicketAttachments: vi.fn(),
    uploadTicketAttachment: vi.fn(),
    downloadAttachment: vi.fn(),
  };
});

vi.mock('../api/crm', () => ({
  listCompanies: vi.fn(),
  listContacts: vi.fn(),
  listSupportAgents: vi.fn(),
}));

function makeUser(role, overrides = {}) {
  return {
    id: 21,
    full_name: `Test ${role}`,
    email: `${role.toLowerCase().replace(/\s+/g, '-')}@nectardesk.test`,
    role,
    company_id: role === USER_ROLES.CUSTOMER ? 5 : null,
    is_active: true,
    is_available_for_assignment: role === USER_ROLES.SUPPORT_AGENT,
    created_at: '2026-12-16T00:00:00Z',
    ...overrides,
  };
}

function makeCustomerTicket(overrides = {}) {
  return {
    id: 101,
    title: 'Cannot export invoice PDF',
    description: 'Export fails with a 500 response on billing reports.',
    category: 'Billing',
    priority: 'High',
    status: 'Open',
    version: 2,
    company_id: 5,
    contact_id: 44,
    assigned_to_id: 8,
    company: { id: 5, name: 'Acme Corp' },
    contact: { id: 44, full_name: 'Alice Customer', job_title: 'Billing Lead' },
    assigned_to_user: { id: 8, full_name: 'Bob Agent', role: USER_ROLES.SUPPORT_AGENT },
    first_response_due_at: '2026-12-16T12:00:00Z',
    resolution_due_at: '2026-12-17T12:00:00Z',
    first_responded_at: null,
    resolved_at: null,
    closed_at: null,
    sla_paused_at: null,
    reopened_at: null,
    created_at: '2026-12-16T08:00:00Z',
    updated_at: '2026-12-16T09:00:00Z',
    ...overrides,
  };
}

function makeStaffTicket(overrides = {}) {
  return {
    ...makeCustomerTicket(),
    contact: {
      id: 44,
      full_name: 'Alice Customer',
      email: 'alice.private@acme.test',
      job_title: 'Billing Lead',
    },
    ai_predicted_category: 'Billing',
    ai_predicted_priority: 'Urgent',
    sentiment_score: -0.75,
    sentiment_label: 'Negative',
    is_urgent_or_angry: true,
    first_response_breached_at: '2026-12-16T12:05:00Z',
    resolution_breached_at: null,
    escalated_at: '2026-12-16T12:05:00Z',
    sla_total_paused_minutes: 0,
    ...overrides,
  };
}

function renderAppAt(initialEntries, user) {
  setStoredToken('valid-jwt');
  authApi.fetchCurrentUser.mockResolvedValueOnce(user);
  return render(
    <MemoryRouter initialEntries={initialEntries}>
      <AuthProvider>
        <AppRouter />
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe('Ticket Pages & Panels (Sub-checkpoint 6.2.B)', () => {
  beforeEach(() => {
    clearStoredToken();
    vi.resetAllMocks();
  });

  describe('TicketsListPage', () => {
    it('renders Customer ticket queue without staff-only filters and preserves New Ticket action', async () => {
      const customer = makeUser(USER_ROLES.CUSTOMER);
      ticketsApi.listTickets.mockResolvedValueOnce({
        items: [makeCustomerTicket()],
        total: 1,
        limit: 20,
        offset: 0,
      });

      renderAppAt(['/tickets'], customer);

      expect(await screen.findByRole('heading', { name: 'My Company Tickets' })).toBeInTheDocument();
      const rows = await screen.findAllByText(/Cannot export invoice PDF/i);
      expect(rows.length).toBeGreaterThanOrEqual(1);
      expect(
        within(screen.getByRole('main')).getByRole('link', { name: /New Ticket/i }),
      ).toHaveAttribute('href', '/tickets/new');

      expect(screen.queryByLabelText(/SLA Breach/i)).not.toBeInTheDocument();
      expect(screen.queryByLabelText(/Urgent \/ Angry only/i)).not.toBeInTheDocument();
      expect(screen.queryByLabelText(/Unassigned only/i)).not.toBeInTheDocument();
      expect(screen.queryByLabelText(/^Company$/i)).not.toBeInTheDocument();
      expect(crmApi.listCompanies).not.toHaveBeenCalled();

      expect(ticketsApi.listTickets).toHaveBeenCalledWith(
        expect.objectContaining({ limit: 20, offset: 0 }),
        USER_ROLES.CUSTOMER,
      );
    });

    it('renders staff filters for Team Lead and paginates to the next page', async () => {
      const user = userEvent.setup();
      const lead = makeUser(USER_ROLES.TEAM_LEAD);
      crmApi.listCompanies.mockResolvedValueOnce({
        items: [{ id: 5, name: 'Acme Corp' }],
        total: 1,
      });
      ticketsApi.listTickets
        .mockResolvedValueOnce({
          items: [makeStaffTicket()],
          total: 25,
          limit: 20,
          offset: 0,
        })
        .mockResolvedValueOnce({
          items: [makeStaffTicket({ id: 102, title: 'Page 2 Ticket' })],
          total: 25,
          limit: 20,
          offset: 20,
        });

      renderAppAt(['/tickets'], lead);

      expect(await screen.findByRole('heading', { name: 'Support Ticket Queue' })).toBeInTheDocument();
      expect(screen.getByLabelText(/SLA Breach/i)).toBeInTheDocument();
      expect(screen.getByLabelText(/Urgent \/ Angry only/i)).toBeInTheDocument();
      expect(screen.getByLabelText(/Unassigned only/i)).toBeInTheDocument();
      expect(screen.getByLabelText(/^Company$/i)).toBeInTheDocument();

      const nextButton = await screen.findByRole('button', { name: /^Next$/i });
      await user.click(nextButton);

      const page2Rows = await screen.findAllByText(/Page 2 Ticket/i);
      expect(page2Rows.length).toBeGreaterThanOrEqual(1);
      expect(ticketsApi.listTickets).toHaveBeenLastCalledWith(
        expect.objectContaining({ limit: 20, offset: 20 }),
        USER_ROLES.TEAM_LEAD,
      );
    });
  });

  describe('CreateTicketPage', () => {
    it('allows Customer to submit a ticket without contact_id and navigates to detail', async () => {
      const user = userEvent.setup();
      const customer = makeUser(USER_ROLES.CUSTOMER);
      const created = makeCustomerTicket({ id: 205, title: 'SSO login loop' });
      ticketsApi.createTicket.mockResolvedValueOnce(created);
      ticketsApi.getTicketDetail.mockResolvedValueOnce(created);
      ticketsApi.listTicketComments.mockResolvedValueOnce({ items: [], total: 0 });
      attachmentsApi.listTicketAttachments.mockResolvedValueOnce({ items: [], total: 0 });

      renderAppAt(['/tickets/new'], customer);

      expect(await screen.findByRole('heading', { name: 'Create Support Ticket' })).toBeInTheDocument();
      expect(crmApi.listCompanies).not.toHaveBeenCalled();
      expect(crmApi.listContacts).not.toHaveBeenCalled();
      expect(screen.queryByLabelText(/^Contact/i)).not.toBeInTheDocument();

      await user.type(screen.getByLabelText(/^Subject/i), 'SSO login loop');
      await user.selectOptions(screen.getByLabelText(/^Category/i), 'Account');
      await user.selectOptions(screen.getByLabelText(/^Priority/i), 'Urgent');
      await user.type(
        screen.getByLabelText(/^Description/i),
        'Users are redirected repeatedly when authenticating via SAML.',
      );
      await user.click(screen.getByRole('button', { name: /Submit Ticket/i }));

      await waitFor(() => {
        expect(ticketsApi.createTicket).toHaveBeenCalledWith(
          {
            title: 'SSO login loop',
            description: 'Users are redirected repeatedly when authenticating via SAML.',
            category: 'Account',
            priority: 'Urgent',
            contact_id: undefined,
            company_id: undefined,
          },
          USER_ROLES.CUSTOMER,
        );
      });

      expect(await screen.findByRole('heading', { name: /Ticket #205/i })).toBeInTheDocument();
    });

    it('loads active companies and contacts for Team Lead and submits contact_id', async () => {
      const user = userEvent.setup();
      const lead = makeUser(USER_ROLES.TEAM_LEAD);
      crmApi.listCompanies.mockResolvedValueOnce({
        items: [{ id: 5, name: 'Acme Corp' }],
        total: 1,
      });
      crmApi.listContacts.mockResolvedValueOnce({
        items: [{ id: 44, company_id: 5, full_name: 'Alice Customer', email: 'alice@acme.test' }],
        total: 1,
      });
      const created = makeStaffTicket({ id: 309, title: 'Webhook retry timeout' });
      ticketsApi.createTicket.mockResolvedValueOnce(created);
      ticketsApi.getTicketDetail.mockResolvedValueOnce(created);
      ticketsApi.listTicketComments.mockResolvedValueOnce({ items: [], total: 0 });
      attachmentsApi.listTicketAttachments.mockResolvedValueOnce({ items: [], total: 0 });

      renderAppAt(['/tickets/new'], lead);

      const contactSelect = await screen.findByLabelText(/^Contact/i);
      await waitFor(() => {
        expect(within(contactSelect).getByRole('option', { name: /Alice Customer/i })).toBeInTheDocument();
      });

      await user.selectOptions(contactSelect, '44');
      await user.type(screen.getByLabelText(/^Subject/i), 'Webhook retry timeout');
      await user.type(
        screen.getByLabelText(/^Description/i),
        'Outbound delivery fails after 30 seconds for large payloads.',
      );
      await user.click(screen.getByRole('button', { name: /Submit Ticket/i }));

      await waitFor(() => {
        expect(ticketsApi.createTicket).toHaveBeenCalledWith(
          expect.objectContaining({
            contact_id: '44',
            title: 'Webhook retry timeout',
            priority: 'Medium',
          }),
          USER_ROLES.TEAM_LEAD,
        );
      });

      expect(await screen.findByRole('heading', { name: /Ticket #309/i })).toBeInTheDocument();
    });
  });

  describe('TicketDetailPage', () => {
    it('enforces Customer privacy and refreshes to Closed when reopen window expires (422 REOPEN_WINDOW_EXPIRED)', async () => {
      const user = userEvent.setup();
      const customer = makeUser(USER_ROLES.CUSTOMER);
      const resolvedTicket = makeCustomerTicket({
        status: 'Resolved',
        version: 4,
        resolved_at: '2026-12-01T10:00:00Z',
      });
      const autoClosedTicket = makeCustomerTicket({
        status: 'Closed',
        version: 5,
        resolved_at: '2026-12-01T10:00:00Z',
        closed_at: '2026-12-16T09:30:00Z',
      });

      ticketsApi.getTicketDetail
        .mockResolvedValueOnce(resolvedTicket)
        .mockResolvedValueOnce(autoClosedTicket);
      ticketsApi.listTicketComments.mockResolvedValue({
        items: [
          {
            id: 1,
            ticket_id: 101,
            author_id: 8,
            author: { id: 8, full_name: 'Bob Agent', role: USER_ROLES.SUPPORT_AGENT },
            body: 'Public fix applied.',
            is_internal: false,
            created_at: '2026-12-16T09:00:00Z',
          },
        ],
        total: 1,
      });
      attachmentsApi.listTicketAttachments.mockResolvedValue({ items: [], total: 0 });
      ticketsApi.reopenTicket.mockRejectedValueOnce({
        response: {
          status: 422,
          data: {
            error: {
              code: 'REOPEN_WINDOW_EXPIRED',
              message: 'Resolved ticket reopen window expired and was closed.',
            },
          },
        },
      });

      renderAppAt(['/tickets/101'], customer);

      expect(await screen.findByText('Public fix applied.')).toBeInTheDocument();
      expect(screen.queryByText(/Internal Note/i)).not.toBeInTheDocument();
      expect(screen.queryByLabelText(/Internal note/i)).not.toBeInTheDocument();
      expect(screen.queryByText(/Staff SLA & Escalation/i)).not.toBeInTheDocument();
      expect(screen.queryByText(/Manual Assignment/i)).not.toBeInTheDocument();
      expect(screen.queryByText(/alice\.private@acme\.test/i)).not.toBeInTheDocument();
      expect(crmApi.listSupportAgents).not.toHaveBeenCalled();

      await user.type(screen.getByLabelText(/Reason for reopening/i), 'Issue came back today');
      await user.click(screen.getByRole('button', { name: /Reopen Ticket/i }));

      expect(await screen.findByText(/REOPEN_WINDOW_EXPIRED/i)).toBeInTheDocument();
      expect(
        await screen.findByText(/This ticket is Closed and no longer accepts new replies\./i),
      ).toBeInTheDocument();
      expect(ticketsApi.getTicketDetail).toHaveBeenCalledTimes(2);
    });

    it('hides Manual Assignment from Support Agent and never calls listSupportAgents', async () => {
      const agent = makeUser(USER_ROLES.SUPPORT_AGENT, { id: 8 });
      ticketsApi.getTicketDetail.mockResolvedValueOnce(makeStaffTicket());
      ticketsApi.listTicketComments.mockResolvedValueOnce({ items: [], total: 0 });
      attachmentsApi.listTicketAttachments.mockResolvedValueOnce({ items: [], total: 0 });

      renderAppAt(['/tickets/101'], agent);

      expect(await screen.findByText(/Staff SLA & Escalation/i)).toBeInTheDocument();
      expect(screen.getByText(/alice\.private@acme\.test/i)).toBeInTheDocument();
      expect(screen.queryByRole('heading', { name: /Manual Assignment/i })).not.toBeInTheDocument();
      expect(crmApi.listSupportAgents).not.toHaveBeenCalled();
    });

    it('allows Team Lead manual assignment by user ID without calling Admin-only listSupportAgents', async () => {
      const user = userEvent.setup();
      const lead = makeUser(USER_ROLES.TEAM_LEAD);
      const initialTicket = makeStaffTicket({ version: 2, assigned_to_id: 8 });
      const reassignedTicket = makeStaffTicket({
        version: 3,
        assigned_to_id: 14,
        assigned_to_user: { id: 14, full_name: 'Cara Agent', role: USER_ROLES.SUPPORT_AGENT },
      });

      ticketsApi.getTicketDetail.mockResolvedValueOnce(initialTicket);
      ticketsApi.listTicketComments.mockResolvedValueOnce({ items: [], total: 0 });
      attachmentsApi.listTicketAttachments.mockResolvedValueOnce({ items: [], total: 0 });
      ticketsApi.assignTicket.mockResolvedValueOnce(reassignedTicket);

      renderAppAt(['/tickets/101'], lead);

      const agentIdInput = await screen.findByLabelText(/Support Agent User ID/i);
      expect(crmApi.listSupportAgents).not.toHaveBeenCalled();

      await user.clear(agentIdInput);
      await user.type(agentIdInput, '14');
      await user.click(screen.getByRole('button', { name: /Assign Ticket/i }));

      await waitFor(() => {
        expect(ticketsApi.assignTicket).toHaveBeenCalledWith(101, {
          version: 2,
          assigned_to_id: 14,
        });
      });

      expect(await screen.findByText(/Ticket assigned to Cara Agent\./i)).toBeInTheDocument();
    });

    it('populates Support Agent selector for Admin and handles 409 STALE_VERSION without losing edits', async () => {
      const user = userEvent.setup();
      const admin = makeUser(USER_ROLES.ADMIN);
      const initialTicket = makeStaffTicket({ version: 2, title: 'Original server title' });
      const newerTicket = makeStaffTicket({ version: 3, title: 'Updated by someone else' });

      crmApi.listSupportAgents.mockResolvedValueOnce({
        items: [
          { id: 8, full_name: 'Bob Agent', is_available_for_assignment: true },
          { id: 14, full_name: 'Cara Agent', is_available_for_assignment: false },
        ],
        total: 2,
      });
      ticketsApi.getTicketDetail
        .mockResolvedValueOnce(initialTicket)
        .mockResolvedValueOnce(newerTicket);
      ticketsApi.listTicketComments.mockResolvedValue({ items: [], total: 0 });
      attachmentsApi.listTicketAttachments.mockResolvedValue({ items: [], total: 0 });
      ticketsApi.updateTicket.mockRejectedValueOnce({
        response: {
          status: 409,
          data: {
            error: {
              code: 'STALE_VERSION',
              message: 'Ticket version 2 is stale.',
            },
          },
        },
      });

      renderAppAt(['/tickets/101'], admin);

      const agentSelect = await screen.findByLabelText(/^Support Agent$/i);
      await waitFor(() => {
        expect(within(agentSelect).getByRole('option', { name: /Cara Agent/i })).toBeInTheDocument();
      });

      const titleInput = screen.getByLabelText(/^Title$/i);
      await user.clear(titleInput);
      await user.type(titleInput, 'My unsaved edited title');
      await user.click(screen.getByRole('button', { name: /Save Changes/i }));

      expect(await screen.findByText(/Concurrent Update Detected \(409\)/i)).toBeInTheDocument();
      expect(screen.getByLabelText(/^Title$/i)).toHaveValue('My unsaved edited title');

      await user.click(screen.getByRole('button', { name: /Reload latest ticket/i }));

      await waitFor(() => {
        expect(screen.getByLabelText(/^Title$/i)).toHaveValue('Updated by someone else');
      });
      expect(screen.getByText(/v3/)).toBeInTheDocument();
    });
  });

  describe('CommentThread & AttachmentPanel', () => {
    it('allows staff to post internal notes and blocks replies when Closed', async () => {
      const user = userEvent.setup();
      const onCommentCreated = vi.fn().mockResolvedValue(undefined);
      ticketsApi.addTicketComment.mockResolvedValueOnce({
        id: 70,
        ticket_id: 101,
        body: 'Escalating internally to DB team.',
        is_internal: true,
      });

      const { rerender } = render(
        <CommentThread
          ticketId={101}
          ticketStatus="Open"
          userRole={USER_ROLES.SUPPORT_AGENT}
          isCustomer={false}
          comments={[
            {
              id: 69,
              ticket_id: 101,
              author_id: 9,
              author: { id: 9, full_name: 'Lead User', role: USER_ROLES.TEAM_LEAD },
              body: 'Private context note',
              is_internal: true,
              created_at: '2026-12-16T08:30:00Z',
            },
          ]}
          total={1}
          loading={false}
          onCommentCreated={onCommentCreated}
        />,
      );

      expect(screen.getByText('Internal Note')).toBeInTheDocument();
      await user.click(screen.getByLabelText(/Internal note \(visible to staff only\)/i));
      await user.type(screen.getByLabelText(/Private Internal Note/i), 'Escalating internally to DB team.');
      await user.click(screen.getByRole('button', { name: /Add Internal Note/i }));

      await waitFor(() => {
        expect(ticketsApi.addTicketComment).toHaveBeenCalledWith(
          101,
          { body: 'Escalating internally to DB team.', is_internal: true },
          USER_ROLES.SUPPORT_AGENT,
        );
      });
      expect(onCommentCreated).toHaveBeenCalled();

      rerender(
        <CommentThread
          ticketId={101}
          ticketStatus="Closed"
          userRole={USER_ROLES.SUPPORT_AGENT}
          isCustomer={false}
          comments={[]}
          total={0}
          loading={false}
          onCommentCreated={onCommentCreated}
        />,
      );

      expect(
        screen.getByText(/This ticket is Closed and no longer accepts new replies\./i),
      ).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /Send Reply/i })).not.toBeInTheDocument();
    });

    it('uploads and downloads attachments via authenticated helpers', async () => {
      const user = userEvent.setup();
      const onAttachmentUploaded = vi.fn().mockResolvedValue(undefined);
      attachmentsApi.uploadTicketAttachment.mockResolvedValueOnce({
        id: 501,
        original_filename: 'diagnostics.log',
      });
      attachmentsApi.downloadAttachment.mockResolvedValueOnce(undefined);

      render(
        <AttachmentPanel
          ticketId={101}
          ticketStatus="Open"
          isCustomer={false}
          attachments={[
            {
              id: 500,
              original_filename: 'invoice.pdf',
              content_type: 'application/pdf',
              file_size_bytes: 2048,
              created_at: '2026-12-16T08:00:00Z',
            },
          ]}
          loading={false}
          onAttachmentUploaded={onAttachmentUploaded}
        />,
      );

      await user.click(screen.getByRole('button', { name: /^Download$/i }));
      expect(attachmentsApi.downloadAttachment).toHaveBeenCalledWith(500, 'invoice.pdf');

      const logFile = new File(['error line 1'], 'diagnostics.log', { type: 'text/plain' });
      const fileInput = screen.getByLabelText(/Choose attachment file/i);
      await user.upload(fileInput, logFile);
      await user.click(screen.getByRole('button', { name: /Upload file/i }));

      await waitFor(() => {
        expect(attachmentsApi.uploadTicketAttachment).toHaveBeenCalledWith(101, logFile);
      });
      expect(onAttachmentUploaded).toHaveBeenCalled();
    });
  });
});
