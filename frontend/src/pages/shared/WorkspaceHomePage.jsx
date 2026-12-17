import { Link } from 'react-router-dom';
import { RoleBadge } from '../../components/common/RoleBadge';
import { getNavigationForRole, USER_ROLES } from '../../constants/roles';
import { useAuth } from '../../context/AuthContext';

const ROLE_SUMMARIES = {
  [USER_ROLES.CUSTOMER]:
    'Raise support tickets, follow public updates, upload attachments, and reopen resolved issues within 7 days.',
  [USER_ROLES.SUPPORT_AGENT]:
    'Work on assigned tickets, post public replies or internal notes, inspect CRM records, and track SLAs.',
  [USER_ROLES.TEAM_LEAD]:
    'Oversee team queues, monitor SLA breaches and escalations, assign tickets, and manage CRM accounts.',
  [USER_ROLES.ADMIN]:
    'Administer internal staff, agent availability, company invitations, SLA targets, and support operations.',
};

export function WorkspaceHomePage() {
  const { user } = useAuth();
  const quickLinks = getNavigationForRole(user?.role).filter((item) => item.to !== '/workspace');

  return (
    <div className="space-y-6">
      <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-1">
            <p className="text-xs font-semibold uppercase tracking-wide text-brand-600">
              Authenticated Workspace
            </p>
            <h1 className="text-2xl font-semibold text-slate-900">
              Welcome, {user?.full_name}
            </h1>
            <p className="max-w-2xl text-sm text-slate-600">
              {ROLE_SUMMARIES[user?.role] || 'Manage your support workflows in NectarDesk.'}
            </p>
          </div>
          {user?.role && <RoleBadge role={user.role} />}
        </div>

        <dl className="mt-6 grid grid-cols-1 gap-4 border-t border-slate-100 pt-5 sm:grid-cols-3">
          <div>
            <dt className="text-xs font-medium text-slate-500">Email</dt>
            <dd className="mt-0.5 text-sm font-medium text-slate-900">{user?.email}</dd>
          </div>
          <div>
            <dt className="text-xs font-medium text-slate-500">Account Status</dt>
            <dd className="mt-0.5 text-sm font-medium text-slate-900">
              {user?.is_active ? 'Active' : 'Inactive'}
            </dd>
          </div>
          <div>
            <dt className="text-xs font-medium text-slate-500">Scope</dt>
            <dd className="mt-0.5 text-sm font-medium text-slate-900">
              {user?.company_id ? `Company #${user.company_id}` : 'Internal Support Team'}
            </dd>
          </div>
        </dl>
      </section>

      <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="text-base font-semibold text-slate-900">Permitted Sections</h2>
        <p className="mt-1 text-sm text-slate-500">
          Navigation items enabled for your role.
        </p>
        <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {quickLinks.map((item) => (
            <Link
              key={item.to}
              to={item.to}
              className="rounded-lg border border-slate-200 px-4 py-3 text-sm font-medium text-slate-800 transition-colors hover:border-brand-500 hover:bg-brand-50/40 hover:text-brand-700"
            >
              {item.label}
            </Link>
          ))}
        </div>
      </section>
    </div>
  );
}
