import { createRef, useState } from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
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
} from '../api/ai';
import { apiClient } from '../api/client';
import * as ticketsApi from '../api/tickets';
import { CommentThread } from '../components/tickets/CommentThread';
import { USER_ROLES } from '../constants/roles';
import { SENTIMENT_LABELS } from '../constants/tickets';

vi.mock('../api/tickets', () => ({
  addTicketComment: vi.fn(),
}));

describe('Stage AI-2.5.A: AI API Wrappers & Controlled CommentThread Bridge', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('exports exact backend SENTIMENT_LABELS enum values', () => {
    expect(SENTIMENT_LABELS).toEqual(['Positive', 'Neutral', 'Negative', 'Angry']);
  });

  it('implements all 9 AI Copilot API operations with exact methods, paths, and payloads', async () => {
    const getSpy = vi.spyOn(apiClient, 'get').mockResolvedValue({ data: { ok: true } });
    const postSpy = vi.spyOn(apiClient, 'post').mockResolvedValue({ data: { ok: true } });
    const patchSpy = vi.spyOn(apiClient, 'patch').mockResolvedValue({ data: { ok: true } });

    // 1-2: Category GET & POST
    await getAiCategorySuggestion(12);
    expect(getSpy).toHaveBeenNthCalledWith(1, '/ai/tickets/12/categorize');

    await refreshAiCategorySuggestion(12, { version: 3 });
    expect(postSpy).toHaveBeenNthCalledWith(1, '/ai/tickets/12/categorize', { version: 3 });

    // 3-4: Priority GET & POST
    await getAiPrioritySuggestion(12);
    expect(getSpy).toHaveBeenNthCalledWith(2, '/ai/tickets/12/priority');

    await refreshAiPrioritySuggestion(12, { version: 3 });
    expect(postSpy).toHaveBeenNthCalledWith(2, '/ai/tickets/12/priority', { version: 3 });

    // 5-7: Sentiment GET, POST, and PATCH review
    await getAiSentiment(12);
    expect(getSpy).toHaveBeenNthCalledWith(3, '/ai/tickets/12/sentiment');

    await refreshAiSentiment(12, { version: 3 });
    expect(postSpy).toHaveBeenNthCalledWith(3, '/ai/tickets/12/sentiment', { version: 3 });

    await reviewAiSentiment(12, {
      version: 3,
      sentiment_label: 'Angry',
      is_urgent_or_angry: true,
    });
    expect(patchSpy).toHaveBeenNthCalledWith(1, '/ai/tickets/12/sentiment-review', {
      version: 3,
      sentiment_label: 'Angry',
      is_urgent_or_angry: true,
    });

    // Optional sentiment_label omission when only urgency flag is updated
    await reviewAiSentiment(12, { version: 4, is_urgent_or_angry: false });
    expect(patchSpy).toHaveBeenNthCalledWith(2, '/ai/tickets/12/sentiment-review', {
      version: 4,
      is_urgent_or_angry: false,
    });

    // 8-9: Reply suggestion GET & POST
    await getAiReplySuggestion(12);
    expect(getSpy).toHaveBeenNthCalledWith(4, '/ai/tickets/12/reply-suggestion');

    await regenerateAiReplySuggestion(12);
    expect(postSpy).toHaveBeenNthCalledWith(4, '/ai/tickets/12/reply-suggestion', {
      include_latest_customer_comment: true,
    });

    await regenerateAiReplySuggestion(12, { include_latest_customer_comment: false });
    expect(postSpy).toHaveBeenNthCalledWith(5, '/ai/tickets/12/reply-suggestion', {
      include_latest_customer_comment: false,
    });

    expect(getSpy).toHaveBeenCalledTimes(4);
    expect(postSpy).toHaveBeenCalledTimes(5);
    expect(patchSpy).toHaveBeenCalledTimes(2);
  });

  it('preserves backward-compatible uncontrolled behavior when draft props are omitted', async () => {
    ticketsApi.addTicketComment.mockResolvedValueOnce({ id: 501 });
    const onCommentCreated = vi.fn().mockResolvedValueOnce(undefined);
    const user = userEvent.setup();

    render(
      <CommentThread
        ticketId={201}
        ticketStatus="Open"
        userRole={USER_ROLES.SUPPORT_AGENT}
        isCustomer={false}
        comments={[]}
        total={0}
        loading={false}
        onCommentCreated={onCommentCreated}
      />,
    );

    const textarea = screen.getByLabelText(/Public Reply/i);
    await user.type(textarea, 'Internal check before customer reply.');
    await user.click(screen.getByLabelText(/Internal note/i));
    await user.click(screen.getByRole('button', { name: /Add Internal Note/i }));

    await waitFor(() => {
      expect(ticketsApi.addTicketComment).toHaveBeenCalledWith(
        201,
        { body: 'Internal check before customer reply.', is_internal: true },
        USER_ROLES.SUPPORT_AGENT,
      );
    });
    expect(onCommentCreated).toHaveBeenCalledTimes(1);
    expect(screen.getByLabelText(/Public Reply/i)).toHaveValue('');
    expect(screen.getByLabelText(/Internal note/i)).not.toBeChecked();
  });

  it('supports controlled draft insertion without auto-sending, focuses textareaRef, and preserves text on errors', async () => {
    const user = userEvent.setup();
    const textareaRef = createRef();

    function ControlledHost() {
      const [draftBody, setDraftBody] = useState('');
      const [draftIsInternal, setDraftIsInternal] = useState(true);

      function insertSuggestedDraft() {
        setDraftBody('Hello Jordan,\n\nPlease clear the SSO metadata cache.');
        setDraftIsInternal(false);
        textareaRef.current?.focus();
      }

      return (
        <div>
          <button type="button" onClick={insertSuggestedDraft}>
            Insert Suggested Draft
          </button>
          <CommentThread
            ticketId={201}
            ticketStatus="Open"
            userRole={USER_ROLES.TEAM_LEAD}
            isCustomer={false}
            comments={[]}
            total={0}
            loading={false}
            draftBody={draftBody}
            onDraftBodyChange={setDraftBody}
            draftIsInternal={draftIsInternal}
            onDraftIsInternalChange={setDraftIsInternal}
            textareaRef={textareaRef}
          />
        </div>
      );
    }

    render(<ControlledHost />);

    const textarea = screen.getByRole('textbox', { name: /Internal Note|Public Reply/i });
    const internalCheckbox = screen.getByRole('checkbox', { name: /Internal note/i });
    expect(internalCheckbox).toBeChecked();

    // Inserting draft updates composer + clears internal toggle + focuses textarea, WITHOUT posting!
    await user.click(screen.getByRole('button', { name: /Insert Suggested Draft/i }));
    expect(ticketsApi.addTicketComment).not.toHaveBeenCalled();
    expect(textarea).toHaveValue('Hello Jordan,\n\nPlease clear the SSO metadata cache.');
    expect(internalCheckbox).not.toBeChecked();
    expect(document.activeElement).toBe(textarea);

    // Staff edits draft before submitting; failed submit must preserve edited text
    await user.type(textarea, ' Thank you.');
    ticketsApi.addTicketComment.mockRejectedValueOnce({
      response: { status: 422, data: { error: { code: 'TICKET_CLOSED', message: 'Closed.' } } },
    });
    await user.click(screen.getByRole('button', { name: /Send Reply/i }));

    expect(await screen.findByText(/Closed\./i)).toBeInTheDocument();
    expect(textarea).toHaveValue(
      'Hello Jordan,\n\nPlease clear the SSO metadata cache. Thank you.',
    );

    // Explicit successful submit sends edited text and clears controlled draft
    ticketsApi.addTicketComment.mockResolvedValueOnce({ id: 777 });
    await user.click(screen.getByRole('button', { name: /Send Reply/i }));
    await waitFor(() => {
      expect(ticketsApi.addTicketComment).toHaveBeenLastCalledWith(
        201,
        {
          body: 'Hello Jordan,\n\nPlease clear the SSO metadata cache. Thank you.',
          is_internal: false,
        },
        USER_ROLES.TEAM_LEAD,
      );
    });
    expect(textarea).toHaveValue('');
  });
});
