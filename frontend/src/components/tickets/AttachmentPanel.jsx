import { useRef, useState } from 'react';
import {
  downloadAttachment,
  uploadTicketAttachment,
  validateAttachmentClientSide,
} from '../../api/attachments';
import { extractApiError } from '../../api/client';
import { ALLOWED_ATTACHMENT_EXTENSIONS } from '../../constants/tickets';
import { ErrorBanner } from '../common/ErrorBanner';

function formatBytes(bytes) {
  if (typeof bytes !== 'number' || bytes < 0) return '';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function AttachmentPanel({
  ticketId,
  ticketStatus,
  isCustomer,
  attachments,
  loading,
  onAttachmentUploaded,
}) {
  const fileInputRef = useRef(null);
  const [selectedFile, setSelectedFile] = useState(null);
  const [uploading, setUploading] = useState(false);
  const [downloadingId, setDownloadingId] = useState(null);
  const [errorState, setErrorState] = useState(null);

  const isClosed = ticketStatus === 'Closed';
  const customerBlockedResolved = isCustomer && ticketStatus === 'Resolved';
  const uploadDisabled = isClosed || customerBlockedResolved;

  async function handleUpload(event) {
    event.preventDefault();
    setErrorState(null);

    const validationMessage = validateAttachmentClientSide(selectedFile);
    if (validationMessage) {
      setErrorState({ code: 'VALIDATION_ERROR', message: validationMessage });
      return;
    }

    setUploading(true);
    try {
      await uploadTicketAttachment(ticketId, selectedFile);
      setSelectedFile(null);
      if (fileInputRef.current) {
        fileInputRef.current.value = '';
      }
      if (onAttachmentUploaded) {
        await onAttachmentUploaded();
      }
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to upload attachment.'));
    } finally {
      setUploading(false);
    }
  }

  async function handleDownload(att) {
    setErrorState(null);
    setDownloadingId(att.id);
    try {
      await downloadAttachment(att.id, att.original_filename);
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to download attachment.'));
    } finally {
      setDownloadingId(null);
    }
  }

  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <div className="flex items-center justify-between border-b border-slate-100 pb-3">
        <h2 className="text-base font-semibold text-slate-900">
          Attachments ({attachments.length})
        </h2>
        <span className="text-xs text-slate-500">Max 5 MB · PDF, PNG, JPG, TXT, CSV, LOG</span>
      </div>

      {errorState && (
        <div className="mt-3">
          <ErrorBanner
            code={errorState.code}
            message={errorState.message}
            onDismiss={() => setErrorState(null)}
          />
        </div>
      )}

      {loading ? (
        <p className="py-4 text-sm text-slate-500">Loading attachments...</p>
      ) : attachments.length === 0 ? (
        <p className="py-4 text-sm text-slate-500">No files attached yet.</p>
      ) : (
        <ul className="mt-3 divide-y divide-slate-100">
          {attachments.map((att) => (
            <li
              key={att.id}
              className="flex flex-wrap items-center justify-between gap-3 py-2.5 text-sm"
            >
              <div className="min-w-0 flex-1">
                <p className="truncate font-medium text-slate-900">{att.original_filename}</p>
                <p className="text-xs text-slate-500">
                  {att.content_type} · {formatBytes(att.file_size_bytes)}
                  {att.uploaded_by_user?.full_name
                    ? ` · Uploaded by ${att.uploaded_by_user.full_name}`
                    : ''}
                </p>
              </div>
              <button
                type="button"
                disabled={downloadingId === att.id}
                onClick={() => handleDownload(att)}
                className="rounded-md border border-slate-300 bg-white px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60"
              >
                {downloadingId === att.id ? 'Downloading...' : 'Download'}
              </button>
            </li>
          ))}
        </ul>
      )}

      {!uploadDisabled ? (
        <form
          onSubmit={handleUpload}
          className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-4"
        >
          <input
            ref={fileInputRef}
            type="file"
            aria-label="Choose attachment file"
            accept={ALLOWED_ATTACHMENT_EXTENSIONS.join(',')}
            onChange={(e) => {
              setErrorState(null);
              setSelectedFile(e.target.files?.[0] || null);
            }}
            className="block max-w-full text-xs text-slate-600 file:mr-3 file:rounded-md file:border file:border-slate-300 file:bg-slate-50 file:px-3 file:py-1.5 file:text-xs file:font-medium file:text-slate-700 hover:file:bg-slate-100"
          />
          <button
            type="submit"
            disabled={uploading || !selectedFile}
            className="rounded-lg bg-slate-800 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-slate-900 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {uploading ? 'Uploading...' : 'Upload file'}
          </button>
        </form>
      ) : (
        <p className="mt-4 border-t border-slate-100 pt-3 text-xs text-slate-500">
          {isClosed
            ? 'Attachments are disabled on Closed tickets.'
            : 'Reopen this Resolved ticket to add new attachments.'}
        </p>
      )}
    </section>
  );
}
