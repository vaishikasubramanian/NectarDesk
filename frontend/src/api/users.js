import { apiClient } from './client';

/**
 * GET /api/v1/users (Admin only)
 */
export async function listUsers({
  role,
  is_active,
  is_available_for_assignment,
  company_id,
  search,
  limit = 20,
  offset = 0,
} = {}) {
  const params = { limit, offset };
  if (role) params.role = role;
  if (typeof is_active === 'boolean') params.is_active = is_active;
  if (typeof is_available_for_assignment === 'boolean') {
    params.is_available_for_assignment = is_available_for_assignment;
  }
  if (company_id) params.company_id = Number(company_id);
  if (typeof search === 'string' && search.trim()) params.search = search.trim();

  const response = await apiClient.get('/users', { params });
  return response.data;
}

/**
 * POST /api/v1/users (Admin only; internal staff roles only)
 */
export async function createStaffUser(payload) {
  const body = {
    full_name: String(payload.full_name || '').trim(),
    email: String(payload.email || '').trim().toLowerCase(),
    password: String(payload.password || ''),
    role: payload.role,
    is_active: payload.is_active !== undefined ? Boolean(payload.is_active) : true,
  };
  if (payload.role === 'Support Agent') {
    body.is_available_for_assignment = Boolean(payload.is_available_for_assignment);
  }
  const response = await apiClient.post('/users', body);
  return response.data;
}

/**
 * GET /api/v1/users/{user_id} (Admin only)
 */
export async function getUser(userId) {
  const response = await apiClient.get(`/users/${userId}`);
  return response.data;
}

/**
 * PATCH /api/v1/users/{user_id} (Admin only)
 */
export async function updateUser(userId, payload) {
  const response = await apiClient.patch(`/users/${userId}`, payload);
  return response.data;
}

/**
 * PATCH /api/v1/users/{user_id}/availability (Admin only; Support Agent accounts only)
 */
export async function updateAgentAvailability(userId, isAvailable) {
  const response = await apiClient.patch(`/users/${userId}/availability`, {
    is_available_for_assignment: Boolean(isAvailable),
  });
  return response.data;
}
