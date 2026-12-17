import { apiClient } from './client';

/**
 * GET /api/v1/ai/tickets/{ticket_id}/categorize
 * Staff-only: returns stored AI category prediction or a read-only live fallback.
 */
export async function getAiCategorySuggestion(ticketId) {
  const response = await apiClient.get(`/ai/tickets/${ticketId}/categorize`);
  return response.data;
}

/**
 * POST /api/v1/ai/tickets/{ticket_id}/categorize
 * Staff-only: refreshes persisted AI category prediction using optimistic concurrency.
 */
export async function refreshAiCategorySuggestion(ticketId, { version }) {
  const response = await apiClient.post(`/ai/tickets/${ticketId}/categorize`, {
    version,
  });
  return response.data;
}

/**
 * GET /api/v1/ai/tickets/{ticket_id}/priority
 * Staff-only: returns stored AI priority suggestion or read-only live fallback.
 */
export async function getAiPrioritySuggestion(ticketId) {
  const response = await apiClient.get(`/ai/tickets/${ticketId}/priority`);
  return response.data;
}

/**
 * POST /api/v1/ai/tickets/{ticket_id}/priority
 * Staff-only: refreshes persisted AI priority suggestion using optimistic concurrency.
 */
export async function refreshAiPrioritySuggestion(ticketId, { version }) {
  const response = await apiClient.post(`/ai/tickets/${ticketId}/priority`, {
    version,
  });
  return response.data;
}

/**
 * GET /api/v1/ai/tickets/{ticket_id}/sentiment
 * Staff-only: returns stored sentiment/urgency or read-only live evaluation.
 */
export async function getAiSentiment(ticketId) {
  const response = await apiClient.get(`/ai/tickets/${ticketId}/sentiment`);
  return response.data;
}

/**
 * POST /api/v1/ai/tickets/{ticket_id}/sentiment
 * Staff-only: refreshes unreviewed ticket sentiment/urgency using optimistic concurrency.
 */
export async function refreshAiSentiment(ticketId, { version }) {
  const response = await apiClient.post(`/ai/tickets/${ticketId}/sentiment`, {
    version,
  });
  return response.data;
}

/**
 * PATCH /api/v1/ai/tickets/{ticket_id}/sentiment-review
 * Staff-only: confirms or overrides ticket sentiment/urgency with optimistic concurrency.
 */
export async function reviewAiSentiment(
  ticketId,
  { version, sentiment_label, is_urgent_or_angry },
) {
  const payload = { version };
  if (sentiment_label !== undefined && sentiment_label !== null) {
    payload.sentiment_label = sentiment_label;
  }
  if (typeof is_urgent_or_angry === 'boolean') {
    payload.is_urgent_or_angry = is_urgent_or_angry;
  }
  const response = await apiClient.patch(`/ai/tickets/${ticketId}/sentiment-review`, payload);
  return response.data;
}

/**
 * GET /api/v1/ai/tickets/{ticket_id}/reply-suggestion
 * Staff-only: generates an editable, non-persisted reply draft (never auto-sent).
 */
export async function getAiReplySuggestion(ticketId) {
  const response = await apiClient.get(`/ai/tickets/${ticketId}/reply-suggestion`);
  return response.data;
}

/**
 * POST /api/v1/ai/tickets/{ticket_id}/reply-suggestion
 * Staff-only: regenerates an editable, non-persisted reply draft (never auto-sent).
 */
export async function regenerateAiReplySuggestion(ticketId, options = {}) {
  const includeCustomerComment =
    typeof options?.include_latest_customer_comment === 'boolean'
      ? options.include_latest_customer_comment
      : true;
  const response = await apiClient.post(`/ai/tickets/${ticketId}/reply-suggestion`, {
    include_latest_customer_comment: includeCustomerComment,
  });
  return response.data;
}
