import { apiClient } from './client';

/**
 * GET /api/v1/notifications
 */
export async function listNotifications({ unread_only = false, limit = 20, offset = 0 } = {}) {
  const response = await apiClient.get('/notifications', {
    params: {
      unread_only: Boolean(unread_only),
      limit,
      offset,
    },
  });
  return response.data;
}

/**
 * GET /api/v1/notifications/unread-count
 */
export async function getUnreadNotificationCount() {
  const response = await apiClient.get('/notifications/unread-count');
  return response.data;
}

/**
 * POST /api/v1/notifications/{notification_id}/read
 */
export async function markNotificationRead(notificationId) {
  const response = await apiClient.post(`/notifications/${notificationId}/read`);
  return response.data;
}

/**
 * POST /api/v1/notifications/read-all
 */
export async function markAllNotificationsRead() {
  const response = await apiClient.post('/notifications/read-all');
  return response.data;
}
