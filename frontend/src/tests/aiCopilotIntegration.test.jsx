import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it } from 'vitest';
import { apiClient, clearStoredToken, setStoredToken } from '../api/client';
import { USER_ROLES } from '../constants/roles';
import { SENTIMENT_LABELS } from '../constants/tickets';
import { AuthProvider } from '../context/AuthContext';
import { AppRouter } from '../routes/AppRouter';

function makeResponse(config, status, data) {
  return { data, status, statusText: 'OK', headers: {}, config };
}

function rejectWithError(config, status, code, message) {
  return Promise.reject({
    isAxiosError: true,
    config,
    response: {
      status,
      data: { error: { code, message, details: null } },
    },
  });
}

function installCopilotMockBackend(initialOverrides = {}) {
  const usersByEmail = {
    'customer@acme.test': {
      id: 101,
      company_id: 10,
      full_name: 'Alice Customer',
      email: 'customer@acme.test',
      role: USER_ROLES.CUSTOMER,
      is_active: true,
      is_available_for_assignment: false,
    },
    'agent@nectar.test': {
      id: 201,
      company_id: null,
      full_name: 'Bob Agent',
      email: 'agent@nectar.test',
      role: USER_ROLES.SUPPORT_AGENT,
      is_active: true,
      is_available_for_assignment: true,
    },
    'otheragent@nectar.test': {
      id: 202,
      company_id: null,
      full_name: 'Cara Agent',
      email: 'otheragent@nectar.test',
      role: USER_ROLES.SUPPORT_AGENT,
      is_active: true,
      is_available_for_assignment: true,
    },
    'lead@nectar.test': {
      id: 301,
      company_id: null,
      full_name: 'Dana Lead',
      email: 'lead@nectar.test',
      role: USER_ROLES.TEAM_LEAD,
      is_active: true,
      is_available_for_assignment: false,
    },
    'admin@nectar.test': {
      id: 401,
      company_id: null,
      full_name: 'Evan Admin',
      email: 'admin@nectar.test',
      role: USER_ROLES.ADMIN,
      is_active: true,
      is_available_for_assignment: false,
    },
  };

  const state = {
    ticket: {
      id: 500,
      company_id: 10,
      contact_id: 50,
      created_by_user_id: 101,
      assigned_to_id: 201,
      sla_policy_id: 3,
      title: 'Production SSO failure after certificate rotation',
      description: 'Users receive SAML error 500 when attempting SSO login.',
      category: 'General',
      priority: 'Medium',
      status: 'Open',
      version: 3,
      first_response_due_at: '2026-12-17T16:00:00Z',
      resolution_due_at: '2026-12-19T08:00:00Z',
      sla_paused_at: null,
      first_responded_at: null,
      resolved_at: null,
      closed_at: null,
      created_at: '2026-12-17T08:00:00Z',
      updated_at: '2026-12-17T08:30:00Z',
      first_response_target_minutes: 480,
      resolution_target_minutes: 2880,
      waiting_paused_seconds: 0,
      resolved_paused_seconds: 0,
      first_response_breached_at: null,
      resolution_breached_at: null,
      first_response_breach_notified_at: null,
      resolution_breach_notified_at: null,
      escalated_at: null,
      ai_predicted_category: 'Technical',
      ai_category_confidence: 0.87,
      ai_classification_source: 'ml_model',
      ai_category_reviewed: false,
      ai_category_overridden: false,
      ai_predicted_priority: 'Urgent',
      ai_priority_confidence: 0.91,
      ai_priority_classification_source: 'ml_model',
      ai_priority_reviewed: false,
      ai_priority_overridden: false,
      ai_sentiment_label: 'Angry',
      ai_sentiment_score: -0.82,
      is_urgent_or_angry: true,
      ai_sentiment_reviewed: false,
      ai_sentiment_overridden: false,
      company: { id: 10, name: 'Acme Corp' },
      contact: { id: 50, full_name: 'Alice Customer', email: 'customer@acme.test' },
      assigned_to_user: { id: 201, full_name: 'Bob Agent', role: USER_ROLES.SUPPORT_AGENT },
      ...initialOverrides,
    },
    comments: [],
    attachments: [],
    requests: [],
    failPriorityGetOnce: false,
    failReplyOnce: false,
    forceAiForbidden: false,
    simulateStaleOnNextMutation: false,
    replyMode: 'tfidf_similarity',
  };

  function serializeForRole(role) {
    const t = state.ticket;
    if (role !== USER_ROLES.CUSTOMER) {
      return { ...t };
    }
    // Strictly customer-safe DTO (no AI, sentiment, urgency, or staff contact email)
    return {
      id: t.id,
      company_id: t.company_id,
      contact_id: t.contact_id,
      created_by_user_id: t.created_by_user_id,
      assigned_to_id: t.assigned_to_id,
      title: t.title,
      category: t.category,
      priority: t.priority,
      status: t.status,
      version: t.version,
      first_response_due_at: t.first_response_due_at,
      resolution_due_at: t.resolution_due_at,
      sla_paused_at: t.sla_paused_at,
      first_responded_at: t.first_responded_at,
      resolved_at: t.resolved_at,
      closed_at: t.closed_at,
      created_at: t.created_at,
      updated_at: t.updated_at,
      description: t.description,
      first_response_target_minutes: t.first_response_target_minutes,
      resolution_target_minutes: t.resolution_target_minutes,
      waiting_paused_seconds: t.waiting_paused_seconds,
      resolved_paused_seconds: t.resolved_paused_seconds,
      company: { id: t.company.id, name: t.company.name },
      contact: { id: t.contact.id, full_name: t.contact.full_name },
      assigned_to_user: t.assigned_to_user,
    };
  }

  apiClient.defaults.adapter = async (config) => {
    const method = (config.method || 'get').toUpperCase();
    const rawUrl = config.url || '';
    const path = rawUrl.replace(/^https?:\/\/[^/]+/, '').replace(/^\/api\/v1/, '').split('?')[0];
    state.requests.push({ method, path });

    const authHeader = config.headers?.Authorization || config.headers?.authorization || '';
    const email = authHeader.replace('Bearer jwt-for-', '');
    const caller = usersByEmail[email];
    if (!caller) {
      return rejectWithError(config, 401, 'UNAUTHORIZED', 'Authentication required.');
    }

    if (method === 'GET' && path === '/auth/me') {
      return makeResponse(config, 200, caller);
    }

    if (method === 'GET' && path === '/users') {
      return makeResponse(config, 200, {
        items: [usersByEmail['agent@nectar.test'], usersByEmail['otheragent@nectar.test']],
        total: 2,
        limit: 100,
        offset: 0,
      });
    }

    if (method === 'GET' && path === `/tickets/${state.ticket.id}`) {
      return makeResponse(config, 200, serializeForRole(caller.role));
    }

    if (method === 'GET' && path === `/tickets/${state.ticket.id}/comments`) {
      const visible =
        caller.role === USER_ROLES.CUSTOMER
          ? state.comments.filter((c) => !c.is_internal)
          : state.comments;
      return makeResponse(config, 200, {
        items: visible,
        total: visible.length,
        limit: 50,
        offset: 0,
      });
    }

    if (method === 'POST' && path === `/tickets/${state.ticket.id}/comments`) {
      if (state.ticket.status === 'Closed') {
        return rejectWithError(config, 422, 'TICKET_CLOSED', 'Closed tickets reject comments.');
      }
      const payload = typeof config.data === 'string' ? JSON.parse(config.data) : config.data;
      const created = {
        id: 900 + state.comments.length + 1,
        ticket_id: state.ticket.id,
        author_id: caller.id,
        body: payload.body,
        is_internal: caller.role === USER_ROLES.CUSTOMER ? false : Boolean(payload.is_internal),
        created_at: '2026-12-17T09:15:00Z',
        updated_at: '2026-12-17T09:15:00Z',
        author: { id: caller.id, full_name: caller.full_name, role: caller.role },
      };
      state.comments.push(created);
      if (caller.role !== USER_ROLES.CUSTOMER && !created.is_internal && !state.ticket.first_responded_at) {
        state.ticket.first_responded_at = '2026-12-17T09:15:00Z';
        state.ticket.version += 1;
      }
      return makeResponse(config, 201, created);
    }

    if (method === 'GET' && path === `/tickets/${state.ticket.id}/attachments`) {
      return makeResponse(config, 200, { items: [], total: 0, limit: 50, offset: 0 });
    }

    if (method === 'PATCH' && path === `/tickets/${state.ticket.id}`) {
      const payload = typeof config.data === 'string' ? JSON.parse(config.data) : config.data;
      if (state.simulateStaleOnNextMutation) {
        state.simulateStaleOnNextMutation = false;
        state.ticket.version += 1;
        state.ticket.first_response_due_at = '2026-12-17T09:30:00Z';
        return rejectWithError(
          config,
          409,
          'STALE_VERSION',
          'Ticket has been modified concurrently.',
        );
      }
      if (payload.version !== state.ticket.version) {
        return rejectWithError(config, 409, 'STALE_VERSION', 'Version mismatch.');
      }
      if (payload.category !== undefined) {
        state.ticket.category = payload.category;
        state.ticket.ai_category_reviewed = true;
        state.ticket.ai_category_overridden =
          state.ticket.ai_predicted_category !== null &&
          payload.category !== state.ticket.ai_predicted_category;
      }
      if (payload.priority !== undefined) {
        state.ticket.priority = payload.priority;
        state.ticket.ai_priority_reviewed = true;
        state.ticket.ai_priority_overridden =
          state.ticket.ai_predicted_priority !== null &&
          payload.priority !== state.ticket.ai_predicted_priority;
        if (payload.priority === 'Urgent') {
          state.ticket.sla_policy_id = 1;
          state.ticket.first_response_target_minutes = 60;
          state.ticket.resolution_target_minutes = 240;
          state.ticket.first_response_due_at = '2026-12-17T09:00:00Z';
          state.ticket.resolution_due_at = '2026-12-17T12:00:00Z';
        }
      }
      if (payload.title !== undefined) state.ticket.title = payload.title;
      if (payload.description !== undefined) state.ticket.description = payload.description;
      state.ticket.version += 1;
      return makeResponse(config, 200, serializeForRole(caller.role));
    }

    // AI Endpoints
    if (path.startsWith(`/ai/tickets/${state.ticket.id}/`)) {
      if (caller.role === USER_ROLES.CUSTOMER || state.forceAiForbidden) {
        return rejectWithError(
          config,
          403,
          'INSUFFICIENT_PERMISSIONS',
          'You do not have permission to access AI insights for this ticket.',
        );
      }

      if (path.endsWith('/categorize')) {
        if (method === 'POST') {
          const payload = typeof config.data === 'string' ? JSON.parse(config.data) : config.data;
          if (payload.version !== state.ticket.version) {
            return rejectWithError(config, 409, 'STALE_VERSION', 'Stale ticket version.');
          }
          state.ticket.version += 1;
          state.ticket.ai_predicted_category = 'Technical';
          state.ticket.ai_category_confidence = 0.91;
          state.ticket.ai_classification_source = 'ml_model';
          if (state.ticket.ai_category_reviewed) {
            state.ticket.ai_category_overridden =
              state.ticket.category !== state.ticket.ai_predicted_category;
          }
        }
        return makeResponse(config, 200, {
          ticket_id: state.ticket.id,
          version: state.ticket.version,
          current_category: state.ticket.category,
          predicted_category: state.ticket.ai_predicted_category,
          confidence: state.ticket.ai_category_confidence,
          source: state.ticket.ai_classification_source,
          is_low_confidence: false,
          persisted: state.ticket.ai_predicted_category != null,
          ai_category_reviewed: state.ticket.ai_category_reviewed,
          ai_category_overridden: state.ticket.ai_category_overridden,
        });
      }

      if (path.endsWith('/priority')) {
        if (method === 'GET' && state.failPriorityGetOnce) {
          state.failPriorityGetOnce = false;
          return rejectWithError(config, 500, 'PRIORITY_TEMP_ERROR', 'Priority service failed.');
        }
        if (method === 'POST') {
          const payload = typeof config.data === 'string' ? JSON.parse(config.data) : config.data;
          if (payload.version !== state.ticket.version) {
            return rejectWithError(config, 409, 'STALE_VERSION', 'Stale ticket version.');
          }
          state.ticket.version += 1;
          state.ticket.ai_predicted_priority = 'High';
          state.ticket.ai_priority_confidence = 0.77;
          state.ticket.ai_priority_classification_source = 'ml_model';
          if (state.ticket.ai_priority_reviewed) {
            state.ticket.ai_priority_overridden =
              state.ticket.priority !== state.ticket.ai_predicted_priority;
          }
        }
        return makeResponse(config, 200, {
          ticket_id: state.ticket.id,
          version: state.ticket.version,
          current_priority: state.ticket.priority,
          predicted_priority: state.ticket.ai_predicted_priority || 'Urgent',
          confidence: state.ticket.ai_priority_confidence ?? 0.91,
          source: state.ticket.ai_priority_classification_source || 'ml_model',
          is_low_confidence: false,
          persisted: state.ticket.ai_predicted_priority != null,
          ai_priority_reviewed: state.ticket.ai_priority_reviewed,
          ai_priority_overridden: state.ticket.ai_priority_overridden,
        });
      }

      if (path.endsWith('/sentiment')) {
        if (method === 'POST') {
          if (state.ticket.ai_sentiment_reviewed) {
            return rejectWithError(
              config,
              422,
              'SENTIMENT_ALREADY_REVIEWED',
              'Sentiment already reviewed.',
            );
          }
          const payload = typeof config.data === 'string' ? JSON.parse(config.data) : config.data;
          if (payload.version !== state.ticket.version) {
            return rejectWithError(config, 409, 'STALE_VERSION', 'Stale version.');
          }
          state.ticket.version += 1;
        }
        return makeResponse(config, 200, {
          ticket_id: state.ticket.id,
          version: state.ticket.version,
          sentiment_label: state.ticket.ai_sentiment_label,
          sentiment_score: state.ticket.ai_sentiment_score,
          is_urgent_or_angry: state.ticket.is_urgent_or_angry,
          source: null,
          is_low_confidence: false,
          persisted: true,
          analyzed_source: 'customer_comment',
          analyzed_comment_id: 901,
          ai_sentiment_reviewed: state.ticket.ai_sentiment_reviewed,
          ai_sentiment_overridden: state.ticket.ai_sentiment_overridden,
        });
      }

      if (path.endsWith('/sentiment-review') && method === 'PATCH') {
        const payload = typeof config.data === 'string' ? JSON.parse(config.data) : config.data;
        if (state.simulateStaleOnNextMutation) {
          state.simulateStaleOnNextMutation = false;
          state.ticket.version += 1;
          return rejectWithError(config, 409, 'STALE_VERSION', 'Concurrent sentiment conflict.');
        }
        if (payload.version !== state.ticket.version) {
          return rejectWithError(config, 409, 'STALE_VERSION', 'Version mismatch.');
        }
        if (payload.sentiment_label !== undefined) {
          state.ticket.ai_sentiment_overridden =
            state.ticket.ai_sentiment_overridden ||
            payload.sentiment_label !== state.ticket.ai_sentiment_label;
          state.ticket.ai_sentiment_label = payload.sentiment_label;
        }
        if (payload.is_urgent_or_angry !== undefined) {
          state.ticket.ai_sentiment_overridden =
            state.ticket.ai_sentiment_overridden ||
            payload.is_urgent_or_angry !== state.ticket.is_urgent_or_angry;
          state.ticket.is_urgent_or_angry = Boolean(payload.is_urgent_or_angry);
        }
        state.ticket.ai_sentiment_reviewed = true;
        state.ticket.version += 1;
        return makeResponse(config, 200, {
          ticket_id: state.ticket.id,
          version: state.ticket.version,
          sentiment_label: state.ticket.ai_sentiment_label,
          sentiment_score: state.ticket.ai_sentiment_score,
          is_urgent_or_angry: state.ticket.is_urgent_or_angry,
          source: null,
          is_low_confidence: false,
          persisted: true,
          analyzed_source: 'customer_comment',
          analyzed_comment_id: 901,
          ai_sentiment_reviewed: state.ticket.ai_sentiment_reviewed,
          ai_sentiment_overridden: state.ticket.ai_sentiment_overridden,
        });
      }

      if (path.endsWith('/reply-suggestion')) {
        if (state.failReplyOnce) {
          state.failReplyOnce = false;
          return rejectWithError(config, 500, 'REPLY_TEMP_ERROR', 'Reply service unavailable.');
        }
        if (state.replyMode === 'fallback_template') {
          return makeResponse(config, 200, {
            ticket_id: state.ticket.id,
            version: state.ticket.version,
            draft_body: 'Hello Alice,\n\nOur support team is investigating this issue.',
            source: 'fallback_template',
            is_draft_only: true,
            fallback_reason: 'below_similarity_threshold',
            analyzed_query_source: 'ticket_body',
            similar_tickets: [],
          });
        }
        return makeResponse(config, 200, {
          ticket_id: state.ticket.id,
          version: state.ticket.version,
          draft_body:
            'Hello Alice,\n\nPlease clear your SAML cache and re-upload the X.509 certificate.',
          source: 'tfidf_similarity',
          is_draft_only: true,
          fallback_reason: null,
          analyzed_query_source: 'ticket_body_and_customer_comment',
          similar_tickets: [
            {
              ticket_id: 412,
              title: 'SAML login failure after IdP rotation',
              status: 'Resolved',
              similarity_score: 0.72,
              resolved_at: '2026-12-01T12:00:00Z',
              resolution_reply_excerpt:
                'Cleared SAML metadata cache and re-uploaded the X.509 certificate.',
            },
          ],
        });
      }
    }

    return rejectWithError(config, 404, 'NOT_FOUND', `Unhandled mock route ${method} ${path}`);
  };

  return state;
}

function renderAppAtTicket(email) {
  setStoredToken(`jwt-for-${email}`);
  return render(
    <MemoryRouter initialEntries={['/tickets/500']}>
      <AuthProvider>
        <AppRouter />
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe('Stage AI-2.5.C: Comprehensive Unified AI Copilot Integration', () => {
  const originalAdapter = apiClient.defaults.adapter;

  afterEach(() => {
    apiClient.defaults.adapter = originalAdapter;
    clearStoredToken();
  });

  it('enforces Customer invisibility and handles backend 403 errors safely across roles', async () => {
    const state = installCopilotMockBackend();

    // 1. Customer cannot see Copilot and makes zero /ai/ requests
    const custRender = renderAppAtTicket('customer@acme.test');
    expect(
      await screen.findByRole('heading', { name: /Ticket #500 · Production SSO failure/i }),
    ).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: /AI Copilot/i })).not.toBeInTheDocument();
    expect(state.requests.some((r) => r.path.startsWith('/ai/'))).toBe(false);
    custRender.unmount();

    // 2. Staff roles (Support Agent, Team Lead, Admin) access permitted AI Copilot
    for (const email of ['agent@nectar.test', 'lead@nectar.test', 'admin@nectar.test']) {
      const rendered = renderAppAtTicket(email);
      expect(await screen.findByRole('region', { name: /AI Copilot/i })).toBeInTheDocument();
      rendered.unmount();
    }

    // 3. Backend 403 permission error on AI endpoint renders safely inside section without breaking page
    state.forceAiForbidden = true;
    const user = userEvent.setup();
    renderAppAtTicket('agent@nectar.test');
    const copilot = await screen.findByRole('region', { name: /AI Copilot/i });
    await user.click(within(copilot).getByRole('button', { name: /Refresh Category AI Suggestion/i }));
    expect(
      await within(copilot).findByText(/You do not have permission to access AI insights/i),
    ).toBeInTheDocument();
    // Rest of ticket page remains usable
    expect(
      screen.getByRole('heading', { name: /Ticket #500 · Production SSO failure/i }),
    ).toBeInTheDocument();
  });

  it('preserves confirmed priority/category across refresh, recalculates SLA on priority accept, and enforces Closed locks', async () => {
    const state = installCopilotMockBackend({
      priority: 'Medium',
      ai_predicted_priority: 'Urgent',
      ai_priority_reviewed: false,
      ai_category_reviewed: true,
      category: 'Account',
      ai_predicted_category: 'Technical',
      ai_category_overridden: true,
    });
    const user = userEvent.setup();

    renderAppAtTicket('lead@nectar.test');
    const copilot = await screen.findByRole('region', { name: /AI Copilot/i });

    // Category already overridden ('Account' confirmed vs 'Technical' suggested)
    expect(within(copilot).getByText('Overridden by Staff')).toBeInTheDocument();

    // Unsaved edits stay preserved across Priority accept
    const titleInput = screen.getByLabelText(/^Title$/i);
    await user.clear(titleInput);
    await user.type(titleInput, 'Lead unsaved working title');

    const beforeFrDue = new Date('2026-12-17T16:00:00Z').toLocaleString();
    expect(screen.getByText(beforeFrDue)).toBeInTheDocument();

    // Accept Urgent priority -> updates priority badge, recalculates SLA, preserves title draft
    await user.click(
      within(copilot).getByRole('button', { name: /Apply Suggested Priority \(Urgent\)/i }),
    );
    const afterFrDue = new Date('2026-12-17T09:00:00Z').toLocaleString();
    expect(await screen.findByText(afterFrDue)).toBeInTheDocument();
    expect(screen.getByLabelText(/^Priority$/i)).toHaveValue('Urgent');
    expect(screen.getByLabelText(/^Title$/i)).toHaveValue('Lead unsaved working title');

    // Refreshing Priority AI afterward updates suggestion to High but marks Overridden and NEVER overwrites confirmed Urgent!
    await user.click(within(copilot).getByRole('button', { name: /Refresh Priority AI Suggestion/i }));
    expect(await within(copilot).findByText('High')).toBeInTheDocument();
    expect(screen.getByLabelText(/^Priority$/i)).toHaveValue('Urgent');
    expect(state.ticket.priority).toBe('Urgent');
    expect(state.ticket.ai_priority_reviewed).toBe(true);
    expect(state.ticket.ai_priority_overridden).toBe(true);

    // Closed ticket disables mutating AI controls cleanly
    state.ticket.status = 'Closed';
    const closedRender = renderAppAtTicket('admin@nectar.test');
    const closedCopilot = await within(closedRender.container).findByRole('region', {
      name: /AI Copilot/i,
    });
    expect(
      within(closedCopilot).getByText(/Closed tickets cannot be modified/i),
    ).toBeInTheDocument();
    expect(
      within(closedCopilot).queryByRole('button', { name: /Apply Suggested/i }),
    ).not.toBeInTheDocument();
  });

  it('supports all four sentiment labels, locks refresh after review, and overrides explicitly', async () => {
    const state = installCopilotMockBackend();
    const user = userEvent.setup();

    for (const label of SENTIMENT_LABELS) {
      state.ticket.ai_sentiment_label = label;
      state.ticket.is_urgent_or_angry = label === 'Angry';
      const rendered = renderAppAtTicket('agent@nectar.test');
      const copilot = await screen.findByRole('region', { name: /AI Copilot/i });
      expect(within(copilot).getByText(label)).toBeInTheDocument();
      rendered.unmount();
    }

    state.ticket.ai_sentiment_label = 'Negative';
    state.ticket.is_urgent_or_angry = false;
    state.ticket.ai_sentiment_reviewed = false;

    renderAppAtTicket('lead@nectar.test');
    const copilot = await screen.findByRole('region', { name: /AI Copilot/i });
    await user.click(within(copilot).getByRole('button', { name: /Customer Sentiment/i }));

    // Unreviewed -> Refresh Sentiment button is available
    expect(
      await within(copilot).findByRole('button', { name: /Refresh Sentiment Analysis/i }),
    ).toBeInTheDocument();

    // Staff overrides sentiment to Angry + Urgent/Angry
    await user.selectOptions(within(copilot).getByLabelText(/Reviewed Sentiment/i), 'Angry');
    await user.click(within(copilot).getByLabelText(/Flag as Urgent \/ Angry/i));
    await user.click(within(copilot).getByRole('button', { name: /Save Sentiment Review/i }));

    // Refresh button becomes locked/hidden and never calls POST /sentiment
    await waitFor(() => {
      expect(
        within(copilot).queryByRole('button', { name: /Refresh Sentiment Analysis/i }),
      ).not.toBeInTheDocument();
    });
    expect(
      within(copilot).getByText(/Reviewed by staff — automatic customer-reply/i),
    ).toBeInTheDocument();
    expect(
      state.requests.some((r) => r.method === 'POST' && r.path.endsWith('/sentiment')),
    ).toBe(false);
  });

  it('handles reply similarity references, fallback template, Replace/Append draft modes, and explicit Send without auto-post', async () => {
    const state = installCopilotMockBackend();
    const user = userEvent.setup();

    renderAppAtTicket('agent@nectar.test');
    const copilot = await screen.findByRole('region', { name: /AI Copilot/i });
    const composer = screen.getByRole('textbox', { name: /Public Reply/i });

    // User types preliminary text into composer before opening Suggested Reply
    await user.type(composer, 'Hi Alice — checking your logs now.');

    // Expand Suggested Reply -> shows TF-IDF similarity reference cleanly, never auto-posts
    await user.click(within(copilot).getByRole('button', { name: /Suggested Reply/i }));
    expect(
      await within(copilot).findByText(/#412 · SAML login failure after IdP rotation/i),
    ).toBeInTheDocument();
    expect(state.comments).toHaveLength(0);

    // Since composer has text, Append preserves existing text
    await user.click(within(copilot).getByRole('button', { name: /Append Draft to Composer/i }));
    expect(composer.value).toContain('Hi Alice — checking your logs now.');
    expect(composer.value).toContain('Please clear your SAML cache');
    expect(state.comments).toHaveLength(0);

    // Regenerate in fallback_template mode and Replace composer text
    state.replyMode = 'fallback_template';
    await user.click(within(copilot).getByRole('button', { name: /Regenerate Draft/i }));
    expect(
      await within(copilot).findByText(/No resolved company ticket met the similarity threshold/i),
    ).toBeInTheDocument();

    await user.click(within(copilot).getByRole('button', { name: /Replace Composer Draft/i }));
    expect(composer).toHaveValue(
      'Hello Alice,\n\nOur support team is investigating this issue.',
    );
    expect(state.comments).toHaveLength(0);

    // Staff edits draft and explicitly clicks Send Reply -> only now posts comment
    await user.type(composer, ' Verified step ready.');
    await user.click(screen.getByRole('button', { name: /Send Reply/i }));
    await waitFor(() => {
      expect(state.comments).toHaveLength(1);
    });
    expect(state.comments[0].body).toBe(
      'Hello Alice,\n\nOur support team is investigating this issue. Verified step ready.',
    );
    expect(state.comments[0].is_internal).toBe(false);
  });

  it('isolates independent AI endpoint errors with Retry and preserves drafts across 409 conflict recovery', async () => {
    const state = installCopilotMockBackend({
      ai_predicted_priority: null,
      ai_priority_confidence: null,
      ai_priority_classification_source: null,
    });
    state.failPriorityGetOnce = true;
    state.failReplyOnce = true;

    const user = userEvent.setup();
    renderAppAtTicket('lead@nectar.test');

    const copilot = await screen.findByRole('region', { name: /AI Copilot/i });

    // Priority GET failed independently while Category stays visible and functional
    expect(await within(copilot).findByText(/Priority service failed\./i)).toBeInTheDocument();
    expect(within(copilot).getByText('Technical')).toBeInTheDocument();

    // Retry Priority recovers cleanly
    await user.click(within(copilot).getByRole('button', { name: /Retry Priority AI lookup/i }));
    expect(await within(copilot).findByText('Urgent')).toBeInTheDocument();

    // Suggested Reply fails independently without breaking Classification or Sentiment, and Retry/Generate recovers
    await user.click(within(copilot).getByRole('button', { name: /Suggested Reply/i }));
    expect(await within(copilot).findByText(/Reply service unavailable\./i)).toBeInTheDocument();
    await user.click(within(copilot).getByRole('button', { name: /Generate Draft Reply/i }));
    expect(await within(copilot).findByText(/#412 · SAML login failure/i)).toBeInTheDocument();

    // Unsaved ticket edits + composer draft stay intact across 409 STALE_VERSION & reload recovers latest
    const descInput = screen.getByLabelText(/^Description$/i);
    await user.clear(descInput);
    await user.type(descInput, 'Unsaved troubleshooting description');
    const composer = screen.getByRole('textbox', { name: /Public Reply/i });
    await user.type(composer, 'Unsaved reply draft note');

    state.simulateStaleOnNextMutation = true;
    await user.click(
      within(copilot).getByRole('button', { name: /Apply Suggested Priority \(Urgent\)/i }),
    );
    expect(await screen.findByText(/Concurrent Update Detected \(409\)/i)).toBeInTheDocument();
    expect(descInput).toHaveValue('Unsaved troubleshooting description');
    expect(composer).toHaveValue('Unsaved reply draft note');

    // Click Reload latest ticket -> loads fresh v4 and updated SLA timestamp cleanly
    await user.click(screen.getByRole('button', { name: /Reload latest ticket/i }));
    expect(await screen.findByText('v4')).toBeInTheDocument();
    expect(composer).toHaveValue('Unsaved reply draft note');
  });
});
