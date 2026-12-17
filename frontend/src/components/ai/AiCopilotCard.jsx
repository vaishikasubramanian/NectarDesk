import { useEffect, useState } from 'react';
import { SENTIMENT_LABELS } from '../../constants/tickets';
import { ErrorBanner } from '../common/ErrorBanner';
import { LoadingSpinner } from '../common/LoadingSpinner';

const CLASSIFICATION_SOURCE_DISPLAY = {
  ml_model: {
    label: 'TF-IDF + Logistic Regression',
    tone: 'bg-indigo-50 text-indigo-700 ring-indigo-200',
  },
  ml: {
    label: 'TF-IDF + Logistic Regression',
    tone: 'bg-indigo-50 text-indigo-700 ring-indigo-200',
  },
  fallback_rules: {
    label: 'Keyword Fallback Rules',
    tone: 'bg-amber-50 text-amber-800 ring-amber-200',
  },
};

const REPLY_SOURCE_DISPLAY = {
  tfidf_similarity: {
    label: 'TF-IDF Historical Similarity',
    tone: 'bg-indigo-50 text-indigo-700 ring-indigo-200',
  },
  fallback_template: {
    label: 'Fallback Draft Template',
    tone: 'bg-amber-50 text-amber-800 ring-amber-200',
  },
};

const SENTIMENT_TONE = {
  Positive: 'bg-emerald-50 text-emerald-700 ring-emerald-200',
  Neutral: 'bg-slate-100 text-slate-700 ring-slate-200',
  Negative: 'bg-amber-50 text-amber-800 ring-amber-200',
  Angry: 'bg-rose-50 text-rose-700 ring-rose-200',
};

const REPLY_FALLBACK_REASONS = {
  no_resolved_history: 'No resolved same-company tickets with public staff replies yet.',
  below_similarity_threshold: 'No resolved company ticket met the similarity threshold.',
  unsafe_or_unusable_resolution: 'Matching reference redacted for privacy; showing template draft.',
  empty_vocabulary: 'Insufficient distinctive keywords; showing template draft.',
  ai_reply_disabled: 'Reply similarity suggestions are disabled by configuration.',
  similarity_error: 'Temporary similarity error; showing deterministic template draft.',
  service_error: 'Temporary suggestion service fallback.',
};

function formatConfidencePercent(confidence) {
  if (typeof confidence !== 'number' || !Number.isFinite(confidence)) {
    return null;
  }
  const clamped = Math.max(0, Math.min(1, confidence));
  return `${Math.round(clamped * 100)}%`;
}

function formatPolarityScore(score) {
  if (typeof score !== 'number' || !Number.isFinite(score)) {
    return null;
  }
  const clamped = Math.max(-1, Math.min(1, score));
  const prefix = clamped > 0 ? '+' : '';
  return `${prefix}${clamped.toFixed(2)}`;
}

function formatTimestamp(isoString) {
  if (!isoString) return null;
  const date = new Date(isoString);
  return Number.isNaN(date.getTime()) ? isoString : date.toLocaleDateString();
}

function getReviewBadge(reviewed, overridden, acceptedText = 'Accepted by Staff') {
  if (!reviewed) {
    return {
      label: 'Pending Staff Review',
      tone: 'bg-slate-100 text-slate-700 ring-slate-200',
    };
  }
  if (overridden) {
    return {
      label: 'Overridden by Staff',
      tone: 'bg-sky-50 text-sky-700 ring-sky-200',
    };
  }
  return {
    label: acceptedText,
    tone: 'bg-emerald-50 text-emerald-700 ring-emerald-200',
  };
}

function SectionToggle({ id, title, badge = null, isOpen, onToggle }) {
  return (
    <button
      type="button"
      aria-expanded={isOpen}
      aria-controls={id}
      onClick={onToggle}
      className="flex w-full items-center justify-between gap-2 rounded-lg px-2 py-2 text-left hover:bg-slate-50"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs font-semibold uppercase tracking-wide text-slate-700">
          {title}
        </span>
        {badge}
      </div>
      <span className="text-xs font-medium text-slate-400">{isOpen ? 'Hide' : 'Show'}</span>
    </button>
  );
}

function ClassificationBlock({
  label,
  suggestedValue,
  confirmedValue,
  confidence,
  source,
  persisted,
  reviewed,
  overridden,
  isLowConfidence,
  isClosed,
  loading,
  error,
  applying,
  confirming,
  refreshing,
  slaNote = null,
  onRetry,
  onApply,
  onConfirm,
  onRefresh,
}) {
  const confidencePercent = formatConfidencePercent(confidence);
  const sourceMeta = source ? CLASSIFICATION_SOURCE_DISPLAY[source] : null;
  const reviewBadge = getReviewBadge(reviewed, overridden);
  const busy = loading || applying || confirming || refreshing;
  const matchesConfirmed = Boolean(suggestedValue && suggestedValue === confirmedValue);
  const canApply = Boolean(suggestedValue && !matchesConfirmed && !isClosed && onApply);
  const canConfirm = Boolean(!reviewed && !isClosed && onConfirm);
  const canRefresh = Boolean(!isClosed && onRefresh);

  return (
    <div className="flex h-full flex-col justify-between gap-3 rounded-xl border border-slate-200/90 bg-slate-50/70 p-4">
      <div className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200/70 pb-2">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-800">{label}</h3>
          <span
            className={`inline-flex items-center rounded-md px-2 py-0.5 text-[11px] font-medium ring-1 ring-inset ${reviewBadge.tone}`}
          >
            {reviewBadge.label}
          </span>
        </div>

        {error && (
          <div className="space-y-1.5">
            <ErrorBanner code={error.code} message={error.message} />
            {onRetry && (
              <button
                type="button"
                disabled={busy}
                onClick={onRetry}
                className="nd-btn-compact"
              >
                Retry {label} AI lookup
              </button>
            )}
          </div>
        )}

        {loading ? (
          <div className="py-3">
            <LoadingSpinner label={`Checking AI ${label.toLowerCase()} suggestion...`} />
          </div>
        ) : (
          <>
            <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-xs">
              <div>
                <dt className="text-slate-500">Suggested {label}</dt>
                <dd className="mt-0.5 font-semibold text-slate-900">
                  {suggestedValue || 'Unavailable'}
                </dd>
              </div>
              <div>
                <dt className="text-slate-500">Confirmed {label}</dt>
                <dd className="mt-0.5 font-medium text-slate-800">{confirmedValue}</dd>
              </div>
              <div>
                <dt className="text-slate-500">Heuristic Confidence</dt>
                <dd className="mt-0.5 font-medium text-slate-800">
                  {confidencePercent ? `${confidencePercent} heuristic score` : 'Unavailable'}
                </dd>
              </div>
              <div>
                <dt className="text-slate-500">Source</dt>
                <dd className="mt-0.5">
                  {sourceMeta ? (
                    <span
                      className={`inline-flex items-center rounded-md px-2 py-0.5 text-[11px] font-medium ring-1 ring-inset ${sourceMeta.tone}`}
                    >
                      {sourceMeta.label}
                    </span>
                  ) : (
                    <span className="text-slate-500">Unavailable</span>
                  )}
                </dd>
              </div>
            </dl>

            {slaNote && <p className="text-[11px] text-slate-500">{slaNote}</p>}

            {!persisted && suggestedValue && (
              <p className="rounded-md bg-white px-2.5 py-1.5 text-[11px] text-slate-600 ring-1 ring-inset ring-slate-200">
                Live preview (not yet persisted on this ticket).
              </p>
            )}

            {isLowConfidence && suggestedValue && (
              <p
                role="status"
                className="rounded-md bg-amber-50 px-2.5 py-1.5 text-[11px] font-medium text-amber-800 ring-1 ring-inset ring-amber-200"
              >
                Low confidence — verify manually before applying.
              </p>
            )}
          </>
        )}
      </div>

      {!loading && !isClosed && (
        <div className="flex flex-col gap-1.5 border-t border-slate-200/70 pt-3">
          {canApply && (
            <button
              type="button"
              disabled={busy}
              onClick={() => onApply(suggestedValue)}
              className="w-full rounded-lg bg-brand-600 px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-brand-700 disabled:opacity-60"
            >
              {applying
                ? `Applying ${label.toLowerCase()}...`
                : `Apply Suggested ${label} (${suggestedValue})`}
            </button>
          )}
          <div className="flex flex-wrap gap-1.5">
            {canConfirm && (
              <button
                type="button"
                disabled={busy}
                onClick={onConfirm}
                className="flex-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition-colors hover:bg-slate-50 disabled:opacity-60"
              >
                {confirming
                  ? 'Confirming review...'
                  : `Confirm Current ${label} (${confirmedValue})`}
              </button>
            )}
            {canRefresh && (
              <button
                type="button"
                disabled={busy}
                onClick={onRefresh}
                className="flex-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-100 disabled:opacity-60"
              >
                {refreshing
                  ? `Refreshing ${label.toLowerCase()} AI...`
                  : `Refresh ${label} AI Suggestion`}
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

export function AiCopilotCard({
  ticket,
  isStaff = false,
  // Classification: Category
  categorySuggestion = null,
  loadingCategory = false,
  categoryError = null,
  applyingCategory = false,
  confirmingCategory = false,
  refreshingCategory = false,
  onRetryCategory = null,
  onApplyCategory = null,
  onConfirmCategory = null,
  onRefreshCategory = null,
  // Classification: Priority
  prioritySuggestion = null,
  loadingPriority = false,
  priorityError = null,
  applyingPriority = false,
  confirmingPriority = false,
  refreshingPriority = false,
  onRetryPriority = null,
  onApplyPriority = null,
  onConfirmPriority = null,
  onRefreshPriority = null,
  // Sentiment & Urgency
  sentimentState = null,
  loadingSentiment = false,
  sentimentError = null,
  reviewingSentiment = false,
  refreshingSentiment = false,
  onExpandSentiment = null,
  onRetrySentiment = null,
  onReviewSentiment = null,
  onRefreshSentiment = null,
  // Suggested Reply
  replySuggestion = null,
  loadingReply = false,
  replyError = null,
  hasComposerDraft = false,
  onExpandReply = null,
  onGenerateReply = null,
  onRegenerateReply = null,
  onInsertReplyDraft = null,
}) {
  const [openSections, setOpenSections] = useState({
    classification: true,
    sentiment: false,
    reply: false,
    info: false,
  });

  const sentimentLabel = sentimentState?.sentiment_label ?? ticket?.ai_sentiment_label ?? null;
  const sentimentScore = sentimentState?.sentiment_score ?? ticket?.ai_sentiment_score ?? null;
  const isUrgentOrAngry =
    typeof sentimentState?.is_urgent_or_angry === 'boolean'
      ? sentimentState.is_urgent_or_angry
      : Boolean(ticket?.is_urgent_or_angry);
  const sentimentReviewed =
    typeof sentimentState?.ai_sentiment_reviewed === 'boolean'
      ? sentimentState.ai_sentiment_reviewed
      : Boolean(ticket?.ai_sentiment_reviewed);
  const sentimentOverridden =
    typeof sentimentState?.ai_sentiment_overridden === 'boolean'
      ? sentimentState.ai_sentiment_overridden
      : Boolean(ticket?.ai_sentiment_overridden);

  const [reviewLabel, setReviewLabel] = useState(sentimentLabel || 'Neutral');
  const [reviewUrgent, setReviewUrgent] = useState(Boolean(isUrgentOrAngry));
  const [includeCustomerReply, setIncludeCustomerReply] = useState(true);
  const [draftNotice, setDraftNotice] = useState(null);

  useEffect(() => {
    setReviewLabel(sentimentLabel || 'Neutral');
    setReviewUrgent(Boolean(isUrgentOrAngry));
  }, [ticket?.id, ticket?.version, sentimentLabel, isUrgentOrAngry]);

  useEffect(() => {
    setDraftNotice(null);
  }, [ticket?.id]);

  if (!isStaff || !ticket) {
    return null;
  }

  const isClosed = ticket.status === 'Closed';

  function toggleSection(key) {
    setOpenSections((prev) => {
      const nextOpen = !prev[key];
      if (nextOpen && key === 'sentiment' && onExpandSentiment) {
        onExpandSentiment();
      }
      if (nextOpen && key === 'reply' && onExpandReply) {
        onExpandReply();
      }
      return { ...prev, [key]: nextOpen };
    });
  }

  // Category values
  const predictedCategory =
    categorySuggestion?.predicted_category ?? ticket.ai_predicted_category ?? null;
  const categoryConfidence =
    categorySuggestion?.confidence ?? ticket.ai_category_confidence ?? null;
  const categorySource =
    categorySuggestion?.source ?? ticket.ai_classification_source ?? null;
  const categoryPersisted =
    typeof categorySuggestion?.persisted === 'boolean'
      ? categorySuggestion.persisted
      : ticket.ai_predicted_category != null;
  const categoryReviewed =
    typeof categorySuggestion?.ai_category_reviewed === 'boolean'
      ? categorySuggestion.ai_category_reviewed
      : Boolean(ticket.ai_category_reviewed);
  const categoryOverridden =
    typeof categorySuggestion?.ai_category_overridden === 'boolean'
      ? categorySuggestion.ai_category_overridden
      : Boolean(ticket.ai_category_overridden);
  const categoryLowConf =
    typeof categorySuggestion?.is_low_confidence === 'boolean'
      ? categorySuggestion.is_low_confidence
      : predictedCategory === null ||
        categoryConfidence === null ||
        (categorySource === 'fallback_rules'
          ? categoryConfidence < 0.5
          : categoryConfidence < 0.35);

  // Priority values
  const predictedPriority =
    prioritySuggestion?.predicted_priority ?? ticket.ai_predicted_priority ?? null;
  const priorityConfidence =
    prioritySuggestion?.confidence ?? ticket.ai_priority_confidence ?? null;
  const prioritySource =
    prioritySuggestion?.source ?? ticket.ai_priority_classification_source ?? null;
  const priorityPersisted =
    typeof prioritySuggestion?.persisted === 'boolean'
      ? prioritySuggestion.persisted
      : ticket.ai_predicted_priority != null;
  const priorityReviewed =
    typeof prioritySuggestion?.ai_priority_reviewed === 'boolean'
      ? prioritySuggestion.ai_priority_reviewed
      : Boolean(ticket.ai_priority_reviewed);
  const priorityOverridden =
    typeof prioritySuggestion?.ai_priority_overridden === 'boolean'
      ? prioritySuggestion.ai_priority_overridden
      : Boolean(ticket.ai_priority_overridden);
  const priorityLowConf =
    typeof prioritySuggestion?.is_low_confidence === 'boolean'
      ? prioritySuggestion.is_low_confidence
      : predictedPriority === null ||
        priorityConfidence === null ||
        (prioritySource === 'fallback_rules'
          ? priorityConfidence < 0.5
          : priorityConfidence < 0.4);

  // Sentiment derived values
  const sentimentReviewBadge = getReviewBadge(
    sentimentReviewed,
    sentimentOverridden,
    'Reviewed by Staff',
  );
  const formattedPolarity = formatPolarityScore(sentimentScore);
  const sentimentLowConf =
    typeof sentimentState?.is_low_confidence === 'boolean'
      ? sentimentState.is_low_confidence
      : sentimentScore === null || Math.abs(sentimentScore) < 0.25;
  const sentimentPersisted =
    typeof sentimentState?.persisted === 'boolean'
      ? sentimentState.persisted
      : ticket.ai_sentiment_label != null || Boolean(ticket.ai_sentiment_reviewed);
  const sentimentBusy = loadingSentiment || reviewingSentiment || refreshingSentiment;

  // Reply suggestion derived values
  const replySourceMeta = replySuggestion?.source
    ? REPLY_SOURCE_DISPLAY[replySuggestion.source]
    : null;
  const replyReferences = Array.isArray(replySuggestion?.similar_tickets)
    ? replySuggestion.similar_tickets
    : [];

  function handleSentimentReviewSubmit(event) {
    event.preventDefault();
    if (!onReviewSentiment || isClosed) return;
    onReviewSentiment({
      sentiment_label: reviewLabel,
      is_urgent_or_angry: Boolean(reviewUrgent),
    });
  }

  function handleInsertDraft(mode) {
    if (!onInsertReplyDraft || !replySuggestion?.draft_body || isClosed) return;
    onInsertReplyDraft(replySuggestion.draft_body, { mode });
    setDraftNotice(
      mode === 'append'
        ? 'Draft appended to the reply composer below. Review and click Send Reply to post.'
        : 'Draft placed in the reply composer below. Review and click Send Reply to post.',
    );
  }

  return (
    <section
      aria-label="AI Copilot"
      className="overflow-hidden rounded-xl border border-slate-200/90 bg-white shadow-sm"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200/80 bg-gradient-to-r from-brand-50/70 via-white to-white px-5 py-4">
        <div className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-brand-600 text-xs font-bold text-white shadow-sm">
            AI
          </div>
          <div>
            <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-900">
              AI Copilot
            </h2>
            <p className="text-xs text-slate-500">
              Local assistive insights · staff review required before applying or sending
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {isUrgentOrAngry && (
            <span className="inline-flex items-center rounded-md bg-rose-50 px-2.5 py-1 text-xs font-semibold text-rose-700 ring-1 ring-inset ring-rose-200">
              Urgent / Angry
            </span>
          )}
          {sentimentLabel && (
            <span
              className={`inline-flex items-center rounded-md px-2.5 py-1 text-xs font-medium ring-1 ring-inset ${
                SENTIMENT_TONE[sentimentLabel] || SENTIMENT_TONE.Neutral
              }`}
            >
              {sentimentLabel}
            </span>
          )}
        </div>
      </div>

      <div className="divide-y divide-slate-200/80 px-5 py-2">
        {/* 1. Ticket Classification */}
        <div className="py-2.5">
          <SectionToggle
            id="copilot-classification-panel"
            title="Ticket Classification"
            badge={
              <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600">
                Category &amp; Priority
              </span>
            }
            isOpen={openSections.classification}
            onToggle={() => toggleSection('classification')}
          />

          {openSections.classification && (
            <div id="copilot-classification-panel" className="mt-3 space-y-3">
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                <ClassificationBlock
                  label="Category"
                  suggestedValue={predictedCategory}
                  confirmedValue={ticket.category}
                  confidence={categoryConfidence}
                  source={categorySource}
                  persisted={categoryPersisted}
                  reviewed={categoryReviewed}
                  overridden={categoryOverridden}
                  isLowConfidence={categoryLowConf}
                  isClosed={isClosed}
                  loading={loadingCategory}
                  error={categoryError}
                  applying={applyingCategory}
                  confirming={confirmingCategory}
                  refreshing={refreshingCategory}
                  onRetry={onRetryCategory}
                  onApply={onApplyCategory}
                  onConfirm={onConfirmCategory}
                  onRefresh={onRefreshCategory}
                />

                <ClassificationBlock
                  label="Priority"
                  suggestedValue={predictedPriority}
                  confirmedValue={ticket.priority}
                  confidence={priorityConfidence}
                  source={prioritySource}
                  persisted={priorityPersisted}
                  reviewed={priorityReviewed}
                  overridden={priorityOverridden}
                  isLowConfidence={priorityLowConf}
                  isClosed={isClosed}
                  loading={loadingPriority}
                  error={priorityError}
                  applying={applyingPriority}
                  confirming={confirmingPriority}
                  refreshing={refreshingPriority}
                  slaNote="Applying or changing priority recalculates SLA targets."
                  onRetry={onRetryPriority}
                  onApply={onApplyPriority}
                  onConfirm={onConfirmPriority}
                  onRefresh={onRefreshPriority}
                />
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-500">
                <p>
                  Heuristic confidence score only — not a calibrated probability or accuracy guarantee.
                </p>
                {isClosed && (
                  <p className="font-medium text-slate-600">
                    Closed tickets cannot be modified or re-classified.
                  </p>
                )}
              </div>
            </div>
          )}
        </div>

        {/* 2. Customer Sentiment & Urgency */}
        <div className="py-2.5">
          <SectionToggle
            id="copilot-sentiment-panel"
            title="Customer Sentiment"
            badge={
              <span
                className={`inline-flex items-center rounded px-2 py-0.5 text-[11px] font-medium ring-1 ring-inset ${sentimentReviewBadge.tone}`}
              >
                {sentimentReviewed ? 'Reviewed' : 'Unreviewed'}
              </span>
            }
            isOpen={openSections.sentiment}
            onToggle={() => toggleSection('sentiment')}
          />

          {openSections.sentiment && (
            <div id="copilot-sentiment-panel" className="mt-3 space-y-3 px-1">
              {sentimentError && (
                <div className="space-y-1.5">
                  <ErrorBanner code={sentimentError.code} message={sentimentError.message} />
                  {onRetrySentiment && (
                    <button
                      type="button"
                      disabled={sentimentBusy}
                      onClick={onRetrySentiment}
                      className="nd-btn-compact"
                    >
                      Retry Sentiment lookup
                    </button>
                  )}
                </div>
              )}

              {loadingSentiment ? (
                <div className="py-3">
                  <LoadingSpinner label="Evaluating customer sentiment..." />
                </div>
              ) : (
                <div className="grid grid-cols-1 gap-4 md:grid-cols-12">
                  <div className="space-y-3 rounded-xl border border-slate-200/90 bg-slate-50/70 p-4 md:col-span-6">
                    <dl className="grid grid-cols-2 gap-x-4 gap-y-2.5 text-xs">
                      <div>
                        <dt className="text-slate-500">Sentiment Label</dt>
                        <dd className="mt-0.5 font-semibold text-slate-900">
                          {sentimentLabel || 'Unavailable'}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-slate-500">Heuristic Polarity</dt>
                        <dd className="mt-0.5 font-medium text-slate-800">
                          {formattedPolarity ? `${formattedPolarity} heuristic score` : 'Unavailable'}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-slate-500">Urgency Flag</dt>
                        <dd className="mt-0.5 font-medium text-slate-800">
                          {isUrgentOrAngry ? 'Urgent / Angry' : 'Normal'}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-slate-500">Review State</dt>
                        <dd className="mt-0.5">
                          <span
                            className={`inline-flex items-center rounded-md px-2 py-0.5 text-[11px] font-medium ring-1 ring-inset ${sentimentReviewBadge.tone}`}
                          >
                            {sentimentReviewBadge.label}
                          </span>
                        </dd>
                      </div>
                      {sentimentState?.analyzed_source && (
                        <div className="col-span-2">
                          <dt className="text-slate-500">Analyzed Input</dt>
                          <dd className="mt-0.5 text-slate-700">
                            {sentimentState.analyzed_source === 'customer_comment'
                              ? 'Latest Customer Reply'
                              : 'Ticket Title & Description'}
                          </dd>
                        </div>
                      )}
                    </dl>

                    {!sentimentPersisted && sentimentLabel && (
                      <p className="rounded-md bg-white px-2.5 py-1.5 text-[11px] text-slate-600 ring-1 ring-inset ring-slate-200">
                        Live preview (not yet persisted on this ticket).
                      </p>
                    )}

                    {sentimentLowConf && sentimentLabel && (
                      <p
                        role="status"
                        className="rounded-md bg-amber-50 px-2.5 py-1.5 text-[11px] font-medium text-amber-800 ring-1 ring-inset ring-amber-200"
                      >
                        Near-neutral or low-margin heuristic score — verify manually.
                      </p>
                    )}
                  </div>

                  <div className="rounded-xl border border-slate-200/90 bg-slate-50/70 p-4 md:col-span-6">
                    {isClosed ? (
                      <p className="text-xs text-slate-500">
                        Closed tickets cannot modify sentiment review state.
                      </p>
                    ) : (
                      <div className="space-y-3">
                        {onReviewSentiment && (
                          <form onSubmit={handleSentimentReviewSubmit} className="space-y-3">
                            <div>
                              <label
                                htmlFor="copilot-sentiment-select"
                                className="block text-xs font-medium text-slate-700"
                              >
                                Reviewed Sentiment
                              </label>
                              <select
                                id="copilot-sentiment-select"
                                value={reviewLabel}
                                disabled={sentimentBusy}
                                onChange={(e) => setReviewLabel(e.target.value)}
                                className="nd-input mt-1 py-1.5 text-xs"
                              >
                                {SENTIMENT_LABELS.map((opt) => (
                                  <option key={opt} value={opt}>
                                    {opt}
                                  </option>
                                ))}
                              </select>
                            </div>
                            <label className="inline-flex items-center gap-2 text-xs text-slate-700">
                              <input
                                type="checkbox"
                                checked={reviewUrgent}
                                disabled={sentimentBusy}
                                onChange={(e) => setReviewUrgent(e.target.checked)}
                                className="h-3.5 w-3.5 rounded border-slate-300 text-rose-600"
                              />
                              <span>Flag as Urgent / Angry</span>
                            </label>
                            <div className="flex flex-wrap gap-2">
                              <button
                                type="submit"
                                disabled={sentimentBusy}
                                className="flex-1 rounded-lg bg-brand-600 px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-brand-700 disabled:opacity-60"
                              >
                                {reviewingSentiment
                                  ? 'Saving sentiment review...'
                                  : sentimentReviewed
                                    ? 'Update Sentiment Review'
                                    : 'Save Sentiment Review'}
                              </button>
                            </div>
                          </form>
                        )}

                        {sentimentReviewed ? (
                          <p className="text-[11px] leading-relaxed text-slate-600">
                            Reviewed by staff — automatic customer-reply sentiment updates and AI
                            refresh are locked.
                          </p>
                        ) : (
                          onRefreshSentiment && (
                            <button
                              type="button"
                              disabled={sentimentBusy}
                              onClick={onRefreshSentiment}
                              className="w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-100 disabled:opacity-60"
                            >
                              {refreshingSentiment
                                ? 'Refreshing sentiment...'
                                : 'Refresh Sentiment Analysis'}
                            </button>
                          )
                        )}
                      </div>
                    )}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>

        {/* 3. Suggested Reply */}
        <div className="py-2.5">
          <SectionToggle
            id="copilot-reply-panel"
            title="Suggested Reply"
            badge={
              <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600">
                Draft Only
              </span>
            }
            isOpen={openSections.reply}
            onToggle={() => toggleSection('reply')}
          />

          {openSections.reply && (
            <div id="copilot-reply-panel" className="mt-3 space-y-3 px-1">
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200/80 bg-slate-50/70 px-3 py-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="inline-flex items-center rounded-md bg-white px-2 py-0.5 text-[11px] font-medium text-slate-700 ring-1 ring-inset ring-slate-200">
                    Editable Draft Only · Never Auto-Sent
                  </span>
                  {replySourceMeta && (
                    <span
                      className={`inline-flex items-center rounded-md px-2 py-0.5 text-[11px] font-medium ring-1 ring-inset ${replySourceMeta.tone}`}
                    >
                      {replySourceMeta.label}
                    </span>
                  )}
                </div>

                <label className="inline-flex items-center gap-2 text-xs text-slate-700">
                  <input
                    type="checkbox"
                    checked={includeCustomerReply}
                    disabled={loadingReply}
                    onChange={(e) => setIncludeCustomerReply(e.target.checked)}
                    className="h-3.5 w-3.5 rounded border-slate-300 text-brand-600"
                  />
                  <span>Include latest customer reply in matching</span>
                </label>
              </div>

              {replyError && (
                <div className="space-y-1.5">
                  <ErrorBanner code={replyError.code} message={replyError.message} />
                </div>
              )}

              {loadingReply ? (
                <div className="py-3">
                  <LoadingSpinner label="Generating draft reply suggestion..." />
                </div>
              ) : replySuggestion ? (
                <div className="space-y-3">
                  {replySuggestion.source === 'fallback_template' && (
                    <p className="rounded-md bg-amber-50 px-3 py-1.5 text-xs text-amber-800 ring-1 ring-inset ring-amber-200">
                      {REPLY_FALLBACK_REASONS[replySuggestion.fallback_reason] ||
                        'Showing deterministic draft template.'}
                    </p>
                  )}

                  <div
                    className={
                      replyReferences.length > 0
                        ? 'grid grid-cols-1 gap-4 lg:grid-cols-12'
                        : 'space-y-3'
                    }
                  >
                    <div
                      className={`rounded-xl border border-slate-200 bg-slate-50/80 p-3.5 ${
                        replyReferences.length > 0 ? 'lg:col-span-7' : ''
                      }`}
                    >
                      <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                        Draft Preview
                      </p>
                      <p className="mt-1.5 whitespace-pre-wrap text-xs leading-relaxed text-slate-800">
                        {replySuggestion.draft_body}
                      </p>
                    </div>

                    {replyReferences.length > 0 && (
                      <div className="space-y-2 lg:col-span-5">
                        <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                          Same-Company Resolved References ({replyReferences.length})
                        </p>
                        <ul className="space-y-2">
                          {replyReferences.map((ref) => (
                            <li
                              key={ref.ticket_id}
                              className="rounded-lg border border-slate-200 bg-white p-2.5 text-[11px]"
                            >
                              <div className="flex flex-wrap items-center justify-between gap-1 font-medium text-slate-800">
                                <span>
                                  #{ref.ticket_id} · {ref.title}
                                </span>
                                <span className="rounded bg-indigo-50 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-700">
                                  {Number(ref.similarity_score).toFixed(2)} heuristic similarity
                                </span>
                              </div>
                              <p className="mt-0.5 text-[10px] text-slate-500">
                                {ref.status}
                                {ref.resolved_at ? ` · Resolved ${formatTimestamp(ref.resolved_at)}` : ''}
                              </p>
                              <p className="mt-1 whitespace-pre-wrap text-slate-700">
                                {ref.resolution_reply_excerpt}
                              </p>
                            </li>
                          ))}
                        </ul>
                      </div>
                    )}
                  </div>

                  <div className="flex flex-wrap items-center gap-2 pt-1">
                    {!isClosed && onInsertReplyDraft && (
                      <>
                        {hasComposerDraft ? (
                          <>
                            <button
                              type="button"
                              onClick={() => handleInsertDraft('replace')}
                              className="rounded-lg bg-brand-600 px-3.5 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-brand-700"
                            >
                              Replace Composer Draft
                            </button>
                            <button
                              type="button"
                              onClick={() => handleInsertDraft('append')}
                              className="rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-semibold text-slate-700 transition-colors hover:bg-slate-50"
                            >
                              Append Draft to Composer
                            </button>
                          </>
                        ) : (
                          <button
                            type="button"
                            onClick={() => handleInsertDraft('replace')}
                            className="rounded-lg bg-brand-600 px-3.5 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-brand-700"
                          >
                            Insert into Reply Composer
                          </button>
                        )}
                      </>
                    )}

                    {onRegenerateReply && (
                      <button
                        type="button"
                        disabled={loadingReply}
                        onClick={() =>
                          onRegenerateReply({ include_latest_customer_comment: includeCustomerReply })
                        }
                        className="rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-50 disabled:opacity-60"
                      >
                        Regenerate Draft
                      </button>
                    )}
                  </div>

                  {draftNotice && (
                    <p
                      role="status"
                      className="rounded-md bg-emerald-50 px-3 py-1.5 text-xs font-medium text-emerald-800 ring-1 ring-inset ring-emerald-200"
                    >
                      {draftNotice}
                    </p>
                  )}
                </div>
              ) : (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-dashed border-slate-300 bg-slate-50/50 p-3">
                  <p className="text-xs text-slate-600">
                    Generate a local draft from sanitized same-company resolved tickets or a
                    category template.
                  </p>
                  {onGenerateReply && (
                    <button
                      type="button"
                      disabled={loadingReply}
                      onClick={onGenerateReply}
                      className="rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-50 disabled:opacity-60"
                    >
                      Generate Draft Reply
                    </button>
                  )}
                </div>
              )}
            </div>
          )}
        </div>

        {/* 4. AI Information */}
        <div className="py-2.5">
          <SectionToggle
            id="copilot-info-panel"
            title="AI Information"
            isOpen={openSections.info}
            onToggle={() => toggleSection('info')}
          />

          {openSections.info && (
            <div
              id="copilot-info-panel"
              className="mt-3 grid grid-cols-1 gap-3 px-1 text-[11px] leading-relaxed text-slate-600 md:grid-cols-3"
            >
              <div className="rounded-lg border border-slate-200/80 bg-slate-50/60 p-3">
                <strong className="block font-semibold text-slate-800">
                  Local Models &amp; Fallbacks
                </strong>
                <p className="mt-1">
                  Category, Priority, and Sentiment use local scikit-learn TF-IDF + Logistic
                  Regression classifiers with deterministic rule fallbacks. Zero external AI APIs
                  are called.
                </p>
              </div>
              <div className="rounded-lg border border-slate-200/80 bg-slate-50/60 p-3">
                <strong className="block font-semibold text-slate-800">
                  Uncalibrated Heuristic Scores
                </strong>
                <p className="mt-1">
                  Confidence percentages, sentiment polarity scores (-1.00 to +1.00), and TF-IDF
                  cosine similarities (0.00 to 1.00) are heuristic threshold values, not calibrated
                  accuracy probabilities.
                </p>
              </div>
              <div className="rounded-lg border border-slate-200/80 bg-slate-50/60 p-3">
                <strong className="block font-semibold text-slate-800">
                  Non-Overwrite &amp; Privacy
                </strong>
                <p className="mt-1">
                  Staff-reviewed category, priority, and sentiment are never overwritten
                  automatically. Suggested replies search only same-company Resolved/Closed public
                  staff replies after PII/secret redaction and are never sent automatically.
                </p>
              </div>
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
