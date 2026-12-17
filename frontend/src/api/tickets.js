import { USER_ROLES } from '../constants/roles';
import { apiClient } from './client';

/**
 * Strip blank/null values and enforce backend per-role query parameter restrictions
 * so Customer or Support Agent filters never trigger avoidable 403 errors.
 */
export function buildTicketListParams(rawParams = {}, role = null) {
  const cleaned = {};
  const isCustomer = role === USER_ROLES.CUSTOMER;
  const isAgent = role === USER_ROLES.SUPPORT_AGENT;

  const {
    company_id,
    assigned_to_id,
    unassigned_only,
    contact_id,
    status,
    priority,
    category,
    sla_breached,
    is_urgent_or_angry,
    search,
    limit = 20,
    offset = 0,
  } = rawParams;

  if (!isCustomer && company_id) cleaned.company_id = company_id;
  if (!isCustomer && !isAgent && assigned_to_id) cleaned.assigned_to_id = assigned_to_id;
  if (!isCustomer && !isAgent && unassigned_only === true) cleaned.unassigned_only = true;
  if (contact_id) cleaned.contact_id = contact_id;
  if (status) cleaned.status = status;
  if (priority) cleaned.priority = priority;
  if (category) cleaned.category = category;
  if (!isCustomer && typeof sla_breached === 'boolean') cleaned.sla_breached = sla_breached;
  if (!isCustomer && typeof is_urgent_or_angry === 'boolean') {
    cleaned.is_urgent_or_angry = is_urgent_or_angry;
  }
  if (typeof search === 'string' && search.trim()) cleaned.search = search.trim();
  cleaned.limit = limit;
  cleaned.offset = offset;
  return cleaned;
}

/**
 * GET /api/v1/tickets
 */
export async function listTickets(params = {}, role = null) {
  const response = await apiClient.get('/tickets', {
    params: buildTicketListParams(params, role),
  });
  return response.data;
}

/**
 * POST /api/v1/tickets
 * Customers send only { title, description, category, priority }.
 * Team Lead / Admin include contact_id (and optional company_id).
 */
export async function createTicket(payload, role = null) {
  const body = {
    title: payload.title,
    description: payload.description,
    category: payload.category,
    priority: payload.priority,
  };
  if (role !== USER_ROLES.CUSTOMER && payload.contact_id) {
    body.contact_id = Number(payload.contact_id);
    if (payload.company_id) {
      body.company_id = Number(payload.company_id);
    }
  }
  const response = await apiClient.post('/tickets', body);
  return response.data;
}

/**
 * GET /api/v1/tickets/{ticket_id}
 */
export async function getTicketDetail(ticketId) {
  const response = await apiClient.get(`/tickets/${ticketId}`);
  return response.data;
}

/**
 * PATCH /api/v1/tickets/{ticket_id} (Staff only, optimistic concurrency version required)
 */
export async function updateTicket(ticketId, payload) {
  const response = await apiClient.patch(`/tickets/${ticketId}`, payload);
  return response.data;
}

/**
 * POST /api/v1/tickets/{ticket_id}/status (Staff only, optimistic concurrency version required)
 */
export async function transitionTicketStatus(ticketId, { version, status, note }) {
  const body = { version, status };
  if (typeof note === 'string' && note.trim()) {
    body.note = note.trim();
  }
  const response = await apiClient.post(`/tickets/${ticketId}/status`, body);
  return response.data;
}

/**
 * POST /api/v1/tickets/{ticket_id}/reopen (Customer or authorized Staff, within 7 days)
 */
export async function reopenTicket(ticketId, { version, reason }) {
  const body = { version };
  if (typeof reason === 'string' && reason.trim()) {
    body.reason = reason.trim();
  }
  const response = await apiClient.post(`/tickets/${ticketId}/reopen`, body);
  return response.data;
}

/**
 * POST /api/v1/tickets/{ticket_id}/assign (Team Lead or Admin only)
 */
export async function assignTicket(ticketId, { version, assigned_to_id }) {
  const response = await apiClient.post(`/tickets/${ticketId}/assign`, {
    version,
    assigned_to_id: Number(assigned_to_id),
  });
  return response.data;
}

/**
 * GET /api/v1/tickets/{ticket_id}/comments
 */
export async function listTicketComments(ticketId, { limit = 50, offset = 0 } = {}) {
  const response = await apiClient.get(`/tickets/${ticketId}/comments`, {
    params: { limit, offset },
  });
  return response.data;
}

/**
 * POST /api/v1/tickets/{ticket_id}/comments
 * Customers never send `is_internal`.
 */
export async function addTicketComment(ticketId, { body, is_internal = false }, role = null) {
  const payload = { body };
  if (role !== USER_ROLES.CUSTOMER) {
    payload.is_internal = Boolean(is_internal);
  }
  const response = await apiClient.post(`/tickets/${ticketId}/comments`, payload);
  return response.data;
}
