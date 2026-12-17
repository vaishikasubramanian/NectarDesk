import { USER_ROLES } from '../constants/roles';
import { apiClient } from './client';

function normalizeOptionalCreateString(value) {
  if (typeof value !== 'string') return undefined;
  const trimmed = value.trim();
  return trimmed ? trimmed : undefined;
}

/**
 * GET /api/v1/companies (Support Agent, Team Lead, Admin)
 */
export async function listCompanies({ search, is_active, limit = 100, offset = 0 } = {}) {
  const params = { limit, offset };
  if (typeof search === 'string' && search.trim()) params.search = search.trim();
  if (typeof is_active === 'boolean') params.is_active = is_active;
  const response = await apiClient.get('/companies', { params });
  return response.data;
}

/**
 * POST /api/v1/companies (Team Lead, Admin)
 */
export async function createCompany(payload) {
  const body = {
    name: String(payload.name || '').trim(),
    is_active: payload.is_active !== undefined ? Boolean(payload.is_active) : true,
  };
  const domain = normalizeOptionalCreateString(payload.domain);
  const industry = normalizeOptionalCreateString(payload.industry);
  const phone = normalizeOptionalCreateString(payload.phone);
  const notes = normalizeOptionalCreateString(payload.notes);
  if (domain !== undefined) body.domain = domain;
  if (industry !== undefined) body.industry = industry;
  if (phone !== undefined) body.phone = phone;
  if (notes !== undefined) body.notes = notes;

  const response = await apiClient.post('/companies', body);
  return response.data;
}

/**
 * GET /api/v1/companies/{company_id} (Support Agent, Team Lead, Admin)
 */
export async function getCompany(companyId) {
  const response = await apiClient.get(`/companies/${companyId}`);
  return response.data;
}

/**
 * PATCH /api/v1/companies/{company_id} (Team Lead, Admin)
 */
export async function updateCompany(companyId, payload) {
  const response = await apiClient.patch(`/companies/${companyId}`, payload);
  return response.data;
}

/**
 * GET /api/v1/contacts (Support Agent, Team Lead, Admin)
 */
export async function listContacts({
  company_id,
  is_active,
  search,
  limit = 100,
  offset = 0,
} = {}) {
  const params = { limit, offset };
  if (company_id) params.company_id = company_id;
  if (typeof is_active === 'boolean') params.is_active = is_active;
  if (typeof search === 'string' && search.trim()) params.search = search.trim();
  const response = await apiClient.get('/contacts', { params });
  return response.data;
}

/**
 * POST /api/v1/contacts (Team Lead, Admin)
 */
export async function createContact(payload) {
  const body = {
    company_id: Number(payload.company_id),
    full_name: String(payload.full_name || '').trim(),
    email: String(payload.email || '').trim().toLowerCase(),
    is_active: payload.is_active !== undefined ? Boolean(payload.is_active) : true,
  };
  const phone = normalizeOptionalCreateString(payload.phone);
  const jobTitle = normalizeOptionalCreateString(payload.job_title);
  if (phone !== undefined) body.phone = phone;
  if (jobTitle !== undefined) body.job_title = jobTitle;

  const response = await apiClient.post('/contacts', body);
  return response.data;
}

/**
 * GET /api/v1/contacts/{contact_id} (Support Agent, Team Lead, Admin)
 */
export async function getContact(contactId) {
  const response = await apiClient.get(`/contacts/${contactId}`);
  return response.data;
}

/**
 * PATCH /api/v1/contacts/{contact_id} (Team Lead, Admin)
 * `company_id` and `user_id` are immutable and explicitly excluded.
 */
export async function updateContact(contactId, payload) {
  const sanitized = { ...payload };
  delete sanitized.company_id;
  delete sanitized.user_id;
  const response = await apiClient.patch(`/contacts/${contactId}`, sanitized);
  return response.data;
}

/**
 * GET /api/v1/contacts/{contact_id}/tickets (Support Agent, Team Lead, Admin)
 */
export async function listContactTickets(contactId, { limit = 10, offset = 0 } = {}) {
  const response = await apiClient.get(`/contacts/${contactId}/tickets`, {
    params: { limit, offset },
  });
  return response.data;
}

/**
 * GET /api/v1/users?role=Support%20Agent (Admin only per backend `require_admin` guard)
 */
export async function listSupportAgents({ is_active = true, limit = 100, offset = 0 } = {}) {
  const params = {
    role: USER_ROLES.SUPPORT_AGENT,
    limit,
    offset,
  };
  if (typeof is_active === 'boolean') params.is_active = is_active;
  const response = await apiClient.get('/users', { params });
  return response.data;
}
