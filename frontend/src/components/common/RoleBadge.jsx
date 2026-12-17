import { USER_ROLES } from '../../constants/roles';

const ROLE_STYLES = {
  [USER_ROLES.CUSTOMER]: 'bg-sky-50 text-sky-700 ring-sky-200',
  [USER_ROLES.SUPPORT_AGENT]: 'bg-emerald-50 text-emerald-700 ring-emerald-200',
  [USER_ROLES.TEAM_LEAD]: 'bg-amber-50 text-amber-800 ring-amber-200',
  [USER_ROLES.ADMIN]: 'bg-indigo-50 text-indigo-700 ring-indigo-200',
};

export function RoleBadge({ role }) {
  const tone = ROLE_STYLES[role] || 'bg-slate-100 text-slate-700 ring-slate-200';
  return (
    <span
      className={`inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${tone}`}
    >
      {role}
    </span>
  );
}
