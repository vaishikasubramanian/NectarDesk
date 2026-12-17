import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import {
  getAiCategorySuggestion,
  getAiPrioritySuggestion,
  getAiReplySuggestion,
  getAiSentiment,
  refreshAiCategorySuggestion,
  refreshAiPrioritySuggestion,
  refreshAiSentiment,
  regenerateAiReplySuggestion,
  reviewAiSentiment,
} from '../../api/ai';
import { listTicketAttachments } from '../../api/attachments';
import { extractApiError } from '../../api/client';
import { listSupportAgents } from '../../api/crm';
import {
  assignTicket,
  getTicketDetail,
  listTicketComments,
  reopenTicket,
  transitionTicketStatus,
  updateTicket,
} from '../../api/tickets';
import { AiCopilotCard } from '../../components/ai/AiCopilotCard';
import { ErrorBanner } from '../../components/common/ErrorBanner';
import { LoadingSpinner } from '../../components/common/LoadingSpinner';
import { AttachmentPanel } from '../../components/tickets/AttachmentPanel';
import { CommentThread } from '../../components/tickets/CommentThread';
import { ConflictBanner } from '../../components/tickets/ConflictBanner';
import {
  PriorityBadge,
  SlaTimerBadge,
  StatusBadge,
} from '../../components/tickets/TicketBadges';
import { USER_ROLES } from '../../constants/roles';
import {
  getAllowedStaffNextStatuses,
  TICKET_CATEGORIES,
  TICKET_PRIORITIES,
} from '../../constants/tickets';
import { useAuth } from '../../context/AuthContext';

function formatTimestamp(isoString) {
  if (!isoString) return '—';
  const date = new Date(isoString);
  return Number.isNaN(date.getTime()) ? isoString : date.toLocaleString();
}

export function TicketDetailPage() {
  const { ticketId } = useParams();
  const { user } = useAuth();
  const role = user?.role;
  const isCustomer = role === USER_ROLES.CUSTOMER;
  const isAdmin = role === USER_ROLES.ADMIN;
  const isLeadOrAdmin = role === USER_ROLES.TEAM_LEAD || role === USER_ROLES.ADMIN;

  const [ticket, setTicket] = useState(null);
  const [comments, setComments] = useState([]);
  const [commentsTotal, setCommentsTotal] = useState(0);
  const [attachments, setAttachments] = useState([]);
  const [agents, setAgents] = useState([]);

  const [loading, setLoading] = useState(true);
  const [reloading, setReloading] = useState(false);
  const [errorState, setErrorState] = useState(null);
  const [conflictMessage, setConflictMessage] = useState(null);
  const [actionSuccess, setActionSuccess] = useState(null);

  // Staff edit draft state (preserved across 409 conflicts)
  const [editTitle, setEditTitle] = useState('');
  const [editDescription, setEditDescription] = useState('');
  const [editCategory, setEditCategory] = useState('');
  const [editPriority, setEditPriority] = useState('');
  const [savingEdit, setSavingEdit] = useState(false);

  // Status transition form
  const [nextStatus, setNextStatus] = useState('');
  const [statusNote, setStatusNote] = useState('');
  const [savingStatus, setSavingStatus] = useState(false);

  // Reopen form
  const [reopenReason, setReopenReason] = useState('');
  const [savingReopen, setSavingReopen] = useState(false);

  // Manual assignment form (Team Lead / Admin only)
  const [assignToId, setAssignToId] = useState('');
  const [savingAssign, setSavingAssign] = useState(false);

  // Controlled comment composer draft bridge for AI Suggested Reply insertion (never auto-sends)
  const [commentDraftBody, setCommentDraftBody] = useState('');
  const [commentDraftIsInternal, setCommentDraftIsInternal] = useState(false);
  const commentTextareaRef = useRef(null);

  // Staff-only AI Copilot state (independent loading/error per section)
  const [categorySuggestion, setCategorySuggestion] = useState(null);
  const [loadingCategoryAi, setLoadingCategoryAi] = useState(false);
  const [categoryAiError, setCategoryAiError] = useState(null);
  const [applyingAiCategory, setApplyingAiCategory] = useState(false);
  const [confirmingCategory, setConfirmingCategory] = useState(false);
  const [refreshingCategoryAi, setRefreshingCategoryAi] = useState(false);

  const [prioritySuggestion, setPrioritySuggestion] = useState(null);
  const [loadingPriorityAi, setLoadingPriorityAi] = useState(false);
  const [priorityAiError, setPriorityAiError] = useState(null);
  const [applyingAiPriority, setApplyingAiPriority] = useState(false);
  const [confirmingPriority, setConfirmingPriority] = useState(false);
  const [refreshingPriorityAi, setRefreshingPriorityAi] = useState(false);

  const [sentimentState, setSentimentState] = useState(null);
  const [loadingSentimentAi, setLoadingSentimentAi] = useState(false);
  const [sentimentAiError, setSentimentAiError] = useState(null);
  const [reviewingSentiment, setReviewingSentiment] = useState(false);
  const [refreshingSentimentAi, setRefreshingSentimentAi] = useState(false);

  const [replySuggestion, setReplySuggestion] = useState(null);
  const [loadingReplyAi, setLoadingReplyAi] = useState(false);
  const [replyAiError, setReplyAiError] = useState(null);

  const syncDraftFromTicket = useCallback((loadedTicket) => {
    setEditTitle(loadedTicket.title);
    setEditDescription(loadedTicket.description);
    setEditCategory(loadedTicket.category);
    setEditPriority(loadedTicket.priority);
    const allowed = getAllowedStaffNextStatuses(loadedTicket.status);
    setNextStatus(allowed[0] || '');
    setAssignToId(loadedTicket.assigned_to_id ? String(loadedTicket.assigned_to_id) : '');
  }, []);

  const fetchLiveCategorySuggestion = useCallback(
    async (targetTicketId) => {
      if (isCustomer || !targetTicketId) return;
      setLoadingCategoryAi(true);
      setCategoryAiError(null);
      try {
        const data = await getAiCategorySuggestion(targetTicketId);
        setCategorySuggestion(data);
      } catch (error) {
        setCategoryAiError(
          extractApiError(error, 'Unable to load AI category suggestion for this ticket.'),
        );
      } finally {
        setLoadingCategoryAi(false);
      }
    },
    [isCustomer],
  );

  const fetchLivePrioritySuggestion = useCallback(
    async (targetTicketId) => {
      if (isCustomer || !targetTicketId) return;
      setLoadingPriorityAi(true);
      setPriorityAiError(null);
      try {
        const data = await getAiPrioritySuggestion(targetTicketId);
        setPrioritySuggestion(data);
      } catch (error) {
        setPriorityAiError(
          extractApiError(error, 'Unable to load AI priority suggestion for this ticket.'),
        );
      } finally {
        setLoadingPriorityAi(false);
      }
    },
    [isCustomer],
  );

  const fetchLiveSentiment = useCallback(
    async (targetTicketId) => {
      if (isCustomer || !targetTicketId) return;
      setLoadingSentimentAi(true);
      setSentimentAiError(null);
      try {
        const data = await getAiSentiment(targetTicketId);
        setSentimentState(data);
      } catch (error) {
        setSentimentAiError(
          extractApiError(error, 'Unable to evaluate customer sentiment for this ticket.'),
        );
      } finally {
        setLoadingSentimentAi(false);
      }
    },
    [isCustomer],
  );

  const fetchMissingAiSuggestions = useCallback(
    async (loadedTicket) => {
      if (isCustomer || !loadedTicket) {
        setCategorySuggestion(null);
        setCategoryAiError(null);
        setPrioritySuggestion(null);
        setPriorityAiError(null);
        setSentimentState(null);
        setSentimentAiError(null);
        return;
      }

      const tasks = [];
      if (loadedTicket.ai_predicted_category == null) {
        tasks.push(fetchLiveCategorySuggestion(loadedTicket.id));
      } else {
        setCategorySuggestion(null);
        setCategoryAiError(null);
      }

      if (loadedTicket.ai_predicted_priority === null) {
        tasks.push(fetchLivePrioritySuggestion(loadedTicket.id));
      } else {
        setPrioritySuggestion(null);
        setPriorityAiError(null);
      }

      if (loadedTicket.ai_sentiment_label === null && !loadedTicket.ai_sentiment_reviewed) {
        tasks.push(fetchLiveSentiment(loadedTicket.id));
      } else {
        setSentimentState(null);
        setSentimentAiError(null);
      }

      if (tasks.length > 0) {
        await Promise.all(tasks);
      }
    },
    [
      fetchLiveCategorySuggestion,
      fetchLivePrioritySuggestion,
      fetchLiveSentiment,
      isCustomer,
    ],
  );

  const loadAll = useCallback(
    async ({ syncDraft = true } = {}) => {
      const [tData, cData, aData] = await Promise.all([
        getTicketDetail(ticketId),
        listTicketComments(ticketId),
        listTicketAttachments(ticketId),
      ]);
      setTicket(tData);
      setComments(cData.items || []);
      setCommentsTotal(cData.total ?? 0);
      setAttachments(aData.items || []);
      setReplySuggestion(null);
      setReplyAiError(null);
      if (syncDraft) {
        syncDraftFromTicket(tData);
      }
      if (!isCustomer) {
        await fetchMissingAiSuggestions(tData);
      } else {
        setCategorySuggestion(null);
        setCategoryAiError(null);
        setPrioritySuggestion(null);
        setPriorityAiError(null);
        setSentimentState(null);
        setSentimentAiError(null);
      }
      return tData;
    },
    [fetchMissingAiSuggestions, isCustomer, syncDraftFromTicket, ticketId],
  );

  useEffect(() => {
    let active = true;
    setLoading(true);
    setErrorState(null);
    setConflictMessage(null);
    setActionSuccess(null);

    loadAll({ syncDraft: true })
      .catch((error) => {
        if (active) {
          setErrorState(extractApiError(error, 'Unable to load ticket details.'));
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [loadAll]);

  // Only Admin calls Admin-only GET /api/v1/users?role=Support Agent
  useEffect(() => {
    let active = true;
    if (!isAdmin) return undefined;
    listSupportAgents({ is_active: true, limit: 100 })
      .then((data) => {
        if (active) setAgents(data.items || []);
      })
      .catch(() => {
        // Non-blocking fallback if agent dropdown fails
      });
    return () => {
      active = false;
    };
  }, [isAdmin]);

  async function refreshConversationAndState() {
    const [tData, cData, aData] = await Promise.all([
      getTicketDetail(ticketId),
      listTicketComments(ticketId),
      listTicketAttachments(ticketId),
    ]);
    setTicket(tData);
    setComments(cData.items || []);
    setCommentsTotal(cData.total ?? 0);
    setAttachments(aData.items || []);
    setNextStatus(getAllowedStaffNextStatuses(tData.status)[0] || '');
    setReplySuggestion(null);
    setReplyAiError(null);
    if (!isCustomer && sentimentState !== null) {
      await fetchLiveSentiment(tData.id);
    }
  }

  async function handleReloadLatest() {
    setReloading(true);
    setErrorState(null);
    try {
      await loadAll({ syncDraft: true });
      setConflictMessage(null);
      setActionSuccess('Loaded latest ticket state.');
    } catch (error) {
      setErrorState(extractApiError(error, 'Failed to reload latest ticket state.'));
    } finally {
      setReloading(false);
    }
  }

  function handleMutationError(error, fallbackMessage, setLocalError = setErrorState) {
    const parsed = extractApiError(error, fallbackMessage);
    if (parsed.status === 409 || parsed.code === 'STALE_VERSION') {
      setConflictMessage(parsed.message);
      setActionSuccess(null);
      return;
    }
    setLocalError(parsed);
  }

  async function handleSaveEdits(event) {
    event.preventDefault();
    if (!ticket) return;
    setErrorState(null);
    setActionSuccess(null);

    const payload = { version: ticket.version };
    const trimmedTitle = editTitle.trim();
    const trimmedDesc = editDescription.trim();
    if (trimmedTitle !== ticket.title) payload.title = trimmedTitle;
    if (trimmedDesc !== ticket.description) payload.description = trimmedDesc;
    if (editCategory !== ticket.category) payload.category = editCategory;
    if (editPriority !== ticket.priority) payload.priority = editPriority;

    if (Object.keys(payload).length <= 1) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Change at least one ticket field before saving.',
      });
      return;
    }

    setSavingEdit(true);
    try {
      const updated = await updateTicket(ticket.id, payload);
      setTicket(updated);
      syncDraftFromTicket(updated);
      setConflictMessage(null);
      setActionSuccess('Ticket details updated.');
    } catch (error) {
      handleMutationError(error, 'Failed to update ticket.');
    } finally {
      setSavingEdit(false);
    }
  }

  async function handleStatusTransition(event) {
    event.preventDefault();
    if (!ticket || !nextStatus) return;
    setErrorState(null);
    setActionSuccess(null);

    setSavingStatus(true);
    try {
      const updated = await transitionTicketStatus(ticket.id, {
        version: ticket.version,
        status: nextStatus,
        note: statusNote,
      });
      setTicket(updated);
      syncDraftFromTicket(updated);
      setStatusNote('');
      setConflictMessage(null);
      setActionSuccess(`Ticket status updated to ${updated.status}.`);
    } catch (error) {
      handleMutationError(error, 'Failed to update ticket status.');
    } finally {
      setSavingStatus(false);
    }
  }

  async function handleReopen(event) {
    event.preventDefault();
    if (!ticket) return;
    setErrorState(null);
    setActionSuccess(null);

    setSavingReopen(true);
    try {
      const updated = await reopenTicket(ticket.id, {
        version: ticket.version,
        reason: reopenReason,
      });
      setTicket(updated);
      syncDraftFromTicket(updated);
      setReopenReason('');
      setConflictMessage(null);
      setActionSuccess('Ticket reopened and returned to Open.');
    } catch (error) {
      const parsed = extractApiError(error, 'Failed to reopen ticket.');
      if (parsed.code === 'REOPEN_WINDOW_EXPIRED') {
        setErrorState(parsed);
        try {
          await loadAll({ syncDraft: true });
        } catch {
          // Preserve primary error banner if refresh fails
        }
        return;
      }
      handleMutationError(error, 'Failed to reopen ticket.');
    } finally {
      setSavingReopen(false);
    }
  }

  async function handleAssign(event) {
    event.preventDefault();
    if (!ticket) return;
    setErrorState(null);
    setActionSuccess(null);

    const parsedId = Number(assignToId);
    if (!Number.isInteger(parsedId) || parsedId <= 0) {
      setErrorState({
        code: 'VALIDATION_ERROR',
        message: 'Enter a valid positive Support Agent user ID.',
      });
      return;
    }

    setSavingAssign(true);
    try {
      const updated = await assignTicket(ticket.id, {
        version: ticket.version,
        assigned_to_id: parsedId,
      });
      setTicket(updated);
      syncDraftFromTicket(updated);
      setConflictMessage(null);
      setActionSuccess(
        `Ticket assigned to ${updated.assigned_to_user?.full_name || `User #${parsedId}`}.`,
      );
    } catch (error) {
      handleMutationError(error, 'Failed to assign ticket.');
    } finally {
      setSavingAssign(false);
    }
  }

  async function handleApplyAiCategory(predictedCategory) {
    if (!ticket || isCustomer || !predictedCategory) return;
    setErrorState(null);
    setCategoryAiError(null);
    setActionSuccess(null);

    setApplyingAiCategory(true);
    try {
      const updated = await updateTicket(ticket.id, {
        version: ticket.version,
        category: predictedCategory,
      });
      setTicket(updated);
      setCategorySuggestion(null);
      setEditCategory(updated.category);
      setConflictMessage(null);
      setActionSuccess(`Ticket category updated to ${updated.category}.`);
    } catch (error) {
      handleMutationError(error, 'Failed to apply AI suggested category.', setCategoryAiError);
    } finally {
      setApplyingAiCategory(false);
    }
  }

  async function handleConfirmCurrentCategory() {
    if (!ticket || isCustomer) return;
    setErrorState(null);
    setCategoryAiError(null);
    setActionSuccess(null);

    setConfirmingCategory(true);
    try {
      const updated = await updateTicket(ticket.id, {
        version: ticket.version,
        category: ticket.category,
      });
      setTicket(updated);
      setCategorySuggestion(null);
      setEditCategory(updated.category);
      setConflictMessage(null);
      setActionSuccess(`Confirmed current category (${updated.category}) as reviewed.`);
    } catch (error) {
      handleMutationError(error, 'Failed to confirm ticket category.', setCategoryAiError);
    } finally {
      setConfirmingCategory(false);
    }
  }

  async function handleRefreshAiCategory() {
    if (!ticket || isCustomer) return;
    setErrorState(null);
    setCategoryAiError(null);
    setActionSuccess(null);

    setRefreshingCategoryAi(true);
    try {
      const refreshed = await refreshAiCategorySuggestion(ticket.id, {
        version: ticket.version,
      });
      setCategorySuggestion(refreshed);
      setTicket((prev) =>
        prev
          ? {
              ...prev,
              version: refreshed.version,
              ai_predicted_category: refreshed.predicted_category,
              ai_category_confidence: refreshed.confidence,
              ai_classification_source: refreshed.source,
              ai_category_reviewed: refreshed.ai_category_reviewed,
              ai_category_overridden: refreshed.ai_category_overridden,
            }
          : prev,
      );
      setConflictMessage(null);
      setActionSuccess('AI category suggestion refreshed.');
    } catch (error) {
      handleMutationError(error, 'Failed to refresh AI category suggestion.', setCategoryAiError);
    } finally {
      setRefreshingCategoryAi(false);
    }
  }

  async function handleApplyAiPriority(predictedPriority) {
    if (!ticket || isCustomer || !predictedPriority) return;
    setErrorState(null);
    setPriorityAiError(null);
    setActionSuccess(null);

    setApplyingAiPriority(true);
    try {
      const updated = await updateTicket(ticket.id, {
        version: ticket.version,
        priority: predictedPriority,
      });
      setTicket(updated);
      setPrioritySuggestion(null);
      setEditPriority(updated.priority);
      setConflictMessage(null);
      setActionSuccess(`Ticket priority updated to ${updated.priority} and SLA targets recalculated.`);
    } catch (error) {
      handleMutationError(error, 'Failed to apply AI suggested priority.', setPriorityAiError);
    } finally {
      setApplyingAiPriority(false);
    }
  }

  async function handleConfirmCurrentPriority() {
    if (!ticket || isCustomer) return;
    setErrorState(null);
    setPriorityAiError(null);
    setActionSuccess(null);

    setConfirmingPriority(true);
    try {
      const updated = await updateTicket(ticket.id, {
        version: ticket.version,
        priority: ticket.priority,
      });
      setTicket(updated);
      setPrioritySuggestion(null);
      setEditPriority(updated.priority);
      setConflictMessage(null);
      setActionSuccess(`Confirmed current priority (${updated.priority}) as reviewed.`);
    } catch (error) {
      handleMutationError(error, 'Failed to confirm ticket priority.', setPriorityAiError);
    } finally {
      setConfirmingPriority(false);
    }
  }

  async function handleRefreshAiPriority() {
    if (!ticket || isCustomer) return;
    setErrorState(null);
    setPriorityAiError(null);
    setActionSuccess(null);

    setRefreshingPriorityAi(true);
    try {
      const refreshed = await refreshAiPrioritySuggestion(ticket.id, {
        version: ticket.version,
      });
      setPrioritySuggestion(refreshed);
      setTicket((prev) =>
        prev
          ? {
              ...prev,
              version: refreshed.version,
              ai_predicted_priority: refreshed.predicted_priority,
              ai_priority_confidence: refreshed.confidence,
              ai_priority_classification_source: refreshed.source,
              ai_priority_reviewed: refreshed.ai_priority_reviewed,
              ai_priority_overridden: refreshed.ai_priority_overridden,
            }
          : prev,
      );
      setConflictMessage(null);
      setActionSuccess('AI priority suggestion refreshed.');
    } catch (error) {
      handleMutationError(error, 'Failed to refresh AI priority suggestion.', setPriorityAiError);
    } finally {
      setRefreshingPriorityAi(false);
    }
  }

  async function handleReviewSentiment({ sentiment_label, is_urgent_or_angry }) {
    if (!ticket || isCustomer) return;
    setErrorState(null);
    setSentimentAiError(null);
    setActionSuccess(null);

    setReviewingSentiment(true);
    try {
      const reviewed = await reviewAiSentiment(ticket.id, {
        version: ticket.version,
        sentiment_label,
        is_urgent_or_angry,
      });
      setSentimentState(reviewed);
      setTicket((prev) =>
        prev
          ? {
              ...prev,
              version: reviewed.version,
              ai_sentiment_label: reviewed.sentiment_label,
              ai_sentiment_score: reviewed.sentiment_score,
              is_urgent_or_angry: reviewed.is_urgent_or_angry,
              ai_sentiment_reviewed: reviewed.ai_sentiment_reviewed,
              ai_sentiment_overridden: reviewed.ai_sentiment_overridden,
            }
          : prev,
      );
      setConflictMessage(null);
      setActionSuccess('Customer sentiment review saved.');
    } catch (error) {
      handleMutationError(error, 'Failed to save sentiment review.', setSentimentAiError);
    } finally {
      setReviewingSentiment(false);
    }
  }

  async function handleRefreshSentiment() {
    if (!ticket || isCustomer || ticket.ai_sentiment_reviewed) return;
    setErrorState(null);
    setSentimentAiError(null);
    setActionSuccess(null);

    setRefreshingSentimentAi(true);
    try {
      const refreshed = await refreshAiSentiment(ticket.id, {
        version: ticket.version,
      });
      setSentimentState(refreshed);
      setTicket((prev) =>
        prev
          ? {
              ...prev,
              version: refreshed.version,
              ai_sentiment_label: refreshed.sentiment_label,
              ai_sentiment_score: refreshed.sentiment_score,
              is_urgent_or_angry: refreshed.is_urgent_or_angry,
              ai_sentiment_reviewed: refreshed.ai_sentiment_reviewed,
              ai_sentiment_overridden: refreshed.ai_sentiment_overridden,
            }
          : prev,
      );
      setConflictMessage(null);
      setActionSuccess('Customer sentiment analysis refreshed.');
    } catch (error) {
      handleMutationError(error, 'Failed to refresh sentiment analysis.', setSentimentAiError);
    } finally {
      setRefreshingSentimentAi(false);
    }
  }

  async function handleGenerateReplySuggestion() {
    if (!ticket || isCustomer) return;
    setReplyAiError(null);
    setLoadingReplyAi(true);
    try {
      const draft = await getAiReplySuggestion(ticket.id);
      setReplySuggestion(draft);
    } catch (error) {
      setReplyAiError(
        extractApiError(error, 'Unable to generate AI reply draft suggestion.'),
      );
    } finally {
      setLoadingReplyAi(false);
    }
  }

  async function handleRegenerateReplySuggestion({ include_latest_customer_comment = true } = {}) {
    if (!ticket || isCustomer) return;
    setReplyAiError(null);
    setLoadingReplyAi(true);
    try {
      const draft = await regenerateAiReplySuggestion(ticket.id, {
        include_latest_customer_comment,
      });
      setReplySuggestion(draft);
    } catch (error) {
      setReplyAiError(
        extractApiError(error, 'Unable to regenerate AI reply draft suggestion.'),
      );
    } finally {
      setLoadingReplyAi(false);
    }
  }

  function handleInsertReplyDraft(draftText, { mode = 'replace' } = {}) {
    if (isCustomer || !draftText) return;
    setCommentDraftBody((prev) => {
      if (mode === 'append' && prev.trim()) {
        return `${prev.trimEnd()}\n\n${draftText}`;
      }
      return draftText;
    });
    setCommentDraftIsInternal(false);
    setTimeout(() => {
      commentTextareaRef.current?.focus();
    }, 0);
  }

  if (loading) {
    return <LoadingSpinner label="Loading ticket..." />;
  }

  if (!ticket) {
    return (
      <div className="space-y-4">
        <ErrorBanner
          code={errorState?.code}
          message={errorState?.message || 'Ticket could not be loaded.'}
        />
        <Link
          to="/tickets"
          className="inline-flex rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
        >
          Back to tickets
        </Link>
      </div>
    );
  }

  const allowedNextStatuses = getAllowedStaffNextStatuses(ticket.status);
  const canEditStaffFields = !isCustomer && ticket.status !== 'Closed';
  const canAssignTicket =
    isLeadOrAdmin && ticket.status !== 'Resolved' && ticket.status !== 'Closed';

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <Link
            to="/tickets"
            className="text-xs font-medium text-brand-600 hover:text-brand-700"
          >
            ← Back to tickets
          </Link>
          <h1 className="mt-1 text-xl font-semibold text-slate-900">
            Ticket #{ticket.id} · {ticket.title}
          </h1>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <StatusBadge status={ticket.status} />
            <PriorityBadge priority={ticket.priority} />
            <SlaTimerBadge ticket={ticket} isStaff={!isCustomer} />
            <span className="rounded-md bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">
              {ticket.category}
            </span>
            {!isCustomer && (
              <span className="rounded-md bg-slate-100 px-2 py-0.5 text-xs font-mono text-slate-600">
                v{ticket.version}
              </span>
            )}
          </div>
        </div>
      </div>

      <ConflictBanner
        visible={Boolean(conflictMessage)}
        message={conflictMessage}
        reloading={reloading}
        onReload={handleReloadLatest}
        onDismiss={() => setConflictMessage(null)}
      />

      {errorState && (
        <ErrorBanner
          code={errorState.code}
          message={errorState.message}
          onDismiss={() => setErrorState(null)}
        />
      )}

      {actionSuccess && (
        <div
          role="status"
          className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-sm text-emerald-800"
        >
          {actionSuccess}
        </div>
      )}

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        <div className="space-y-5 lg:col-span-2">
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
              Description
            </h2>
            <p className="mt-2 whitespace-pre-wrap text-sm text-slate-800">
              {ticket.description}
            </p>

            {ticket.status === 'Resolved' && (
              <form
                onSubmit={handleReopen}
                className="mt-5 rounded-lg border border-indigo-200 bg-indigo-50/50 p-4"
              >
                <p className="text-sm font-semibold text-slate-900">Reopen Resolved Ticket</p>
                <p className="mt-0.5 text-xs text-slate-600">
                  Resolved tickets can be reopened within 7 days of resolution.
                </p>
                <div className="mt-3 flex flex-col gap-2 sm:flex-row">
                  <input
                    type="text"
                    value={reopenReason}
                    onChange={(e) => setReopenReason(e.target.value)}
                    placeholder="Reason for reopening (optional)"
                    aria-label="Reason for reopening"
                    className="flex-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600"
                  />
                  <button
                    type="submit"
                    disabled={savingReopen}
                    className="rounded-lg bg-brand-600 px-4 py-1.5 text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
                  >
                    {savingReopen ? 'Reopening...' : 'Reopen Ticket'}
                  </button>
                </div>
              </form>
            )}
          </section>

          <CommentThread
            ticketId={ticket.id}
            ticketStatus={ticket.status}
            userRole={role}
            isCustomer={isCustomer}
            comments={comments}
            total={commentsTotal}
            loading={false}
            onCommentCreated={refreshConversationAndState}
            draftBody={commentDraftBody}
            onDraftBodyChange={setCommentDraftBody}
            draftIsInternal={commentDraftIsInternal}
            onDraftIsInternalChange={setCommentDraftIsInternal}
            textareaRef={commentTextareaRef}
          />

          <AttachmentPanel
            ticketId={ticket.id}
            ticketStatus={ticket.status}
            isCustomer={isCustomer}
            attachments={attachments}
            loading={false}
            onAttachmentUploaded={refreshConversationAndState}
          />
        </div>

        <aside className="space-y-5">
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
              Ticket Details
            </h2>
            <dl className="mt-3 space-y-2.5 text-sm">
              <div className="flex justify-between gap-2">
                <dt className="text-slate-500">Company</dt>
                <dd className="text-right font-medium text-slate-900">
                  {ticket.company?.name || `#${ticket.company_id}`}
                </dd>
              </div>
              <div className="flex justify-between gap-2">
                <dt className="text-slate-500">Contact</dt>
                <dd className="text-right font-medium text-slate-900">
                  {ticket.contact?.full_name || `#${ticket.contact_id}`}
                </dd>
              </div>
              {!isCustomer && ticket.contact?.email && (
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500">Contact Email</dt>
                  <dd className="truncate text-right text-slate-700">{ticket.contact.email}</dd>
                </div>
              )}
              <div className="flex justify-between gap-2">
                <dt className="text-slate-500">Assignee</dt>
                <dd className="text-right font-medium text-slate-900">
                  {ticket.assigned_to_user?.full_name || 'Unassigned'}
                </dd>
              </div>
              <div className="flex justify-between gap-2">
                <dt className="text-slate-500">First Response Due</dt>
                <dd className="text-right text-xs text-slate-700">
                  {formatTimestamp(ticket.first_response_due_at)}
                </dd>
              </div>
              <div className="flex justify-between gap-2">
                <dt className="text-slate-500">Resolution Due</dt>
                <dd className="text-right text-xs text-slate-700">
                  {formatTimestamp(ticket.resolution_due_at)}
                </dd>
              </div>
              {ticket.first_responded_at && (
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500">First Responded</dt>
                  <dd className="text-right text-xs text-slate-700">
                    {formatTimestamp(ticket.first_responded_at)}
                  </dd>
                </div>
              )}
              {ticket.resolved_at && (
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500">Resolved At</dt>
                  <dd className="text-right text-xs text-slate-700">
                    {formatTimestamp(ticket.resolved_at)}
                  </dd>
                </div>
              )}
              {ticket.closed_at && (
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500">Closed At</dt>
                  <dd className="text-right text-xs text-slate-700">
                    {formatTimestamp(ticket.closed_at)}
                  </dd>
                </div>
              )}
            </dl>
          </section>

          {!isCustomer && (
            <>
              <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
                  Workflow Status
                </h2>
                {allowedNextStatuses.length === 0 ? (
                  <p className="mt-2 text-xs text-slate-500">
                    {ticket.status === 'New'
                      ? 'Assign this ticket to move it to Open before transitioning statuses.'
                      : 'No direct staff status transitions available for Closed tickets.'}
                  </p>
                ) : (
                  <form onSubmit={handleStatusTransition} className="mt-3 space-y-3">
                    <div>
                      <label htmlFor="next-status" className="block text-xs font-medium text-slate-600">
                        Next status
                      </label>
                      <select
                        id="next-status"
                        value={nextStatus}
                        onChange={(e) => setNextStatus(e.target.value)}
                        className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900"
                      >
                        {allowedNextStatuses.map((st) => (
                          <option key={st} value={st}>
                            {st}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label htmlFor="status-note" className="block text-xs font-medium text-slate-600">
                        Transition note (optional)
                      </label>
                      <input
                        id="status-note"
                        type="text"
                        value={statusNote}
                        onChange={(e) => setStatusNote(e.target.value)}
                        placeholder="Optional status note"
                        className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                      />
                    </div>
                    <button
                      type="submit"
                      disabled={savingStatus}
                      className="w-full rounded-lg bg-slate-800 px-3 py-2 text-xs font-semibold text-white hover:bg-slate-900 disabled:opacity-60"
                    >
                      {savingStatus ? 'Updating...' : 'Update Status'}
                    </button>
                  </form>
                )}
              </section>

              {canAssignTicket && (
                <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                  <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
                    Manual Assignment
                  </h2>
                  <form onSubmit={handleAssign} className="mt-3 space-y-3">
                    {isAdmin && agents.length > 0 ? (
                      <div>
                        <label htmlFor="assign-agent-select" className="block text-xs font-medium text-slate-600">
                          Support Agent
                        </label>
                        <select
                          id="assign-agent-select"
                          value={assignToId}
                          onChange={(e) => setAssignToId(e.target.value)}
                          className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900"
                        >
                          <option value="">Select active Support Agent...</option>
                          {agents.map((agent) => (
                            <option key={agent.id} value={agent.id}>
                              {agent.full_name} (#{agent.id})
                            </option>
                          ))}
                        </select>
                      </div>
                    ) : (
                      <div>
                        <label htmlFor="assign-agent-id" className="block text-xs font-medium text-slate-600">
                          Support Agent User ID
                        </label>
                        <input
                          id="assign-agent-id"
                          type="number"
                          min="1"
                          step="1"
                          value={assignToId}
                          onChange={(e) => setAssignToId(e.target.value)}
                          placeholder="Enter active agent ID"
                          className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                        />
                      </div>
                    )}
                    <button
                      type="submit"
                      disabled={savingAssign}
                      className="w-full rounded-lg bg-brand-600 px-3 py-2 text-xs font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
                    >
                      {savingAssign ? 'Assigning...' : 'Assign Ticket'}
                    </button>
                  </form>
                </section>
              )}

              <AiCopilotCard
                ticket={ticket}
                isStaff={!isCustomer}
                categorySuggestion={
                  categorySuggestion &&
                  categorySuggestion.ticket_id === ticket.id &&
                  categorySuggestion.version === ticket.version
                    ? categorySuggestion
                    : null
                }
                loadingCategory={loadingCategoryAi}
                categoryError={categoryAiError}
                applyingCategory={applyingAiCategory}
                confirmingCategory={confirmingCategory}
                refreshingCategory={refreshingCategoryAi}
                onRetryCategory={() => fetchLiveCategorySuggestion(ticket.id)}
                onApplyCategory={handleApplyAiCategory}
                onConfirmCategory={handleConfirmCurrentCategory}
                onRefreshCategory={handleRefreshAiCategory}
                prioritySuggestion={
                  prioritySuggestion &&
                  prioritySuggestion.ticket_id === ticket.id &&
                  prioritySuggestion.version === ticket.version
                    ? prioritySuggestion
                    : null
                }
                loadingPriority={loadingPriorityAi}
                priorityError={priorityAiError}
                applyingPriority={applyingAiPriority}
                confirmingPriority={confirmingPriority}
                refreshingPriority={refreshingPriorityAi}
                onRetryPriority={() => fetchLivePrioritySuggestion(ticket.id)}
                onApplyPriority={handleApplyAiPriority}
                onConfirmPriority={handleConfirmCurrentPriority}
                onRefreshPriority={handleRefreshAiPriority}
                sentimentState={
                  sentimentState && sentimentState.ticket_id === ticket.id
                    ? sentimentState
                    : null
                }
                loadingSentiment={loadingSentimentAi}
                sentimentError={sentimentAiError}
                reviewingSentiment={reviewingSentiment}
                refreshingSentiment={refreshingSentimentAi}
                onExpandSentiment={() => {
                  if (!sentimentState && !loadingSentimentAi && 'ai_sentiment_label' in ticket) {
                    fetchLiveSentiment(ticket.id);
                  }
                }}
                onRetrySentiment={() => fetchLiveSentiment(ticket.id)}
                onReviewSentiment={handleReviewSentiment}
                onRefreshSentiment={handleRefreshSentiment}
                replySuggestion={replySuggestion}
                loadingReply={loadingReplyAi}
                replyError={replyAiError}
                hasComposerDraft={Boolean(commentDraftBody.trim())}
                onExpandReply={() => {
                  if (!replySuggestion && !loadingReplyAi) {
                    handleGenerateReplySuggestion();
                  }
                }}
                onGenerateReply={handleGenerateReplySuggestion}
                onRegenerateReply={handleRegenerateReplySuggestion}
                onInsertReplyDraft={handleInsertReplyDraft}
              />

              {canEditStaffFields && (
                <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                  <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
                    Edit Ticket Fields
                  </h2>
                  <form onSubmit={handleSaveEdits} className="mt-3 space-y-3">
                    <div>
                      <label htmlFor="edit-title" className="block text-xs font-medium text-slate-600">
                        Title
                      </label>
                      <input
                        id="edit-title"
                        type="text"
                        value={editTitle}
                        onChange={(e) => setEditTitle(e.target.value)}
                        className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                      />
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label htmlFor="edit-category" className="block text-xs font-medium text-slate-600">
                          Category
                        </label>
                        <select
                          id="edit-category"
                          value={editCategory}
                          onChange={(e) => setEditCategory(e.target.value)}
                          className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
                        >
                          {TICKET_CATEGORIES.map((cat) => (
                            <option key={cat} value={cat}>
                              {cat}
                            </option>
                          ))}
                        </select>
                      </div>
                      <div>
                        <label htmlFor="edit-priority" className="block text-xs font-medium text-slate-600">
                          Priority
                        </label>
                        <select
                          id="edit-priority"
                          value={editPriority}
                          onChange={(e) => setEditPriority(e.target.value)}
                          className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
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
                      <label htmlFor="edit-description" className="block text-xs font-medium text-slate-600">
                        Description
                      </label>
                      <textarea
                        id="edit-description"
                        rows={3}
                        value={editDescription}
                        onChange={(e) => setEditDescription(e.target.value)}
                        className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900"
                      />
                    </div>
                    <button
                      type="submit"
                      disabled={savingEdit}
                      className="w-full rounded-lg bg-brand-600 px-3 py-2 text-xs font-semibold text-white hover:bg-brand-700 disabled:opacity-60"
                    >
                      {savingEdit ? 'Saving...' : 'Save Changes'}
                    </button>
                  </form>
                </section>
              )}

              <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
                <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
                  Staff SLA & Escalation
                </h2>
                <dl className="mt-3 space-y-2 text-xs">
                  <div className="flex justify-between gap-2">
                    <dt className="text-slate-500">Waiting Paused (s)</dt>
                    <dd className="font-medium text-slate-800">{ticket.waiting_paused_seconds}</dd>
                  </div>
                  <div className="flex justify-between gap-2">
                    <dt className="text-slate-500">Resolved Paused (s)</dt>
                    <dd className="font-medium text-slate-800">{ticket.resolved_paused_seconds}</dd>
                  </div>
                  <div className="flex justify-between gap-2">
                    <dt className="text-slate-500">FR Breached</dt>
                    <dd className="text-right text-slate-800">
                      {formatTimestamp(ticket.first_response_breached_at)}
                    </dd>
                  </div>
                  <div className="flex justify-between gap-2">
                    <dt className="text-slate-500">Resolution Breached</dt>
                    <dd className="text-right text-slate-800">
                      {formatTimestamp(ticket.resolution_breached_at)}
                    </dd>
                  </div>
                  <div className="flex justify-between gap-2">
                    <dt className="text-slate-500">Escalated At</dt>
                    <dd className="text-right text-slate-800">
                      {formatTimestamp(ticket.escalated_at)}
                    </dd>
                  </div>
                  <div className="flex justify-between gap-2">
                    <dt className="text-slate-500">Urgent / Angry Flag</dt>
                    <dd className="font-medium text-slate-800">
                      {ticket.is_urgent_or_angry ? 'Yes' : 'No'}
                    </dd>
                  </div>
                </dl>
              </section>
            </>
          )}
        </aside>
      </div>
    </div>
  );
}
