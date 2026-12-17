import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  downloadAttachment,
  listTicketAttachments,
  parseFilenameFromContentDisposition,
  uploadTicketAttachment,
  validateAttachmentClientSide,
} from '../api/attachments';
import { apiClient } from '../api/client';
import { listCompanies, listContacts, listSupportAgents } from '../api/crm';
import {
  addTicketComment,
  assignTicket,
  buildTicketListParams,
  createTicket,
  reopenTicket,
  transitionTicketStatus,
  updateTicket,
} from '../api/tickets';
import { EmptyState } from '../components/common/EmptyState';
import { Pagination } from '../components/common/Pagination';
import { ConflictBanner } from '../components/tickets/ConflictBanner';
import { PriorityBadge, SlaTimerBadge, StatusBadge } from '../components/tickets/TicketBadges';
import { USER_ROLES } from '../constants/roles';
import { getAllowedStaffNextStatuses } from '../constants/tickets';

describe('Sub-checkpoint 6.2.A: Ticket API wrappers, constants, and shared UI helpers', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('builds role-safe ticket list params without sending forbidden Customer/Agent filters', () => {
    const raw = {
      company_id: 5,
      assigned_to_id: 9,
      unassigned_only: true,
      sla_breached: true,
      is_urgent_or_angry: true,
      status: 'Open',
      priority: 'High',
      search: '  vpn timeout  ',
      limit: 20,
      offset: 0,
    };

    expect(buildTicketListParams(raw, USER_ROLES.CUSTOMER)).toEqual({
      status: 'Open',
      priority: 'High',
      search: 'vpn timeout',
      limit: 20,
      offset: 0,
    });

    expect(buildTicketListParams(raw, USER_ROLES.SUPPORT_AGENT)).toEqual({
      company_id: 5,
      status: 'Open',
      priority: 'High',
      sla_breached: true,
      is_urgent_or_angry: true,
      search: 'vpn timeout',
      limit: 20,
      offset: 0,
    });

    expect(buildTicketListParams(raw, USER_ROLES.TEAM_LEAD)).toEqual({
      company_id: 5,
      assigned_to_id: 9,
      unassigned_only: true,
      status: 'Open',
      priority: 'High',
      sla_breached: true,
      is_urgent_or_angry: true,
      search: 'vpn timeout',
      limit: 20,
      offset: 0,
    });
  });

  it('matches backend allowed staff status transitions and ticket/comment request schemas', async () => {
    expect(getAllowedStaffNextStatuses('New')).toEqual([]);
    expect(getAllowedStaffNextStatuses('Open')).toEqual([
      'In Progress',
      'Waiting on Customer',
      'Resolved',
    ]);
    expect(getAllowedStaffNextStatuses('Waiting on Customer')).toEqual([
      'In Progress',
      'Resolved',
    ]);
    expect(getAllowedStaffNextStatuses('Resolved')).toEqual(['Closed']);
    expect(getAllowedStaffNextStatuses('Closed')).toEqual([]);

    const postSpy = vi.spyOn(apiClient, 'post').mockResolvedValue({ data: { id: 1 } });
    const patchSpy = vi.spyOn(apiClient, 'patch').mockResolvedValue({ data: { id: 1 } });

    // Customer create never forwards contact_id or company_id
    await createTicket(
      {
        title: 'Cannot sign in',
        description: 'Login page gives 500 error',
        category: 'Bug',
        priority: 'Urgent',
        contact_id: 99,
        company_id: 88,
      },
      USER_ROLES.CUSTOMER,
    );
    expect(postSpy).toHaveBeenCalledWith('/tickets', {
      title: 'Cannot sign in',
      description: 'Login page gives 500 error',
      category: 'Bug',
      priority: 'Urgent',
    });

    // Staff create forwards numeric contact_id
    await createTicket(
      {
        title: 'Phone request',
        description: 'Opened on behalf of customer',
        category: 'General',
        priority: 'Medium',
        contact_id: '14',
      },
      USER_ROLES.TEAM_LEAD,
    );
    expect(postSpy).toHaveBeenCalledWith('/tickets', {
      title: 'Phone request',
      description: 'Opened on behalf of customer',
      category: 'General',
      priority: 'Medium',
      contact_id: 14,
    });

    // Customer comment omits is_internal completely
    await addTicketComment(
      7,
      { body: 'Customer reply', is_internal: true },
      USER_ROLES.CUSTOMER,
    );
    expect(postSpy).toHaveBeenCalledWith('/tickets/7/comments', { body: 'Customer reply' });

    // Staff internal note sends is_internal: true
    await addTicketComment(
      7,
      { body: 'Private note', is_internal: true },
      USER_ROLES.SUPPORT_AGENT,
    );
    expect(postSpy).toHaveBeenCalledWith('/tickets/7/comments', {
      body: 'Private note',
      is_internal: true,
    });

    await updateTicket(7, { version: 2, priority: 'Urgent' });
    expect(patchSpy).toHaveBeenCalledWith('/tickets/7', { version: 2, priority: 'Urgent' });

    await transitionTicketStatus(7, { version: 3, status: 'Resolved', note: ' Fixed ' });
    expect(postSpy).toHaveBeenCalledWith('/tickets/7/status', {
      version: 3,
      status: 'Resolved',
      note: 'Fixed',
    });

    await reopenTicket(7, { version: 4, reason: ' Still broken ' });
    expect(postSpy).toHaveBeenCalledWith('/tickets/7/reopen', {
      version: 4,
      reason: 'Still broken',
    });

    await assignTicket(7, { version: 5, assigned_to_id: '12' });
    expect(postSpy).toHaveBeenCalledWith('/tickets/7/assign', {
      version: 5,
      assigned_to_id: 12,
    });
  });

  it('validates attachments client-side, uploads FormData, parses headers, and downloads Blobs', async () => {
    expect(validateAttachmentClientSide({ name: 'malware.exe', size: 100 })).toMatch(
      /Unsupported file type/i,
    );
    expect(validateAttachmentClientSide({ name: 'empty.txt', size: 0 })).toMatch(/empty/i);
    expect(
      validateAttachmentClientSide({ name: 'huge.pdf', size: 5 * 1024 * 1024 + 1 }),
    ).toMatch(/5 MB/i);
    expect(validateAttachmentClientSide({ name: 'invoice.PDF', size: 1024 })).toBeNull();

    expect(
      parseFilenameFromContentDisposition(
        'attachment; filename="r_sum_.txt"; filename*=UTF-8\'\'r%C3%A9sum%C3%A9%20notes.txt',
      ),
    ).toBe('résumé notes.txt');
    expect(
      parseFilenameFromContentDisposition('attachment; filename="report.pdf"'),
    ).toBe('report.pdf');

    const postSpy = vi.spyOn(apiClient, 'post').mockResolvedValue({ data: { id: 5 } });
    const getSpy = vi.spyOn(apiClient, 'get').mockResolvedValue({
      data: new Blob(['pdf'], { type: 'application/pdf' }),
      headers: { 'content-disposition': 'attachment; filename="safe.pdf"' },
    });

    const fakeFile = new File(['hello'], 'notes.txt', { type: 'text/plain' });
    await uploadTicketAttachment(3, fakeFile, { commentId: 11 });
    expect(postSpy).toHaveBeenCalledTimes(1);
    const [url, body] = postSpy.mock.calls[0];
    expect(url).toBe('/tickets/3/attachments');
    expect(body).toBeInstanceOf(FormData);
    expect(body.get('file')).toBe(fakeFile);
    expect(body.get('comment_id')).toBe('11');

    await listTicketAttachments(3);
    expect(getSpy).toHaveBeenCalledWith('/tickets/3/attachments', {
      params: { limit: 50, offset: 0 },
    });

    const origCreateUrl = window.URL.createObjectURL;
    const origRevokeUrl = window.URL.revokeObjectURL;
    const createUrlMock = vi.fn().mockReturnValue('blob:http://localhost/123');
    const revokeUrlMock = vi.fn();
    window.URL.createObjectURL = createUrlMock;
    window.URL.revokeObjectURL = revokeUrlMock;
    const clickSpy = vi
      .spyOn(HTMLAnchorElement.prototype, 'click')
      .mockImplementation(() => {});

    try {
      const downloadedName = await downloadAttachment(9, 'fallback.pdf');
      expect(downloadedName).toBe('safe.pdf');
      expect(getSpy).toHaveBeenCalledWith('/attachments/9/download', { responseType: 'blob' });
      expect(createUrlMock).toHaveBeenCalledTimes(1);
      expect(clickSpy).toHaveBeenCalledTimes(1);
      expect(revokeUrlMock).toHaveBeenCalledWith('blob:http://localhost/123');
    } finally {
      window.URL.createObjectURL = origCreateUrl;
      window.URL.revokeObjectURL = origRevokeUrl;
    }
  });

  it('calls CRM and Admin Support Agent endpoints with clean query parameters', async () => {
    const getSpy = vi.spyOn(apiClient, 'get').mockResolvedValue({ data: { items: [], total: 0 } });

    await listCompanies({ search: ' Acme ', is_active: true });
    expect(getSpy).toHaveBeenCalledWith('/companies', {
      params: { limit: 100, offset: 0, search: 'Acme', is_active: true },
    });

    await listContacts({ company_id: 2, is_active: true });
    expect(getSpy).toHaveBeenCalledWith('/contacts', {
      params: { limit: 100, offset: 0, company_id: 2, is_active: true },
    });

    await listSupportAgents();
    expect(getSpy).toHaveBeenCalledWith('/users', {
      params: { role: USER_ROLES.SUPPORT_AGENT, limit: 100, offset: 0, is_active: true },
    });
  });

  it('renders Customer-safe SLA badges, Pagination, EmptyState, and interactive ConflictBanner', async () => {
    const user = userEvent.setup();
    const onPageChange = vi.fn();
    const onReload = vi.fn();

    const breachedLikeTicket = {
      status: 'Open',
      sla_paused_at: null,
      first_response_breached_at: '2026-12-16T01:00:00Z',
      escalated_at: '2026-12-16T01:05:00Z',
    };

    const { rerender } = render(
      <div>
        <StatusBadge status="Waiting on Customer" />
        <PriorityBadge priority="Urgent" />
        <SlaTimerBadge ticket={breachedLikeTicket} isStaff={false} />
        <Pagination total={45} limit={20} offset={20} onPageChange={onPageChange} />
        <EmptyState title="No tickets found" description="Try adjusting filters." />
        <ConflictBanner visible onReload={onReload} />
      </div>,
    );

    // Customer never sees SLA breach or escalation warning even if fields were present
    expect(screen.getByText('SLA Active')).toBeInTheDocument();
    expect(screen.queryByText(/Breached/i)).not.toBeInTheDocument();
    expect(screen.getByText('Page 2 of 3')).toBeInTheDocument();
    expect(screen.getByText('No tickets found')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Next' }));
    expect(onPageChange).toHaveBeenCalledWith(40);

    await user.click(screen.getByRole('button', { name: 'Reload latest ticket' }));
    expect(onReload).toHaveBeenCalledTimes(1);

    // Staff sees breach + escalation indicator
    rerender(<SlaTimerBadge ticket={breachedLikeTicket} isStaff />);
    expect(screen.getByText('SLA Breached · Escalated')).toBeInTheDocument();
  });
});
