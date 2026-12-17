import { apiClient } from './client';

/**
 * GET /api/v1/sla-policies (Support Agent, Team Lead, Admin)
 * Returns an unpaginated array of SlaPolicyResponse items.
 */
export async function listSlaPolicies() {
  const response = await apiClient.get('/sla-policies');
  return response.data;
}

/**
 * PATCH /api/v1/sla-policies/{priority} (Admin only)
 */
export async function updateSlaPolicy(priority, payload) {
  const response = await apiClient.patch(`/sla-policies/${encodeURIComponent(priority)}`, payload);
  return response.data;
}
