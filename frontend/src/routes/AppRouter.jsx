import { Navigate, Route, Routes } from 'react-router-dom';
import { AppShell } from '../components/layout/AppShell';
import {
  ADMIN_ONLY_ROLES,
  ALL_ROLES,
  STAFF_ROLES,
  TICKET_CREATOR_ROLES,
} from '../constants/roles';
import { InvitationsPage } from '../pages/admin/InvitationsPage';
import { UsersPage } from '../pages/admin/UsersPage';
import { ForgotPasswordPage } from '../pages/auth/ForgotPasswordPage';
import { LoginPage } from '../pages/auth/LoginPage';
import { RegisterPage } from '../pages/auth/RegisterPage';
import { ResetPasswordPage } from '../pages/auth/ResetPasswordPage';
import { CompaniesPage } from '../pages/crm/CompaniesPage';
import { ContactsPage } from '../pages/crm/ContactsPage';
import { DashboardPage } from '../pages/dashboard/DashboardPage';
import { NotificationsPage } from '../pages/notifications/NotificationsPage';
import { UnauthorizedPage } from '../pages/shared/UnauthorizedPage';
import { WorkspaceHomePage } from '../pages/shared/WorkspaceHomePage';
import { SlaPoliciesPage } from '../pages/sla/SlaPoliciesPage';
import { CreateTicketPage } from '../pages/tickets/CreateTicketPage';
import { TicketDetailPage } from '../pages/tickets/TicketDetailPage';
import { TicketsListPage } from '../pages/tickets/TicketsListPage';
import { ProtectedRoute, PublicOnlyRoute } from './ProtectedRoute';

export function AppRouter() {
  return (
    <Routes>
      <Route element={<PublicOnlyRoute />}>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/register" element={<RegisterPage />} />
        <Route path="/forgot-password" element={<ForgotPasswordPage />} />
        <Route path="/reset-password" element={<ResetPasswordPage />} />
      </Route>

      <Route element={<ProtectedRoute allowedRoles={ALL_ROLES} />}>
        <Route element={<AppShell />}>
          <Route path="/workspace" element={<WorkspaceHomePage />} />
          <Route path="/dashboard" element={<DashboardPage />} />
          <Route path="/tickets" element={<TicketsListPage />} />
          <Route path="/tickets/:ticketId" element={<TicketDetailPage />} />
          <Route path="/notifications" element={<NotificationsPage />} />

          <Route element={<ProtectedRoute allowedRoles={TICKET_CREATOR_ROLES} />}>
            <Route path="/tickets/new" element={<CreateTicketPage />} />
          </Route>

          <Route element={<ProtectedRoute allowedRoles={STAFF_ROLES} />}>
            <Route path="/crm/companies" element={<CompaniesPage />} />
            <Route path="/crm/contacts" element={<ContactsPage />} />
            <Route path="/sla-policies" element={<SlaPoliciesPage />} />
          </Route>

          <Route element={<ProtectedRoute allowedRoles={ADMIN_ONLY_ROLES} />}>
            <Route path="/admin/users" element={<UsersPage />} />
            <Route path="/admin/invitations" element={<InvitationsPage />} />
          </Route>

          <Route path="/unauthorized" element={<UnauthorizedPage />} />
        </Route>
      </Route>

      <Route path="*" element={<Navigate to="/workspace" replace />} />
    </Routes>
  );
}
