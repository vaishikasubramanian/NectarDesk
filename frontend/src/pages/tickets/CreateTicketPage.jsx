import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  uploadTicketAttachment,
  validateAttachmentClientSide,
} from '../../api/attachments';
import { extractApiError } from '../../api/client';
import { listCompanies, listContacts } from '../../api/crm';
import { createTicket } from '../../api/tickets';
import { ErrorBanner } from '../../components/common/ErrorBanner';
import { USER_ROLES } from '../../constants/roles';
import {
  ALLOWED_ATTACHMENT_EXTENSIONS,
  TICKET_CATEGORIES,
  TICKET_PRIORITIES,
} from '../../constants/tickets';
import { useAuth } from '../../context/AuthContext';

export function CreateTicketPage() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const isCustomer = user?.role === USER_ROLES.CUSTOMER;

  const [companies, setCompanies] = useState([]);
  const [contacts, setContacts] = useState([]);
  const [loadingLookups, setLoadingLookups] = useState(!isCustomer);

  const [selectedCompanyId, setSelectedCompanyId] = useState('');
  const [contactId, setContactId] = useState('');
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [category, setCategory] = useState(TICKET_CATEGORIES[0]);
  const [priority, setPriority] = useState('Medium');
  const [initialFile, setInitialFile] = useState(null);

  const [submitting, setSubmitting] = useState(false);
  const [errorState, setErrorState] = useState(null);
  const [createdTicketId, setCreatedTicketId] = useState(null);

  useEffect(() => {
    let active = true;
    if (isCustomer) return undefined;

    setLoadingLookups(true);
    Promise.all([
      listCompanies({ is_active: true, limit: 100 }),
      listContacts({ is_active: true, limit: 100 }),
    ])
      .then(([coData, cmtData]) => {
        if (!active) return;
        setCompanies(coData.items || []);
        setContacts(cmtData.items || []);
      })
      .catch((error) => {
        if (!active) return;
        setErrorState(extractApiError(error, 'Failed to load companies and contacts.'));
      })
      .finally(() => {
        if (active) setLoadingLookups(false);
      });

    return () => {
      active = false;
    };
  }, [isCustomer]);

  const filteredContacts = selectedCompanyId
    ? contacts.filter((c) => String(c.company_id) === String(selectedCompanyId))
    : contacts;

  async function handleSubmit(event) {
    event.preventDefault();
    setErrorState(null);

    const trimmedTitle = title.trim();
    const trimmedDesc = description.trim();

    if (!isCustomer && !contactId) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Please select an active CRM contact for this ticket.',
      });
      return;
    }

    if (trimmedTitle.length < 3 || trimmedTitle.length > 200) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Title must be between 3 and 200 characters.',
      });
      return;
    }

    if (trimmedDesc.length < 5 || trimmedDesc.length > 10000) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Description must be between 5 and 10,000 characters.',
      });
      return;
    }

    if (initialFile) {
      const fileError = validateAttachmentClientSide(initialFile);
      if (fileError) {
        setErrorState({ code: 'VALIDATION_ERROR', message: fileError });
        return;
      }
    }

    setSubmitting(true);
    try {
      const created = await createTicket(
        {
          title: trimmedTitle,
          description: trimmedDesc,
          category,
          priority,
          contact_id: isCustomer ? undefined : contactId,
          company_id: isCustomer ? undefined : selectedCompanyId || undefined,
        },
        user?.role,
      );

      if (initialFile) {
        try {
          await uploadTicketAttachment(created.id, initialFile);
        } catch (attachErr) {
          setCreatedTicketId(created.id);
          setErrorState(
            extractApiError(
              attachErr,
              `Ticket #${created.id} was created, but the attachment upload failed.`,
            ),
          );
          return;
        }
      }

      navigate(`/tickets/${created.id}`, { replace: true });
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to create ticket.'));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="mx-auto max-w-2xl space-y-5">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Create Support Ticket</h1>
          <p className="text-sm text-slate-500">
            {isCustomer
              ? 'Describe your issue and our support team will assist you.'
              : 'Create a ticket on behalf of an active CRM contact.'}
          </p>
        </div>
        <Link
          to="/tickets"
          className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Back to tickets
        </Link>
      </div>

      {errorState && (
        <div className="space-y-2">
          <ErrorBanner
            code={errorState.code}
            message={errorState.message}
            onDismiss={() => setErrorState(null)}
          />
          {createdTicketId && (
            <div className="rounded-lg border border-slate-200 bg-white px-4 py-2 text-sm">
              <Link
                to={`/tickets/${createdTicketId}`}
                className="font-semibold text-brand-600 hover:text-brand-700"
              >
                Open created ticket #{createdTicketId} →
              </Link>
            </div>
          )}
        </div>
      )}

      <form
        onSubmit={handleSubmit}
        noValidate
        className="space-y-4 rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
      >
        {!isCustomer && (
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div>
              <label htmlFor="create-company" className="block text-sm font-medium text-slate-700">
                Filter by Company (optional)
              </label>
              <select
                id="create-company"
                value={selectedCompanyId}
                disabled={loadingLookups}
                onChange={(e) => {
                  setSelectedCompanyId(e.target.value);
                  setContactId('');
                }}
                className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600"
              >
                <option value="">All active companies</option>
                {companies.map((co) => (
                  <option key={co.id} value={co.id}>
                    {co.name}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label htmlFor="create-contact" className="block text-sm font-medium text-slate-700">
                Contact
              </label>
              <select
                id="create-contact"
                required
                value={contactId}
                disabled={loadingLookups}
                onChange={(e) => setContactId(e.target.value)}
                className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600"
              >
                <option value="">Select active contact...</option>
                {filteredContacts.map((contact) => (
                  <option key={contact.id} value={contact.id}>
                    {contact.full_name} ({contact.email})
                  </option>
                ))}
              </select>
            </div>
          </div>
        )}

        <div>
          <label htmlFor="ticket-title" className="block text-sm font-medium text-slate-700">
            Subject
          </label>
          <input
            id="ticket-title"
            type="text"
            required
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Concise summary of the issue"
            className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600"
          />
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div>
            <label htmlFor="ticket-category" className="block text-sm font-medium text-slate-700">
              Category
            </label>
            <select
              id="ticket-category"
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600"
            >
              {TICKET_CATEGORIES.map((cat) => (
                <option key={cat} value={cat}>
                  {cat}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="ticket-priority" className="block text-sm font-medium text-slate-700">
              Priority
            </label>
            <select
              id="ticket-priority"
              value={priority}
              onChange={(e) => setPriority(e.target.value)}
              className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600"
            >
              {TICKET_PRIORITIES.map((pr) => (
                <option key={pr} value={pr}>
                  {pr}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div>
          <label htmlFor="ticket-description" className="block text-sm font-medium text-slate-700">
            Description
          </label>
          <textarea
            id="ticket-description"
            rows={5}
            required
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="Include steps to reproduce, error details, and impact..."
            className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600"
          />
        </div>

        <div>
          <label htmlFor="ticket-attachment" className="block text-sm font-medium text-slate-700">
            Initial Attachment (optional)
          </label>
          <input
            id="ticket-attachment"
            type="file"
            accept={ALLOWED_ATTACHMENT_EXTENSIONS.join(',')}
            onChange={(e) => setInitialFile(e.target.files?.[0] || null)}
            className="mt-1 block w-full text-xs text-slate-600 file:mr-3 file:rounded-md file:border file:border-slate-300 file:bg-slate-50 file:px-3 file:py-1.5 file:text-xs file:font-medium file:text-slate-700 hover:file:bg-slate-100"
          />
          <p className="mt-1 text-xs text-slate-500">
            Max 5 MB · Allowed: PDF, PNG, JPG, JPEG, TXT, CSV, LOG
          </p>
        </div>

        <div className="flex justify-end gap-3 border-t border-slate-100 pt-4">
          <Link
            to="/tickets"
            className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            Cancel
          </Link>
          <button
            type="submit"
            disabled={submitting}
            className="rounded-lg bg-brand-600 px-5 py-2 text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
          >
            {submitting ? 'Submitting...' : 'Submit Ticket'}
          </button>
        </div>
      </form>
    </div>
  );
}
