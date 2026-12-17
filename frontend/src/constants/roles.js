/**
 * Exact UserRole enum values defined by the NectarDesk backend (`app/models/enums.py`).
 */
export const USER_ROLES = Object.freeze({
  CUSTOMER: 'Customer',
  SUPPORT_AGENT: 'Support Agent',
  TEAM_LEAD: 'Team Lead',
  ADMIN: 'Admin',
});

export const ALL_ROLES = Object.freeze([
  USER_ROLES.CUSTOMER,
  USER_ROLES.SUPPORT_AGENT,
  USER_ROLES.TEAM_LEAD,
  USER_ROLES.ADMIN,
]);

export const STAFF_ROLES = Object.freeze([
  USER_ROLES.SUPPORT_AGENT,
  USER_ROLES.TEAM_LEAD,
  USER_ROLES.ADMIN,
]);

export const TICKET_CREATOR_ROLES = Object.freeze([
  USER_ROLES.CUSTOMER,
  USER_ROLES.TEAM_LEAD,
  USER_ROLES.ADMIN,
]);

export const LEAD_OR_ADMIN_ROLES = Object.freeze([
  USER_ROLES.TEAM_LEAD,
  USER_ROLES.ADMIN,
]);

export const ADMIN_ONLY_ROLES = Object.freeze([USER_ROLES.ADMIN]);

/**
 * Navigation manifest filtered by role in AppShell and enforced in AppRouter.
 */
export const NAVIGATION_ITEMS = Object.freeze([
  {
    to: '/workspace',
    label: 'Workspace',
    allowedRoles: ALL_ROLES,
    icon: 'home',
  },
  {
    to: '/dashboard',
    label: 'Dashboard',
    allowedRoles: ALL_ROLES,
    icon: 'chart',
  },
  {
    to: '/tickets',
    label: 'Tickets',
    allowedRoles: ALL_ROLES,
    icon: 'ticket',
  },
  {
    to: '/tickets/new',
    label: 'New Ticket',
    allowedRoles: TICKET_CREATOR_ROLES,
    icon: 'plus',
  },
  {
    to: '/crm/companies',
    label: 'Companies',
    allowedRoles: STAFF_ROLES,
    icon: 'building',
  },
  {
    to: '/crm/contacts',
    label: 'Contacts',
    allowedRoles: STAFF_ROLES,
    icon: 'users',
  },
  {
    to: '/notifications',
    label: 'Notifications',
    allowedRoles: ALL_ROLES,
    icon: 'bell',
  },
  {
    to: '/sla-policies',
    label: 'SLA Policies',
    allowedRoles: STAFF_ROLES,
    icon: 'clock',
  },
  {
    to: '/admin/users',
    label: 'Users',
    allowedRoles: ADMIN_ONLY_ROLES,
    icon: 'shield',
  },
  {
    to: '/admin/invitations',
    label: 'Invitations',
    allowedRoles: ADMIN_ONLY_ROLES,
    icon: 'key',
  },
]);

export function getNavigationForRole(role) {
  if (!role) return [];
  return NAVIGATION_ITEMS.filter((item) => item.allowedRoles.includes(role));
}

export function getDefaultRouteForRole(role) {
  return ALL_ROLES.includes(role) ? '/workspace' : '/login';
}
