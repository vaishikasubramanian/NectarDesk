/**
 * Exact ticket enums, status transition graph, and attachment defaults from the backend.
 */
export const TICKET_CATEGORIES = Object.freeze([
  'Technical',
  'Billing',
  'Account',
  'Bug',
  'Feature Request',
  'General',
]);

export const TICKET_PRIORITIES = Object.freeze([
  'Urgent',
  'High',
  'Medium',
  'Low',
]);

export const SENTIMENT_LABELS = Object.freeze([
  'Positive',
  'Neutral',
  'Negative',
  'Angry',
]);

export const TICKET_STATUSES = Object.freeze([
  'New',
  'Open',
  'In Progress',
  'Waiting on Customer',
  'Resolved',
  'Closed',
]);

/**
 * Staff status transition matrix matching backend `ticket_service._ALLOWED_STAFF_TRANSITIONS`.
 * `New -> Open` happens exclusively through automatic or manual assignment.
 */
export const ALLOWED_STAFF_TRANSITIONS = Object.freeze({
  New: [],
  Open: ['In Progress', 'Waiting on Customer', 'Resolved'],
  'In Progress': ['Open', 'Waiting on Customer', 'Resolved'],
  'Waiting on Customer': ['In Progress', 'Resolved'],
  Resolved: ['Closed'],
  Closed: [],
});

export const ALLOWED_ATTACHMENT_EXTENSIONS = Object.freeze([
  '.pdf',
  '.png',
  '.jpg',
  '.jpeg',
  '.txt',
  '.csv',
  '.log',
]);

export const DEFAULT_MAX_ATTACHMENT_SIZE_BYTES = 5 * 1024 * 1024; // 5 MB

export function getAllowedStaffNextStatuses(currentStatus) {
  return ALLOWED_STAFF_TRANSITIONS[currentStatus] || [];
}
