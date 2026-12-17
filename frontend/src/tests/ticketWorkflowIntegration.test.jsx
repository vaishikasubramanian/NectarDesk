import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { apiClient, clearStoredToken, getStoredToken, setStoredToken } from '../api/client';
import { USER_ROLES } from '../constants/roles';
import { AuthProvider } from '../context/AuthContext';
import { AppRouter } from '../routes/AppRouter';

/**
 * In-memory FastAPI-contract simulator attached directly to Axios `apiClient.defaults.adapter`.
 * Exercises real React pages, Axios interceptors, Bearer headers, FormData uploads,
 * Blob downloads, role authorization checks, optimistic concurrency (version / 409),
 * and customer internal-note / CRM-email isolation without touching a live database.
 */
function createBackendContractServer() {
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
    'agent2@nectar.test': {
      id: 202,
      full_name: 'Cara Agent',
      email: 'agent2@nectar.test',
      role: USER_ROLES.SUPPORT_AGENT,
      company_id: null,
      is_active: true,
      is_available_for_assignment: false,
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

  const companies = [
    { id: 1, name: 'Acme Corp', is_active: true },
    { id: 2, name: 'Globex Inc', is_active: true },
  ];

  const contacts = [
    {
      id: 11,
      company_id: 1,
      full_name: 'Alice Customer',
      email: 'alice.private@acme.test',
      is_active: true,
    },
    {
      id: 12,
      company_id: 2,
      full_name: 'Hank Globex',
      email: 'hank.private@globex.test',
      is_active: true,
    },
  ];

  let nextTicketId = 502;
  let nextCommentId = 900;
  let nextAttachmentId = 700;

  const tickets = [
    {
      id: 500,
      company_id: 1,
      contact_id: 11,
      created_by_user_id: 101,
      assigned_to_id: 201,
      title: 'Existing resolved billing export issue',
      description: 'Resolved export failure from last week.',
      category: 'Billing',
      priority: 'High',
      status: 'Resolved',
      version: 3,
      first_response_due_at: '2026-12-16T12:00:00Z',
      resolution_due_at: '2026-12-17T12:00:00Z',
      sla_paused_at: null,
      first_responded_at: '2026-12-16T08:30:00Z',
      resolved_at: '2026-12-16T10:00:00Z',
      closed_at: null,
      created_at: '2026-12-16T08:00:00Z',
      updated_at: '2026-12-16T10:00:00Z',
      first_response_target_minutes: 240,
      resolution_target_minutes: 1440,
      waiting_paused_seconds: 0,
      resolved_paused_seconds: 0,
      sla_policy_id: 2,
      first_response_breached_at: null,
      resolution_breached_at: null,
      first_response_breach_notified_at: null,
      resolution_breach_notified_at: null,
      escalated_at: null,
      ai_predicted_category: 'Billing',
      ai_predicted_priority: 'High',
      ai_category_confidence: 0.91,
      ai_priority_confidence: 0.87,
      ai_classification_source: 'ml',
      ai_sentiment_label: 'Negative',
      ai_sentiment_score: -0.65,
      is_urgent_or_angry: true,
      ai_category_reviewed: false,
      ai_priority_reviewed: false,
      ai_category_overridden: false,
      ai_priority_overridden: false,
    },
    {
      id: 501,
      company_id: 2,
      contact_id: 12,
      created_by_user_id: 301,
      assigned_to_id: null,
      title: 'Unassigned webhook retry timeout',
      description: 'Globex webhook retries fail on large event batches.',
      category: 'Technical',
      priority: 'Urgent',
      status: 'New',
      version: 1,
      first_response_due_at: '2026-12-16T09:00:00Z',
      resolution_due_at: '2026-12-16T12:00:00Z',
      sla_paused_at: null,
      first_responded_at: null,
      resolved_at: null,
      closed_at: null,
      created_at: '2026-12-16T08:00:00Z',
      updated_at: '2026-12-16T08:00:00Z',
      first_response_target_minutes: 60,
      resolution_target_minutes: 240,
      waiting_paused_seconds: 0,
      resolved_paused_seconds: 0,
      sla_policy_id: 1,
      first_response_breached_at: '2026-12-16T09:05:00Z',
      resolution_breached_at: null,
      first_response_breach_notified_at: '2026-12-16T09:05:00Z',
      resolution_breach_notified_at: null,
      escalated_at: '2026-12-16T09:05:00Z',
      ai_predicted_category: 'Technical',
      ai_predicted_priority: 'Urgent',
      ai_category_confidence: 0.94,
      ai_priority_confidence: 0.92,
      ai_classification_source: 'ml',
      ai_sentiment_label: 'Negative',
      ai_sentiment_score: -0.8,
      is_urgent_or_angry: true,
      ai_category_reviewed: false,
      ai_priority_reviewed: false,
      ai_category_overridden: false,
      ai_priority_overridden: false,
    },
  ];

  const comments = [
    {
      id: 800,
      ticket_id: 500,
      author_id: 201,
      body: 'Public workaround deployed to billing service.',
      is_internal: false,
      created_at: '2026-12-16T09:00:00Z',
      updated_at: '2026-12-16T09:00:00Z',
    },
    {
      id: 801,
      ticket_id: 500,
      author_id: 301,
      body: 'Internal escalation: check Acme invoice DB replica lag.',
      is_internal: true,
      created_at: '2026-12-16T09:15:00Z',
      updated_at: '2026-12-16T09:15:00Z',
    },
  ];

  const attachments = [
    {
      id: 600,
      ticket_id: 500,
      comment_id: 800,
      uploaded_by_user_id: 201,
      original_filename: 'public-fix-notes.txt',
      content_type: 'text/plain',
      file_size_bytes: 128,
      created_at: '2026-12-16T09:05:00Z',
    },
    {
      id: 601,
      ticket_id: 500,
      comment_id: 801,
      uploaded_by_user_id: 301,
      original_filename: 'secret-internal-trace.log',
      content_type: 'text/plain',
      file_size_bytes: 512,
      created_at: '2026-12-16T09:20:00Z',
    },
  ];

  const requests = [];
  let forceNextAuthExpired = false;

  function findUserById(id) {
    return Object.values(usersByEmail).find((u) => u.id === id) || null;
  }

  function serializeTicketForRole(ticket, role, detail = false) {
    const company = companies.find((c) => c.id === ticket.company_id);
    const contact = contacts.find((c) => c.id === ticket.contact_id);
    const assignee = ticket.assigned_to_id ? findUserById(ticket.assigned_to_id) : null;

    const base = {
      id: ticket.id,
      company_id: ticket.company_id,
      contact_id: ticket.contact_id,
      created_by_user_id: ticket.created_by_user_id,
      assigned_to_id: ticket.assigned_to_id,
      title: ticket.title,
      category: ticket.category,
      priority: ticket.priority,
      status: ticket.status,
      version: ticket.version,
      first_response_due_at: ticket.first_response_due_at,
      resolution_due_at: ticket.resolution_due_at,
      sla_paused_at: ticket.sla_paused_at,
      first_responded_at: ticket.first_responded_at,
      resolved_at: ticket.resolved_at,
      closed_at: ticket.closed_at,
      created_at: ticket.created_at,
      updated_at: ticket.updated_at,
      company: company ? { id: company.id, name: company.name } : null,
      contact: contact
        ? role === USER_ROLES.CUSTOMER
          ? { id: contact.id, full_name: contact.full_name }
          : { id: contact.id, full_name: contact.full_name, email: contact.email }
        : null,
      assigned_to_user: assignee
        ? { id: assignee.id, full_name: assignee.full_name, role: assignee.role }
        : null,
    };

    if (role !== USER_ROLES.CUSTOMER) {
      base.first_response_breached_at = ticket.first_response_breached_at;
      base.resolution_breached_at = ticket.resolution_breached_at;
      base.escalated_at = ticket.escalated_at;
      base.is_urgent_or_angry = ticket.is_urgent_or_angry;
    }

    if (!detail) return base;

    base.description = ticket.description;
    base.first_response_target_minutes = ticket.first_response_target_minutes;
    base.resolution_target_minutes = ticket.resolution_target_minutes;
    base.waiting_paused_seconds = ticket.waiting_paused_seconds;
    base.resolved_paused_seconds = ticket.resolved_paused_seconds;

    if (role !== USER_ROLES.CUSTOMER) {
      base.sla_policy_id = ticket.sla_policy_id;
      base.first_response_breach_notified_at = ticket.first_response_breach_notified_at;
      base.resolution_breach_notified_at = ticket.resolution_breach_notified_at;
      base.ai_predicted_category = ticket.ai_predicted_category;
      base.ai_predicted_priority = ticket.ai_predicted_priority;
      base.ai_category_confidence = ticket.ai_category_confidence;
      base.ai_priority_confidence = ticket.ai_priority_confidence;
      base.ai_classification_source = ticket.ai_classification_source;
      base.ai_sentiment_label = ticket.ai_sentiment_label;
      base.ai_sentiment_score = ticket.ai_sentiment_score;
      base.ai_category_reviewed = ticket.ai_category_reviewed;
      base.ai_priority_reviewed = ticket.ai_priority_reviewed;
      base.ai_category_overridden = ticket.ai_category_overridden;
      base.ai_priority_overridden = ticket.ai_priority_overridden;
    }

    return base;
  }

  function makeResponse(config, status, data, headers = {}) {
    return { status, statusText: String(status), headers, data, config };
  }

  function rejectWithError(config, status, code, message) {
    const error = new Error(message);
    error.config = config;
    error.response = makeResponse(config, status, {
      error: { code, message, details: null },
    });
    return Promise.reject(error);
  }

  async function adapter(config) {
    const method = String(config.method || 'get').toUpperCase();
    const rawUrl = String(config.url || '');
    const path = rawUrl.replace(/^\/api\/v1/, '');
    const params = config.params || {};
    const authHeader = config.headers?.Authorization || config.headers?.authorization || '';

    requests.push({ method, path, params, authHeader, data: config.data });

    if (method === 'POST' && path === '/auth/login') {
      const payload = typeof config.data === 'string' ? JSON.parse(config.data) : config.data;
      const user = usersByEmail[String(payload.email || '').toLowerCase()];
      if (!user) {
        return rejectWithError(config, 401, 'INVALID_CREDENTIALS', 'Invalid email or password.');
      }
      return makeResponse(config, 200, {
        access_token: `jwt-for-${user.email}`,
        token_type: 'bearer',
        expires_in: 3600,
        user,
      });
    }

    if (!authHeader.startsWith('Bearer jwt-for-') || forceNextAuthExpired) {
      forceNextAuthExpired = false;
      return rejectWithError(config, 401, 'TOKEN_EXPIRED', 'Access token has expired.');
    }

    const callerEmail = authHeader.replace('Bearer jwt-for-', '');
    const caller = usersByEmail[callerEmail];
    if (!caller) {
      return rejectWithError(config, 401, 'INVALID_TOKEN', 'Invalid authentication token.');
    }

    if (method === 'GET' && path === '/auth/me') {
      return makeResponse(config, 200, caller);
    }

    if (method === 'GET' && path === '/companies') {
      if (caller.role === USER_ROLES.CUSTOMER) {
        return rejectWithError(config, 403, 'FORBIDDEN', 'Staff role required.');
      }
      return makeResponse(config, 200, {
        items: companies,
        total: companies.length,
        limit: params.limit ?? 20,
        offset: params.offset ?? 0,
      });
    }

    if (method === 'GET' && path === '/contacts') {
      if (caller.role === USER_ROLES.CUSTOMER) {
        return rejectWithError(config, 403, 'FORBIDDEN', 'Staff role required.');
      }
      const filtered = params.company_id
        ? contacts.filter((c) => c.company_id === Number(params.company_id))
        : contacts;
      return makeResponse(config, 200, {
        items: filtered,
        total: filtered.length,
        limit: params.limit ?? 20,
        offset: params.offset ?? 0,
      });
    }

    if (method === 'GET' && path === '/users') {
      if (caller.role !== USER_ROLES.ADMIN) {
        return rejectWithError(config, 403, 'FORBIDDEN', 'Admin privileges required.');
      }
      let filtered = Object.values(usersByEmail);
      if (params.role) {
        filtered = filtered.filter((u) => u.role === params.role);
      }
      return makeResponse(config, 200, {
        items: filtered,
        total: filtered.length,
        limit: params.limit ?? 20,
        offset: params.offset ?? 0,
      });
    }

    if (method === 'GET' && path === '/tickets') {
      if (
        caller.role === USER_ROLES.CUSTOMER &&
        (params.company_id !== undefined ||
          params.assigned_to_id !== undefined ||
          params.unassigned_only ||
          params.sla_breached !== undefined ||
          params.is_urgent_or_angry !== undefined)
      ) {
        return rejectWithError(config, 403, 'FORBIDDEN', 'Restricted filter for Customer.');
      }
      if (
        caller.role === USER_ROLES.SUPPORT_AGENT &&
        (params.assigned_to_id !== undefined || params.unassigned_only)
      ) {
        return rejectWithError(config, 403, 'FORBIDDEN', 'Restricted filter for Support Agent.');
      }

      let scoped = [...tickets];
      if (caller.role === USER_ROLES.CUSTOMER) {
        scoped = scoped.filter((t) => t.company_id === caller.company_id);
      } else if (caller.role === USER_ROLES.SUPPORT_AGENT) {
        scoped = scoped.filter((t) => t.assigned_to_id === caller.id);
      }
      if (params.company_id) {
        scoped = scoped.filter((t) => t.company_id === Number(params.company_id));
      }
      if (params.unassigned_only) {
        scoped = scoped.filter((t) => t.assigned_to_id === null);
      }
      if (params.status) {
        scoped = scoped.filter((t) => t.status === params.status);
      }
      const limit = Number(params.limit ?? 20);
      const offset = Number(params.offset ?? 0);
      return makeResponse(config, 200, {
        items: scoped.slice(offset, offset + limit).map((t) => serializeTicketForRole(t, caller.role)),
        total: scoped.length,
        limit,
        offset,
      });
    }

    if (method === 'POST' && path === '/tickets') {
      if (caller.role === USER_ROLES.SUPPORT_AGENT) {
        return rejectWithError(config, 403, 'FORBIDDEN', 'Support Agents cannot create tickets.');
      }
      const payload = typeof config.data === 'string' ? JSON.parse(config.data) : config.data;
      if (
        caller.role === USER_ROLES.CUSTOMER &&
        ('contact_id' in payload || 'company_id' in payload)
      ) {
        return rejectWithError(config, 422, 'VALIDATION_ERROR', 'Extra inputs are not permitted.');
      }

      let contactId = 11;
      let companyId = caller.company_id;
      if (caller.role !== USER_ROLES.CUSTOMER) {
        const contact = contacts.find((c) => c.id === Number(payload.contact_id));
        if (!contact) {
          return rejectWithError(config, 404, 'CONTACT_NOT_FOUND', 'Contact not found.');
        }
        contactId = contact.id;
        companyId = contact.company_id;
      }

      const created = {
        ...tickets[0],
        id: nextTicketId++,
        company_id: companyId,
        contact_id: contactId,
        created_by_user_id: caller.id,
        assigned_to_id: 201,
        title: payload.title,
        description: payload.description,
        category: payload.category,
        priority: payload.priority,
        status: 'Open',
        version: 1,
        resolved_at: null,
        closed_at: null,
        is_urgent_or_angry: false,
        ai_predicted_category: payload.category,
        ai_category_confidence: 0.88,
        ai_classification_source: 'ml_model',
        ai_category_reviewed: false,
        ai_category_overridden: false,
      };
      tickets.push(created);
      return makeResponse(config, 201, serializeTicketForRole(created, caller.role, true));
    }

    const detailMatch = path.match(/^\/tickets\/(\d+)$/);
    if (detailMatch) {
      const ticketId = Number(detailMatch[1]);
      const ticket = tickets.find((t) => t.id === ticketId);
      if (!ticket) return rejectWithError(config, 404, 'TICKET_NOT_FOUND', 'Ticket not found.');
      if (caller.role === USER_ROLES.CUSTOMER && ticket.company_id !== caller.company_id) {
        return rejectWithError(config, 403, 'FORBIDDEN', 'Cross-company access denied.');
      }
      if (caller.role === USER_ROLES.SUPPORT_AGENT && ticket.assigned_to_id !== caller.id) {
        return rejectWithError(config, 403, 'FORBIDDEN', 'Ticket not assigned to caller.');
      }

      if (method === 'GET') {
        return makeResponse(config, 200, serializeTicketForRole(ticket, caller.role, true));
      }

      if (method === 'PATCH') {
        if (caller.role === USER_ROLES.CUSTOMER) {
          return rejectWithError(config, 403, 'FORBIDDEN', 'Staff role required.');
        }
        const payload = typeof config.data === 'string' ? JSON.parse(config.data) : config.data;
        if (payload.version !== ticket.version) {
          return rejectWithError(
            config,
            409,
            'STALE_VERSION',
            `Ticket was updated concurrently (expected v${ticket.version}).`,
          );
        }
        if (payload.title) ticket.title = payload.title;
        if (payload.description) ticket.description = payload.description;
        if (payload.category) {
          ticket.category = payload.category;
          ticket.ai_category_reviewed = true;
          ticket.ai_category_overridden =
            ticket.ai_predicted_category != null && payload.category !== ticket.ai_predicted_category;
        }
        if (payload.priority) ticket.priority = payload.priority;
        ticket.version += 1;
        return makeResponse(config, 200, serializeTicketForRole(ticket, caller.role, true));
      }
    }

    const statusMatch = path.match(/^\/tickets\/(\d+)\/status$/);
    if (method === 'POST' && statusMatch) {
      if (caller.role === USER_ROLES.CUSTOMER) {
        return rejectWithError(config, 403, 'FORBIDDEN', 'Staff role required.');
      }
      const ticket = tickets.find((t) => t.id === Number(statusMatch[1]));
      const payload = typeof config.data === 'string' ? JSON.parse(config.data) : config.data;
      if (payload.version !== ticket.version) {
        return rejectWithError(config, 409, 'STALE_VERSION', 'Stale ticket version.');
      }
      ticket.status = payload.status;
      ticket.version += 1;
      return makeResponse(config, 200, serializeTicketForRole(ticket, caller.role, true));
    }

    const reopenMatch = path.match(/^\/tickets\/(\d+)\/reopen$/);
    if (method === 'POST' && reopenMatch) {
      const ticket = tickets.find((t) => t.id === Number(reopenMatch[1]));
      const payload = typeof config.data === 'string' ? JSON.parse(config.data) : config.data;
      if (payload.version !== ticket.version) {
        return rejectWithError(config, 409, 'STALE_VERSION', 'Stale ticket version.');
      }
      ticket.status = 'Open';
      ticket.resolved_at = null;
      ticket.version += 1;
      return makeResponse(config, 200, serializeTicketForRole(ticket, caller.role, true));
    }

    const assignMatch = path.match(/^\/tickets\/(\d+)\/assign$/);
    if (method === 'POST' && assignMatch) {
      if (caller.role !== USER_ROLES.TEAM_LEAD && caller.role !== USER_ROLES.ADMIN) {
        return rejectWithError(config, 403, 'FORBIDDEN', 'Team Lead or Admin required.');
      }
      const ticket = tickets.find((t) => t.id === Number(assignMatch[1]));
      const payload = typeof config.data === 'string' ? JSON.parse(config.data) : config.data;
      if (payload.version !== ticket.version) {
        return rejectWithError(config, 409, 'STALE_VERSION', 'Stale ticket version.');
      }
      if (ticket.assigned_to_id === payload.assigned_to_id) {
        return rejectWithError(
          config,
          422,
          'ALREADY_ASSIGNED',
          'Ticket is already assigned to that Support Agent.',
        );
      }
      ticket.assigned_to_id = payload.assigned_to_id;
      if (ticket.status === 'New') ticket.status = 'Open';
      ticket.version += 1;
      return makeResponse(config, 200, serializeTicketForRole(ticket, caller.role, true));
    }

    const aiMatch = path.match(/^\/ai\/tickets\/(\d+)\/categorize$/);
    if (aiMatch) {
      if (caller.role === USER_ROLES.CUSTOMER) {
        return rejectWithError(config, 403, 'FORBIDDEN', 'Staff role required.');
      }
      const ticket = tickets.find((t) => t.id === Number(aiMatch[1]));
      if (!ticket) return rejectWithError(config, 404, 'NOT_FOUND', 'Ticket not found.');
      if (caller.role === USER_ROLES.SUPPORT_AGENT && ticket.assigned_to_id !== caller.id) {
        return rejectWithError(config, 403, 'FORBIDDEN', 'Ticket not assigned to caller.');
      }
      if (method === 'GET') {
        return makeResponse(config, 200, {
          ticket_id: ticket.id,
          version: ticket.version,
          current_category: ticket.category,
          predicted_category: ticket.ai_predicted_category || 'General',
          confidence: ticket.ai_category_confidence ?? 0.25,
          source: ticket.ai_classification_source || 'fallback_rules',
          is_low_confidence: (ticket.ai_category_confidence ?? 0.25) < 0.35,
          persisted: ticket.ai_predicted_category != null,
          ai_category_reviewed: Boolean(ticket.ai_category_reviewed),
          ai_category_overridden: Boolean(ticket.ai_category_overridden),
        });
      }
      if (method === 'POST') {
        const payload = typeof config.data === 'string' ? JSON.parse(config.data) : config.data;
        if (payload.version !== ticket.version) {
          return rejectWithError(config, 409, 'STALE_VERSION', 'Stale ticket version.');
        }
        ticket.version += 1;
        return makeResponse(config, 200, {
          ticket_id: ticket.id,
          version: ticket.version,
          current_category: ticket.category,
          predicted_category: ticket.ai_predicted_category || 'General',
          confidence: ticket.ai_category_confidence ?? 0.85,
          source: 'ml_model',
          is_low_confidence: false,
          persisted: true,
          ai_category_reviewed: Boolean(ticket.ai_category_reviewed),
          ai_category_overridden: Boolean(ticket.ai_category_overridden),
        });
      }
    }

    const commentsMatch = path.match(/^\/tickets\/(\d+)\/comments$/);
    if (commentsMatch) {
      const ticketId = Number(commentsMatch[1]);
      if (method === 'GET') {
        const ticketComments = comments
          .filter((c) => c.ticket_id === ticketId)
          .filter((c) => (caller.role === USER_ROLES.CUSTOMER ? !c.is_internal : true))
          .map((c) => {
            const author = findUserById(c.author_id);
            return {
              ...c,
              author: author
                ? { id: author.id, full_name: author.full_name, role: author.role }
                : null,
            };
          });
        return makeResponse(config, 200, {
          items: ticketComments,
          total: ticketComments.length,
          limit: 50,
          offset: 0,
        });
      }
      if (method === 'POST') {
        const payload = typeof config.data === 'string' ? JSON.parse(config.data) : config.data;
        if (caller.role === USER_ROLES.CUSTOMER && 'is_internal' in payload) {
          return rejectWithError(config, 422, 'VALIDATION_ERROR', 'Extra inputs are not permitted.');
        }
        const created = {
          id: nextCommentId++,
          ticket_id: ticketId,
          author_id: caller.id,
          body: payload.body,
          is_internal: caller.role === USER_ROLES.CUSTOMER ? false : Boolean(payload.is_internal),
          created_at: '2026-12-16T11:00:00Z',
          updated_at: '2026-12-16T11:00:00Z',
        };
        comments.push(created);
        return makeResponse(config, 201, {
          ...created,
          author: { id: caller.id, full_name: caller.full_name, role: caller.role },
        });
      }
    }

    const attachmentsMatch = path.match(/^\/tickets\/(\d+)\/attachments$/);
    if (attachmentsMatch) {
      const ticketId = Number(attachmentsMatch[1]);
      if (method === 'GET') {
        const visible = attachments
          .filter((a) => a.ticket_id === ticketId)
          .filter((a) => {
            if (caller.role !== USER_ROLES.CUSTOMER) return true;
            if (!a.comment_id) return true;
            const parentComment = comments.find((c) => c.id === a.comment_id);
            return !parentComment?.is_internal;
          })
          .map((a) => {
            const uploader = findUserById(a.uploaded_by_user_id);
            return {
              ...a,
              uploaded_by_user: uploader
                ? { id: uploader.id, full_name: uploader.full_name, role: uploader.role }
                : null,
            };
          });
        return makeResponse(config, 200, {
          items: visible,
          total: visible.length,
          limit: 50,
          offset: 0,
        });
      }
      if (method === 'POST') {
        const uploadedFile = config.data?.get?.('file');
        const created = {
          id: nextAttachmentId++,
          ticket_id: ticketId,
          comment_id: null,
          uploaded_by_user_id: caller.id,
          original_filename: uploadedFile?.name || 'upload.txt',
          content_type: uploadedFile?.type || 'text/plain',
          file_size_bytes: uploadedFile?.size || 16,
          created_at: '2026-12-16T11:10:00Z',
        };
        attachments.push(created);
        return makeResponse(config, 201, {
          ...created,
          uploaded_by_user: { id: caller.id, full_name: caller.full_name, role: caller.role },
        });
      }
    }

    const downloadMatch = path.match(/^\/attachments\/(\d+)\/download$/);
    if (method === 'GET' && downloadMatch) {
      const att = attachments.find((a) => a.id === Number(downloadMatch[1]));
      if (!att) return rejectWithError(config, 404, 'ATTACHMENT_NOT_FOUND', 'Not found.');
      return makeResponse(
        config,
        200,
        new Blob(['downloaded-file-bytes'], { type: att.content_type }),
        { 'content-disposition': `attachment; filename="${att.original_filename}"` },
      );
    }

    return rejectWithError(config, 404, 'NOT_FOUND', `Unhandled mock route: ${method} ${path}`);
  }

  return {
    adapter,
    requests,
    bumpTicketVersion(ticketId) {
      const t = tickets.find((item) => item.id === ticketId);
      if (t) t.version += 1;
    },
    triggerNextAuthExpired() {
      forceNextAuthExpired = true;
    },
  };
}

function renderAppAt(initialEntries = ['/login']) {
  return render(
    <MemoryRouter initialEntries={initialEntries}>
      <AuthProvider>
        <AppRouter />
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe('End-to-End Ticket Workflows & API Contract Integration (Sub-checkpoint 6.2.C)', () => {
  const originalAdapter = apiClient.defaults.adapter;
  const originalCreateObjectURL = window.URL.createObjectURL;
  const originalRevokeObjectURL = window.URL.revokeObjectURL;
  let server;

  beforeEach(() => {
    clearStoredToken();
    server = createBackendContractServer();
    apiClient.defaults.adapter = server.adapter;
    window.URL.createObjectURL = vi.fn(() => 'blob:nectardesk-test-url');
    window.URL.revokeObjectURL = vi.fn();
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  });

  afterEach(() => {
    apiClient.defaults.adapter = originalAdapter;
    window.URL.createObjectURL = originalCreateObjectURL;
    window.URL.revokeObjectURL = originalRevokeObjectURL;
    clearStoredToken();
    vi.restoreAllMocks();
  });

  it('completes Customer workflow: login, create ticket, public comment, attachment upload/download, reopen, and privacy isolation', async () => {
    const user = userEvent.setup();
    renderAppAt(['/tickets']);

    // Unauthenticated redirect to /login -> after signing in, ProtectedRoute returns to /tickets
    await user.type(await screen.findByLabelText(/Email address/i), 'customer@acme.test');
    await user.type(screen.getByLabelText(/Password/i), 'CustomerPass!1');
    await user.click(screen.getByRole('button', { name: /^Sign in$/i }));

    expect(await screen.findByRole('heading', { name: 'My Company Tickets' })).toBeInTheDocument();
    expect(getStoredToken()).toBe('jwt-for-customer@acme.test');

    // Open existing Resolved ticket #500 and verify strict internal privacy isolation
    const ticketLinks = await screen.findAllByRole('link', {
      name: /#500 · Existing resolved billing export issue/i,
    });
    await user.click(ticketLinks[0]);

    expect(await screen.findByText('Public workaround deployed to billing service.')).toBeInTheDocument();
    expect(screen.queryByText(/Internal escalation: check Acme invoice/i)).not.toBeInTheDocument();
    expect(screen.queryByText('secret-internal-trace.log')).not.toBeInTheDocument();
    expect(screen.queryByText(/alice\.private@acme\.test/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Staff SLA & Escalation/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Manual Assignment/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Internal note/i)).not.toBeInTheDocument();

    // Download public attachment through Axios Blob pipeline
    expect(screen.getByText('public-fix-notes.txt')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /^Download$/i }));
    await waitFor(() => {
      expect(window.URL.createObjectURL).toHaveBeenCalled();
      expect(HTMLAnchorElement.prototype.click).toHaveBeenCalled();
      expect(window.URL.revokeObjectURL).toHaveBeenCalledWith('blob:nectardesk-test-url');
    });

    // Reopen resolved ticket #500
    await user.type(screen.getByLabelText(/Reason for reopening/i), 'Export still errors for Q4');
    await user.click(screen.getByRole('button', { name: /Reopen Ticket/i }));

    expect(await screen.findByText(/Ticket reopened and returned to Open\./i)).toBeInTheDocument();

    // Add public comment (verify no `is_internal` key sent by Customer)
    await user.type(screen.getByLabelText(/Public Reply/i), 'Attached failing Q4 invoice log.');
    await user.click(screen.getByRole('button', { name: /Send Reply/i }));
    expect(await screen.findByText('Attached failing Q4 invoice log.')).toBeInTheDocument();

    const commentPost = server.requests.find(
      (req) => req.method === 'POST' && req.path === '/tickets/500/comments',
    );
    expect(JSON.parse(commentPost.data)).toEqual({ body: 'Attached failing Q4 invoice log.' });

    // Upload attachment on reopened ticket
    const txtFile = new File(['trace log'], 'q4-failure.txt', { type: 'text/plain' });
    await user.upload(screen.getByLabelText(/Choose attachment file/i), txtFile);
    await user.click(screen.getByRole('button', { name: /Upload file/i }));
    expect(await screen.findByText('q4-failure.txt')).toBeInTheDocument();

    // Create new Customer ticket via /tickets/new
    await user.click(
      within(screen.getByRole('navigation', { name: 'Primary Navigation' })).getByRole('link', {
        name: /New Ticket/i,
      }),
    );
    expect(await screen.findByRole('heading', { name: 'Create Support Ticket' })).toBeInTheDocument();
    await user.type(screen.getByLabelText(/^Subject/i), 'Customer portal password reset');
    await user.selectOptions(screen.getByLabelText(/^Category/i), 'Account');
    await user.selectOptions(screen.getByLabelText(/^Priority/i), 'Medium');
    await user.type(
      screen.getByLabelText(/^Description/i),
      'Reset link redirects to an expired page after 10 seconds.',
    );
    await user.click(screen.getByRole('button', { name: /Submit Ticket/i }));

    expect(
      await screen.findByRole('heading', { name: /Ticket #502 · Customer portal password reset/i }),
    ).toBeInTheDocument();
    const createReq = server.requests.find((req) => req.method === 'POST' && req.path === '/tickets');
    expect(JSON.parse(createReq.data)).toEqual({
      title: 'Customer portal password reset',
      description: 'Reset link redirects to an expired page after 10 seconds.',
      category: 'Account',
      priority: 'Medium',
    });
  });

  it('completes Support Agent workflow: assigned queue, edit fields, status transition, internal note, and no manual assignment', async () => {
    const user = userEvent.setup();
    renderAppAt(['/login']);

    await user.type(await screen.findByLabelText(/Email address/i), 'agent@nectar.test');
    await user.type(screen.getByLabelText(/Password/i), 'AgentPass!1');
    await user.click(screen.getByRole('button', { name: /^Sign in$/i }));

    expect(await screen.findByText(/Welcome, Bob Agent/i)).toBeInTheDocument();

    // Support Agent cannot access /tickets/new link
    expect(screen.queryByRole('link', { name: /New Ticket/i })).not.toBeInTheDocument();

    await user.click(
      within(screen.getByRole('navigation', { name: 'Primary Navigation' })).getByRole('link', {
        name: /^Tickets$/i,
      }),
    );
    expect(await screen.findByRole('heading', { name: 'My Assigned Tickets' })).toBeInTheDocument();

    // Reopen ticket #500 first so agent sees assigned ticket #500 in queue (and NOT unassigned #501)
    const assignedLinks = await screen.findAllByRole('link', {
      name: /#500 · Existing resolved billing export issue/i,
    });
    expect(screen.queryByText(/#501 · Unassigned webhook retry timeout/i)).not.toBeInTheDocument();
    await user.click(assignedLinks[0]);

    // Transition Resolved -> Closed? Let's verify edit + internal note first while Resolved, then verify /users is never called
    expect(await screen.findByText(/Internal escalation: check Acme invoice/i)).toBeInTheDocument();
    expect(screen.getByText(/alice\.private@acme\.test/i)).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: /Manual Assignment/i })).not.toBeInTheDocument();
    expect(server.requests.some((req) => req.path === '/users')).toBe(false);

    // Edit ticket title & priority (PATCH /tickets/500)
    const titleInput = screen.getByLabelText(/^Title$/i);
    await user.clear(titleInput);
    await user.type(titleInput, 'Verified billing export issue');
    await user.selectOptions(screen.getByLabelText(/^Priority$/i), 'Urgent');
    await user.click(screen.getByRole('button', { name: /Save Changes/i }));

    expect(await screen.findByText(/Ticket details updated\./i)).toBeInTheDocument();
    expect(screen.getByText(/v4/)).toBeInTheDocument();

    // Add staff internal note
    await user.click(screen.getByLabelText(/Internal note \(visible to staff only\)/i));
    await user.type(screen.getByLabelText(/Private Internal Note/i), 'Root cause verified by agent.');
    await user.click(screen.getByRole('button', { name: /Add Internal Note/i }));
    expect(await screen.findByText('Root cause verified by agent.')).toBeInTheDocument();

    // Transition status Resolved -> Closed
    await user.selectOptions(screen.getByLabelText(/Next status/i), 'Closed');
    await user.click(screen.getByRole('button', { name: /Update Status/i }));
    expect(await screen.findByText(/Ticket status updated to Closed\./i)).toBeInTheDocument();
    expect(
      screen.getByText(/This ticket is Closed and no longer accepts new replies\./i),
    ).toBeInTheDocument();
  });

  it('completes Team Lead workflow: unassigned filter, staff-assisted ticket creation with attachment, and assignment without /users', async () => {
    const user = userEvent.setup();
    renderAppAt(['/login']);

    await user.type(await screen.findByLabelText(/Email address/i), 'lead@nectar.test');
    await user.type(screen.getByLabelText(/Password/i), 'LeadPass!1');
    await user.click(screen.getByRole('button', { name: /^Sign in$/i }));

    await user.click(
      within(screen.getByRole('navigation', { name: 'Primary Navigation' })).getByRole('link', {
        name: /^Tickets$/i,
      }),
    );
    expect(await screen.findByRole('heading', { name: 'Support Ticket Queue' })).toBeInTheDocument();

    // Filter unassigned tickets only
    await user.click(screen.getByLabelText(/Unassigned only/i));
    await waitFor(() => {
      expect(
        screen.queryByText(/#500 · Existing resolved billing export issue/i),
      ).not.toBeInTheDocument();
    });
    const unassignedLinks = await screen.findAllByRole('link', {
      name: /#501 · Unassigned webhook retry timeout/i,
    });
    await user.click(unassignedLinks[0]);

    // Team Lead assigns unassigned ticket #501 using Support Agent User ID without calling /users
    const agentIdInput = await screen.findByLabelText(/Support Agent User ID/i);
    await user.clear(agentIdInput);
    await user.type(agentIdInput, '201');
    await user.click(screen.getByRole('button', { name: /Assign Ticket/i }));

    expect(await screen.findByText(/Ticket assigned to Bob Agent\./i)).toBeInTheDocument();
    expect(server.requests.some((req) => req.path === '/users')).toBe(false);

    // Reassigning to same agent surfaces backend 422 ALREADY_ASSIGNED cleanly
    await user.click(screen.getByRole('button', { name: /Assign Ticket/i }));
    expect(await screen.findByText(/ALREADY_ASSIGNED/i)).toBeInTheDocument();

    // Create staff-assisted ticket with contact selection and initial attachment
    await user.click(
      within(screen.getByRole('navigation', { name: 'Primary Navigation' })).getByRole('link', {
        name: /New Ticket/i,
      }),
    );
    const contactSelect = await screen.findByLabelText(/^Contact/i);
    await waitFor(() => {
      expect(within(contactSelect).getByRole('option', { name: /Hank Globex/i })).toBeInTheDocument();
    });
    await user.selectOptions(contactSelect, '12');
    await user.type(screen.getByLabelText(/^Subject/i), 'Globex SAML certificate rotation');
    await user.type(
      screen.getByLabelText(/^Description/i),
      'Customer requested scheduled certificate swap support.',
    );
    const certLog = new File(['cert metadata'], 'saml-cert.log', { type: 'text/plain' });
    await user.upload(screen.getByLabelText(/Initial Attachment \(optional\)/i), certLog);
    await user.click(screen.getByRole('button', { name: /Submit Ticket/i }));

    expect(
      await screen.findByRole('heading', { name: /Ticket #502 · Globex SAML certificate rotation/i }),
    ).toBeInTheDocument();
    expect(await screen.findByText('saml-cert.log')).toBeInTheDocument();
  });

  it('completes Admin workflow: dropdown assignment, 409 STALE_VERSION recovery, and 401 session expiry redirect', async () => {
    const user = userEvent.setup();
    renderAppAt(['/login']);

    await user.type(await screen.findByLabelText(/Email address/i), 'admin@nectar.test');
    await user.type(screen.getByLabelText(/Password/i), 'AdminPass!1');
    await user.click(screen.getByRole('button', { name: /^Sign in$/i }));

    // Admin sidebar contains privileged routes
    const adminNav = await screen.findByRole('navigation', { name: 'Primary Navigation' });
    expect(within(adminNav).getByRole('link', { name: /^Users$/i })).toBeInTheDocument();
    expect(within(adminNav).getByRole('link', { name: /^Invitations$/i })).toBeInTheDocument();

    await user.click(within(adminNav).getByRole('link', { name: /^Tickets$/i }));
    const ticketLinks = await screen.findAllByRole('link', {
      name: /#501 · Unassigned webhook retry timeout/i,
    });
    await user.click(ticketLinks[0]);

    // Admin loads Support Agent dropdown via GET /users?role=Support Agent
    const agentSelect = await screen.findByLabelText(/^Support Agent$/i);
    await waitFor(() => {
      expect(within(agentSelect).getByRole('option', { name: /Cara Agent/i })).toBeInTheDocument();
    });
    await user.selectOptions(agentSelect, '202');
    await user.click(screen.getByRole('button', { name: /Assign Ticket/i }));
    expect(await screen.findByText(/Ticket assigned to Cara Agent\./i)).toBeInTheDocument();

    // Simulate concurrent server update (v2 -> v3), then Admin attempts edit -> 409 STALE_VERSION
    server.bumpTicketVersion(501);
    const titleInput = screen.getByLabelText(/^Title$/i);
    await user.clear(titleInput);
    await user.type(titleInput, 'Admin stale edit draft');
    await user.click(screen.getByRole('button', { name: /Save Changes/i }));

    expect(await screen.findByText(/Concurrent Update Detected \(409\)/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/^Title$/i)).toHaveValue('Admin stale edit draft');

    // Reload latest ticket syncs server version and state
    await user.click(screen.getByRole('button', { name: /Reload latest ticket/i }));
    await waitFor(() => {
      expect(screen.getByLabelText(/^Title$/i)).toHaveValue('Unassigned webhook retry timeout');
    });
    expect(screen.getByText(/v3/)).toBeInTheDocument();

    // Verify 401 session expiry clears token and redirects to /login with notice
    server.triggerNextAuthExpired();
    await user.click(
      within(screen.getByRole('navigation', { name: 'Primary Navigation' })).getByRole('link', {
        name: /^Tickets$/i,
      }),
    );
    expect(await screen.findByRole('heading', { name: /Sign in to NectarDesk/i })).toBeInTheDocument();
    expect(screen.getByText(/Access token has expired\./i)).toBeInTheDocument();
    expect(getStoredToken()).toBeNull();
  });

  it('redirects unauthorized roles cleanly to /unauthorized on guarded routes', async () => {
    setStoredToken('jwt-for-agent@nectar.test');
    const agentView = renderAppAt(['/tickets/new']);
    expect(
      await screen.findByRole('heading', { name: /You do not have permission to view this page/i }),
    ).toBeInTheDocument();
    agentView.unmount();

    setStoredToken('jwt-for-customer@acme.test');
    const customerView = renderAppAt(['/crm/companies']);
    expect(
      await screen.findByRole('heading', { name: /You do not have permission to view this page/i }),
    ).toBeInTheDocument();
    customerView.unmount();

    setStoredToken('jwt-for-lead@nectar.test');
    renderAppAt(['/admin/users']);
    expect(
      await screen.findByRole('heading', { name: /You do not have permission to view this page/i }),
    ).toBeInTheDocument();
  });
});
