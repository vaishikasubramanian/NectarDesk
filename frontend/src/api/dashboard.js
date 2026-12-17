import { apiClient } from './client';

/**
 * GET /api/v1/dashboard
 */
export async function fetchDashboard() {
  const response = await apiClient.get('/dashboard');
  return response.data;
}
