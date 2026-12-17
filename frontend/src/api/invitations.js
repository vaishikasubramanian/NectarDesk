import { apiClient } from './client';

/**
 * GET /api/v1/invitations (Admin only)
 */
export async function listInvitations({ company_id, is_active, limit = 20, offset = 0 } = {}) {
  const params = { limit, offset };
  if (company_id) params.company_id = Number(company_id);
  if (typeof is_active === 'boolean') params.is_active = is_active;
  const response = await apiClient.get('/invitations', { params });
  return response.data;
}

/**
 * POST /api/v1/invitations (Admin only)
 * Returns InvitationCreatedResponse containing plaintext `invitation_code` once.
 */
export async function createInvitation(payload) {
  const body = {
    company_id: Number(payload.company_id),
  };
  if (typeof payload.label === 'string' && payload.label.trim()) {
    body.label = payload.label.trim();
  }
  if (payload.max_uses !== undefined && payload.max_uses !== null && payload.max_uses !== '') {
    body.max_uses = Number(payload.max_uses);
  }
  if (payload.expires_at) {
    body.expires_at = payload.expires_at;
  }

  const response = await apiClient.post('/invitations', body);
  return response.data;
}

/**
 * POST /api/v1/invitations/{invitation_id}/revoke (Admin only)
 */
export async function revokeInvitation(invitationId) {
  const response = await apiClient.post(`/invitations/${invitationId}/revoke`);
  return response.data;
}
