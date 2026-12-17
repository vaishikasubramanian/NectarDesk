import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  getAiCategorySuggestion,
  refreshAiCategorySuggestion,
} from '../api/ai';
import * as aiApi from '../api/ai';
import * as attachmentsApi from '../api/attachments';
import * as authApi from '../api/auth';
import { apiClient, clearStoredToken, setStoredToken } from '../api/client';
import * as crmApi from '../api/crm';
import * as ticketsApi from '../api/tickets';
import { AiCopilotCard } from '../components/ai/AiCopilotCard';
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

vi.mock('../api/ai', async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    getAiCategorySuggestion: vi.fn((ticketId) => actual.getAiCategorySuggestion(ticketId)),
    refreshAiCategorySuggestion: vi.fn((ticketId, body) =>
      actual.refreshAiCategorySuggestion(ticketId, body),
    ),
    getAiPrioritySuggestion: vi.fn((ticketId) => actual.getAiPrioritySuggestion(ticketId)),
    refreshAiPrioritySuggestion: vi.fn((ticketId, body) =>
      actual.refreshAiPrioritySuggestion(ticketId, body),
    ),
    getAiSentiment: vi.fn((ticketId) => actual.getAiSentiment(ticketId)),
    refreshAiSentiment: vi.fn((ticketId, body) => actual.refreshAiSentiment(ticketId, body)),
    reviewAiSentiment: vi.fn((ticketId, body) => actual.reviewAiSentiment(ticketId, body)),
    getAiReplySuggestion: vi.fn((ticketId) => actual.getAiReplySuggestion(ticketId)),
    regenerateAiReplySuggestion: vi.fn((ticketId, body) =>
      actual.regenerateAiReplySuggestion(ticketId, body),
    ),
  };
});

function makeUser(role, overrides = {}) {
  return {
    id: 31,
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

function makeStaffTicket(overrides = {}) {
  return {
    id: 201,
    title: 'Double billing charge on invoice',
    description: 'Corporate credit card billed twice on March renewal.',
    category: 'General',
    priority: 'High',
    status: 'Open',
    version: 3,
    company_id: 5,
    contact_id: 44,
    created_by_user_id: 10,
    assigned_to_id: 31,
    sla_policy_id: 2,
    company: { id: 5, name: 'Acme Corp' },
    contact: { id: 44, full_name: 'Alice Customer', email: 'alice@acme.test' },
    assigned_to_user: { id: 31, full_name: 'Bob Agent', role: USER_ROLES.SUPPORT_AGENT },
    first_response_due_at: '2026-12-16T12:00:00Z',
    resolution_due_at: '2026-12-17T12:00:00Z',
    sla_paused_at: null,
    first_responded_at: null,
    resolved_at: null,
    closed_at: null,
    created_at: '2026-12-16T08:00:00Z',
    updated_at: '2026-12-16T09:00:00Z',
    first_response_target_minutes: 240,
    resolution_target_minutes: 1440,
    waiting_paused_seconds: 0,
    resolved_paused_seconds: 0,
    first_response_breached_at: null,
    resolution_breached_at: null,
    first_response_breach_notified_at: null,
    resolution_breach_notified_at: null,
    escalated_at: null,
    ai_predicted_category: 'Billing',
    ai_predicted_priority: 'Urgent',
    ai_category_confidence: 0.84,
    ai_priority_confidence: 0.78,
    ai_classification_source: 'ml_model',
    ai_priority_classification_source: 'ml_model',
    ai_sentiment_label: 'Negative',
    ai_sentiment_score: -0.55,
    is_urgent_or_angry: false,
    ai_category_reviewed: false,
    ai_priority_reviewed: false,
    ai_sentiment_reviewed: false,
    ai_category_overridden: false,
    ai_priority_overridden: false,
    ai_sentiment_overridden: false,
    ...overrides,
  };
}

function renderTicketDetail(user) {
  setStoredToken('valid-jwt');
  authApi.fetchCurrentUser.mockResolvedValueOnce(user);
  return render(
    <MemoryRouter initialEntries={['/tickets/201']}>
      <AuthProvider>
        <AppRouter />
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe('Stage AI-1.3: Frontend AI Category Insights & Review UX', () => {
  beforeEach(() => {
    clearStoredToken();
    vi.clearAllMocks();
    ticketsApi.listTicketComments.mockResolvedValue({ items: [], total: 0, limit: 50, offset: 0 });
    attachmentsApi.listTicketAttachments.mockResolvedValue({
      items: [],
      total: 0,
      limit: 50,
      offset: 0,
    });
    crmApi.listSupportAgents.mockResolvedValue({ items: [], total: 0, limit: 100, offset: 0 });
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('ai.js wrappers hit exact backend GET and POST endpoints', async () => {
    const getSpy = vi.spyOn(apiClient, 'get').mockResolvedValueOnce({ data: { ticket_id: 9 } });
    const postSpy = vi.spyOn(apiClient, 'post').mockResolvedValueOnce({ data: { ticket_id: 9 } });

    await getAiCategorySuggestion(9);
    expect(getSpy).toHaveBeenCalledWith('/ai/tickets/9/categorize');

    await refreshAiCategorySuggestion(9, { version: 4 });
    expect(postSpy).toHaveBeenCalledWith('/ai/tickets/9/categorize', { version: 4 });
  });

  it('never renders AI metadata or invokes AI endpoints for Customers', async () => {
    ticketsApi.getTicketDetail.mockResolvedValueOnce({
      id: 201,
      title: 'Cannot sign in',
      description: 'Need help accessing account.',
      category: 'General',
      priority: 'Medium',
      status: 'Open',
      version: 1,
      company_id: 5,
      contact_id: 44,
      created_by_user_id: 10,
      assigned_to_id: 31,
      company: { id: 5, name: 'Acme Corp' },
      contact: { id: 44, full_name: 'Alice Customer' },
      assigned_to_user: { id: 31, full_name: 'Bob Agent', role: USER_ROLES.SUPPORT_AGENT },
      first_response_due_at: '2026-12-16T12:00:00Z',
      resolution_due_at: '2026-12-17T12:00:00Z',
      sla_paused_at: null,
      first_responded_at: null,
      resolved_at: null,
      closed_at: null,
      created_at: '2026-12-16T08:00:00Z',
      updated_at: '2026-12-16T09:00:00Z',
      first_response_target_minutes: 480,
      resolution_target_minutes: 2880,
      waiting_paused_seconds: 0,
      resolved_paused_seconds: 0,
    });

    renderTicketDetail(makeUser(USER_ROLES.CUSTOMER));

    expect(await screen.findByText(/Cannot sign in/i)).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: /AI Copilot/i })).not.toBeInTheDocument();
    expect(screen.queryByText(/Heuristic Confidence/i)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Refresh Category AI Suggestion/i })).not.toBeInTheDocument();
    expect(aiApi.getAiCategorySuggestion).not.toHaveBeenCalled();
    expect(aiApi.getAiPrioritySuggestion).not.toHaveBeenCalled();
    expect(aiApi.getAiSentiment).not.toHaveBeenCalled();
    expect(aiApi.getAiReplySuggestion).not.toHaveBeenCalled();

    // Defensive component guard even if rendered standalone with isStaff=false
    const { container } = render(
      <AiCopilotCard ticket={makeStaffTicket()} isStaff={false} />,
    );
    expect(container.firstChild).toBeNull();
  });

  it('displays ML vs Keyword Fallback distinction, heuristic disclaimer, and review badges for staff', async () => {
    ticketsApi.getTicketDetail.mockResolvedValueOnce(
      makeStaffTicket({
        ai_predicted_category: 'Billing',
        ai_category_confidence: 0.84,
        ai_classification_source: 'ml_model',
        ai_category_reviewed: false,
      }),
    );

    renderTicketDetail(makeUser(USER_ROLES.SUPPORT_AGENT));

    const aiRegion = await screen.findByRole('region', { name: /AI Copilot/i });
    expect(within(aiRegion).getByText('Billing')).toBeInTheDocument();
    expect(within(aiRegion).getByText('Urgent')).toBeInTheDocument();
    expect(within(aiRegion).getByText(/84% heuristic score/i)).toBeInTheDocument();
    expect(within(aiRegion).getByText(/not a calibrated probability/i)).toBeInTheDocument();
    expect(within(aiRegion).getAllByText('TF-IDF + Logistic Regression').length).toBeGreaterThanOrEqual(1);
    expect(within(aiRegion).getAllByText('Pending Staff Review').length).toBeGreaterThanOrEqual(1);

    // Direct card test for low-confidence keyword fallback & overridden badge
    render(
      <AiCopilotCard
        ticket={makeStaffTicket({
          category: 'Technical',
          ai_predicted_category: 'General',
          ai_category_confidence: 0.25,
          ai_classification_source: 'fallback_rules',
          ai_category_reviewed: true,
          ai_category_overridden: true,
        })}
        isStaff
      />,
    );
    expect(screen.getByText('Keyword Fallback Rules')).toBeInTheDocument();
    expect(screen.getByText('Overridden by Staff')).toBeInTheDocument();
    expect(screen.getByText(/Low confidence — verify manually/i)).toBeInTheDocument();
  });

  it('fetches non-persisted GET suggestion when ai_predicted_category is null and isolates GET failures', async () => {
    const user = userEvent.setup();
    ticketsApi.getTicketDetail.mockResolvedValueOnce(
      makeStaffTicket({
        ai_predicted_category: null,
        ai_category_confidence: null,
        ai_classification_source: null,
      }),
    );
    aiApi.getAiCategorySuggestion.mockRejectedValueOnce({
      response: {
        status: 500,
        data: { error: { code: 'AI_TEMP_UNAVAILABLE', message: 'Temporary AI error.' } },
      },
    });

    renderTicketDetail(makeUser(USER_ROLES.TEAM_LEAD));

    // Main ticket stays visible while error appears only inside AI card with retry button
    expect(await screen.findByText(/Double billing charge on invoice/i)).toBeInTheDocument();
    const aiRegion = screen.getByRole('region', { name: /AI Copilot/i });
    expect(within(aiRegion).getByRole('alert')).toHaveTextContent('Temporary AI error.');
    expect(aiApi.getAiCategorySuggestion).toHaveBeenCalledWith(201);

    aiApi.getAiCategorySuggestion.mockResolvedValueOnce({
      ticket_id: 201,
      version: 3,
      current_category: 'General',
      predicted_category: 'Billing',
      confidence: 0.48,
      source: 'fallback_rules',
      is_low_confidence: true,
      persisted: false,
      ai_category_reviewed: false,
      ai_category_overridden: false,
    });

    await user.click(within(aiRegion).getByRole('button', { name: /Retry Category AI lookup/i }));
    expect(
      await within(aiRegion).findByText(/Live preview \(not yet persisted on this ticket\)/i),
    ).toBeInTheDocument();
    expect(within(aiRegion).getByText('Keyword Fallback Rules')).toBeInTheDocument();
  });

  it('applies suggested category and confirms current category using PATCH with ticket version', async () => {
    const user = userEvent.setup();
    const initial = makeStaffTicket({
      category: 'General',
      version: 3,
      ai_predicted_category: 'Billing',
      ai_category_reviewed: false,
      ai_category_overridden: false,
    });
    ticketsApi.getTicketDetail.mockResolvedValueOnce(initial);

    renderTicketDetail(makeUser(USER_ROLES.ADMIN));

    const aiRegion = await screen.findByRole('region', { name: /AI Copilot/i });
    const titleInput = screen.getByLabelText(/^Title$/i);
    await user.clear(titleInput);
    await user.type(titleInput, 'Draft unsaved title');

    // 1. Apply Suggested Category -> sends PATCH { version: 3, category: 'Billing' }
    ticketsApi.updateTicket.mockResolvedValueOnce(
      makeStaffTicket({
        category: 'Billing',
        version: 4,
        ai_predicted_category: 'Billing',
        ai_category_reviewed: true,
        ai_category_overridden: false,
      }),
    );

    await user.click(
      within(aiRegion).getByRole('button', { name: /Apply Suggested Category \(Billing\)/i }),
    );
    expect(ticketsApi.updateTicket).toHaveBeenCalledWith(201, {
      version: 3,
      category: 'Billing',
    });
    expect(await within(aiRegion).findByText('Accepted by Staff')).toBeInTheDocument();
    // Unrelated draft edit preserved while editCategory synced
    expect(screen.getByLabelText(/^Title$/i)).toHaveValue('Draft unsaved title');
    expect(screen.getByLabelText(/^Category$/i)).toHaveValue('Billing');

    // 2. Confirm Current Category standalone check on an unreviewed ticket
    const confirmSpy = vi.fn();
    render(
      <AiCopilotCard
        ticket={makeStaffTicket({
          category: 'Account',
          version: 5,
          ai_predicted_category: 'Billing',
          ai_category_reviewed: false,
        })}
        isStaff
        onConfirmCategory={confirmSpy}
      />,
    );
    await user.click(screen.getByRole('button', { name: /Confirm Current Category \(Account\)/i }));
    expect(confirmSpy).toHaveBeenCalledTimes(1);
  });

  it('refreshes AI suggestion via POST, preserves unsaved edits, handles 409 conflict, and locks when Closed', async () => {
    const user = userEvent.setup();
    ticketsApi.getTicketDetail.mockResolvedValueOnce(
      makeStaffTicket({
        category: 'General',
        version: 3,
        ai_predicted_category: 'Billing',
      }),
    );

    renderTicketDetail(makeUser(USER_ROLES.TEAM_LEAD));

    const aiRegion = await screen.findByRole('region', { name: /AI Copilot/i });
    const descInput = screen.getByLabelText(/^Description$/i);
    await user.clear(descInput);
    await user.type(descInput, 'Edited description stays intact');

    // First refresh succeeds -> v4, keeps category 'General' untouched
    aiApi.refreshAiCategorySuggestion.mockResolvedValueOnce({
      ticket_id: 201,
      version: 4,
      current_category: 'General',
      predicted_category: 'Account',
      confidence: 0.72,
      source: 'ml_model',
      is_low_confidence: false,
      persisted: true,
      ai_category_reviewed: false,
      ai_category_overridden: false,
    });

    await user.click(within(aiRegion).getByRole('button', { name: /Refresh Category AI Suggestion/i }));
    expect(aiApi.refreshAiCategorySuggestion).toHaveBeenCalledWith(201, { version: 3 });
    expect(await within(aiRegion).findByText('Account')).toBeInTheDocument();
    expect(screen.getByLabelText(/^Description$/i)).toHaveValue('Edited description stays intact');
    expect(screen.getByLabelText(/^Category$/i)).toHaveValue('General');

    // Second refresh hits 409 STALE_VERSION -> triggers ConflictBanner without losing edits
    aiApi.refreshAiCategorySuggestion.mockRejectedValueOnce({
      response: {
        status: 409,
        data: { error: { code: 'STALE_VERSION', message: 'Ticket modified concurrently.' } },
      },
    });
    await user.click(within(aiRegion).getByRole('button', { name: /Refresh Category AI Suggestion/i }));
    expect(await screen.findByText(/Concurrent Update Detected \(409\)/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/^Description$/i)).toHaveValue('Edited description stays intact');

    // Closed ticket disables/hides mutating AI controls
    render(
      <AiCopilotCard
        ticket={makeStaffTicket({ status: 'Closed', ai_category_reviewed: true })}
        isStaff
        onApplyCategory={vi.fn()}
        onConfirmCategory={vi.fn()}
        onRefreshCategory={vi.fn()}
      />,
    );
    expect(screen.getByText(/Closed tickets cannot be modified/i)).toBeInTheDocument();
  });

  it('supports priority review, sentiment override/lock, reply draft insertion without auto-send, and AI info disclosure', async () => {
    const user = userEvent.setup();
    ticketsApi.getTicketDetail.mockResolvedValueOnce(
      makeStaffTicket({
        category: 'Account',
        priority: 'Medium',
        version: 3,
        ai_predicted_priority: 'Urgent',
        ai_priority_confidence: 0.89,
        ai_priority_classification_source: 'ml_model',
        ai_priority_reviewed: false,
        ai_sentiment_label: 'Negative',
        ai_sentiment_score: -0.62,
        is_urgent_or_angry: false,
        ai_sentiment_reviewed: false,
      }),
    );
    aiApi.getAiSentiment.mockResolvedValueOnce({
      ticket_id: 201,
      version: 4,
      sentiment_label: 'Negative',
      sentiment_score: -0.62,
      is_urgent_or_angry: false,
      source: null,
      is_low_confidence: false,
      persisted: true,
      analyzed_source: 'customer_comment',
      analyzed_comment_id: 901,
      ai_sentiment_reviewed: false,
      ai_sentiment_overridden: false,
    });
    aiApi.getAiReplySuggestion.mockResolvedValueOnce({
      ticket_id: 201,
      version: 5,
      draft_body: 'Hello Alice,\n\nPlease clear the SSO metadata cache and retry.',
      source: 'tfidf_similarity',
      is_draft_only: true,
      fallback_reason: null,
      analyzed_query_source: 'ticket_body_and_customer_comment',
      similar_tickets: [
        {
          ticket_id: 118,
          title: 'SAML metadata mismatch after renewal',
          status: 'Resolved',
          similarity_score: 0.64,
          resolved_at: '2026-12-10T10:00:00Z',
          resolution_reply_excerpt: 'Re-upload active X.509 certificate under Security -> SSO.',
        },
      ],
    });

    renderTicketDetail(makeUser(USER_ROLES.SUPPORT_AGENT));

    const aiRegion = await screen.findByRole('region', { name: /AI Copilot/i });
    const titleInput = screen.getByLabelText(/^Title$/i);
    await user.clear(titleInput);
    await user.type(titleInput, 'Unsaved title preserved across copilot actions');

    // 1. Apply Suggested Priority -> calls PATCH /tickets/{id} with priority and keeps title draft
    ticketsApi.updateTicket.mockResolvedValueOnce(
      makeStaffTicket({
        category: 'Account',
        priority: 'Urgent',
        version: 4,
        ai_predicted_priority: 'Urgent',
        ai_priority_reviewed: true,
        ai_priority_overridden: false,
      }),
    );
    await user.click(
      within(aiRegion).getByRole('button', { name: /Apply Suggested Priority \(Urgent\)/i }),
    );
    expect(ticketsApi.updateTicket).toHaveBeenCalledWith(201, {
      version: 3,
      priority: 'Urgent',
    });
    expect(screen.getByLabelText(/^Priority$/i)).toHaveValue('Urgent');
    expect(screen.getByLabelText(/^Title$/i)).toHaveValue(
      'Unsaved title preserved across copilot actions',
    );

    // 2. Expand Customer Sentiment -> lazy-loads GET /sentiment and allows PATCH review, locking POST refresh
    await user.click(within(aiRegion).getByRole('button', { name: /Customer Sentiment/i }));
    expect(await within(aiRegion).findByText('Latest Customer Reply')).toBeInTheDocument();

    aiApi.reviewAiSentiment.mockResolvedValueOnce({
      ticket_id: 201,
      version: 5,
      sentiment_label: 'Angry',
      sentiment_score: -0.62,
      is_urgent_or_angry: true,
      source: null,
      is_low_confidence: false,
      persisted: true,
      analyzed_source: 'customer_comment',
      analyzed_comment_id: 901,
      ai_sentiment_reviewed: true,
      ai_sentiment_overridden: true,
    });
    await user.selectOptions(within(aiRegion).getByLabelText(/Reviewed Sentiment/i), 'Angry');
    await user.click(within(aiRegion).getByLabelText(/Flag as Urgent \/ Angry/i));
    await user.click(within(aiRegion).getByRole('button', { name: /Save Sentiment Review/i }));

    expect(aiApi.reviewAiSentiment).toHaveBeenCalledWith(201, {
      version: 4,
      sentiment_label: 'Angry',
      is_urgent_or_angry: true,
    });
    expect(
      await within(aiRegion).findByText(/Reviewed by staff — automatic customer-reply/i),
    ).toBeInTheDocument();
    expect(
      within(aiRegion).queryByRole('button', { name: /Refresh Sentiment Analysis/i }),
    ).not.toBeInTheDocument();

    // 3. Expand Suggested Reply -> loads draft + sanitized references, inserts WITHOUT auto-sending
    await user.click(within(aiRegion).getByRole('button', { name: /Suggested Reply/i }));
    expect(
      await within(aiRegion).findByText(/#118 · SAML metadata mismatch after renewal/i),
    ).toBeInTheDocument();
    expect(within(aiRegion).getByText(/0\.64 heuristic similarity/i)).toBeInTheDocument();

    await user.click(within(aiRegion).getByRole('button', { name: /Insert into Reply Composer/i }));
    expect(ticketsApi.addTicketComment).not.toHaveBeenCalled();

    const composer = screen.getByRole('textbox', { name: /Public Reply/i });
    expect(composer).toHaveValue(
      'Hello Alice,\n\nPlease clear the SSO metadata cache and retry.',
    );

    // Since composer now has text, Copilot protects existing edits with Replace / Append actions
    expect(
      within(aiRegion).getByRole('button', { name: /Replace Composer Draft/i }),
    ).toBeInTheDocument();
    expect(
      within(aiRegion).getByRole('button', { name: /Append Draft to Composer/i }),
    ).toBeInTheDocument();

    // 4. Expand AI Information section
    await user.click(within(aiRegion).getByRole('button', { name: /AI Information/i }));
    expect(
      await within(aiRegion).findByText(/Uncalibrated Heuristic Scores/i),
    ).toBeInTheDocument();
  });
});
