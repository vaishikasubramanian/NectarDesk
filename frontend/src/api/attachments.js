import {
  ALLOWED_ATTACHMENT_EXTENSIONS,
  DEFAULT_MAX_ATTACHMENT_SIZE_BYTES,
} from '../constants/tickets';
import { apiClient } from './client';

/**
 * Immediate UX pre-check before uploading. Backend still enforces size limits,
 * filename sanitization, and magic-byte / UTF-8 content inspection authoritatively.
 */
export function validateAttachmentClientSide(
  file,
  maxSizeBytes = DEFAULT_MAX_ATTACHMENT_SIZE_BYTES,
) {
  if (!file) {
    return 'Please select a file to upload.';
  }
  const name = String(file.name || '').trim();
  const dotIdx = name.lastIndexOf('.');
  const ext = dotIdx >= 0 ? name.slice(dotIdx).toLowerCase() : '';
  if (!ext || !ALLOWED_ATTACHMENT_EXTENSIONS.includes(ext)) {
    return `Unsupported file type. Allowed formats: ${ALLOWED_ATTACHMENT_EXTENSIONS.join(', ')}.`;
  }
  if (typeof file.size === 'number') {
    if (file.size <= 0) {
      return 'Attachment file cannot be empty.';
    }
    if (file.size > maxSizeBytes) {
      const maxMb = (maxSizeBytes / (1024 * 1024)).toFixed(1).replace(/\.0$/, '');
      return `Attachment exceeds maximum allowed size of ${maxMb} MB.`;
    }
  }
  return null;
}

/**
 * Safely extract a download filename from Content-Disposition (RFC 5987 or quoted),
 * stripping any directory segments.
 */
export function parseFilenameFromContentDisposition(headerValue, fallbackFilename = 'attachment') {
  if (typeof headerValue === 'string' && headerValue.trim()) {
    const utf8Match = headerValue.match(/filename\*\s*=\s*UTF-8''([^;]+)/i);
    if (utf8Match?.[1]) {
      try {
        const decoded = decodeURIComponent(utf8Match[1].trim());
        const base = decoded.split(/[/\\]/).pop();
        if (base) return base;
      } catch {
        // Fall through to quoted filename / fallback
      }
    }

    const asciiMatch = headerValue.match(/filename\s*=\s*"([^"]+)"/i);
    if (asciiMatch?.[1]) {
      const base = asciiMatch[1].split(/[/\\]/).pop();
      if (base) return base;
    }
  }
  return String(fallbackFilename || 'attachment').split(/[/\\]/).pop() || 'attachment';
}

/**
 * GET /api/v1/tickets/{ticket_id}/attachments
 */
export async function listTicketAttachments(ticketId, { limit = 50, offset = 0 } = {}) {
  const response = await apiClient.get(`/tickets/${ticketId}/attachments`, {
    params: { limit, offset },
  });
  return response.data;
}

/**
 * POST /api/v1/tickets/{ticket_id}/attachments
 */
export async function uploadTicketAttachment(ticketId, file, { commentId = null } = {}) {
  const formData = new FormData();
  formData.append('file', file);
  if (commentId !== null && commentId !== undefined) {
    formData.append('comment_id', String(commentId));
  }

  const response = await apiClient.post(`/tickets/${ticketId}/attachments`, formData, {
    headers: {
      'Content-Type': 'multipart/form-data',
    },
  });
  return response.data;
}

/**
 * GET /api/v1/attachments/{attachment_id}/download
 * Uses Axios with Bearer token (rather than unauthenticated <a href>) and saves Blob safely.
 */
export async function downloadAttachment(attachmentId, fallbackFilename = 'attachment') {
  const response = await apiClient.get(`/attachments/${attachmentId}/download`, {
    responseType: 'blob',
  });
  const disposition = response.headers?.['content-disposition'];
  const downloadName = parseFilenameFromContentDisposition(disposition, fallbackFilename);
  const blobUrl = window.URL.createObjectURL(response.data);
  try {
    const anchor = document.createElement('a');
    anchor.href = blobUrl;
    anchor.download = downloadName;
    document.body.appendChild(anchor);
    anchor.click();
    document.body.removeChild(anchor);
  } finally {
    window.URL.revokeObjectURL(blobUrl);
  }
  return downloadName;
}
