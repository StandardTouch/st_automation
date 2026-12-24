import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';

vi.mock('../../src/api/feedbackApi', () => ({
  feedbackApi: { getAllFeedback: vi.fn(), updateFeedbackStatus: vi.fn() },
}));
const toast = { addToast: vi.fn() }; // stable, like the real provider
vi.mock('../../src/components/common/Toast', () => ({ useToast: () => toast }));

import { feedbackApi } from '../../src/api/feedbackApi';
import { AllFeedbackView } from '../../src/modules/feedback/AllFeedbackView';

const item = (o) => ({ name: 'F1', title: 'T', feedback: 'body', feedback_type: 'Management', rating: 4, status: 'Open', date: '2026-12-01', is_anonymous: 0, employee_name: 'Asha', ...o });
const reply = (items, extra = {}) => ({ message: { items, total: items.length, status_counts: { Open: items.length }, ...extra } });

describe('All Feedbacks', () => {
  beforeEach(() => { feedbackApi.getAllFeedback.mockReset(); feedbackApi.updateFeedbackStatus.mockReset(); });

  it('lists named and anonymous senders without leaking names', async () => {
    feedbackApi.getAllFeedback.mockResolvedValue(reply([item({}), item({ name: 'F2', is_anonymous: 1, employee_name: null, title: 'Secret' })]));
    render(<AllFeedbackView />);
    await waitFor(() => expect(screen.getByTestId('all-feedback-list')).toBeInTheDocument());
    expect(screen.getByText(/Asha/)).toBeInTheDocument();
    expect(screen.getAllByText('Anonymous').length).toBeGreaterThan(0);
  });

  it('shows the empty state', async () => {
    feedbackApi.getAllFeedback.mockResolvedValue(reply([]));
    render(<AllFeedbackView />);
    await waitFor(() => expect(screen.getByTestId('all-feedback-empty')).toBeInTheDocument());
  });

  it('changes status from the detail dialog and reloads', async () => {
    feedbackApi.getAllFeedback.mockResolvedValue(reply([item({})]));
    feedbackApi.updateFeedbackStatus.mockResolvedValue({});
    render(<AllFeedbackView />);
    await waitFor(() => screen.getByTestId('all-feedback-list'));
    fireEvent.click(screen.getByTestId('all-feedback-list').querySelector('button'));
    fireEvent.click(await screen.findByRole('button', { name: 'Resolved' }));
    await waitFor(() => expect(feedbackApi.updateFeedbackStatus).toHaveBeenCalledWith('F1', 'Resolved'));
    await waitFor(() => expect(feedbackApi.getAllFeedback.mock.calls.length).toBeGreaterThan(1));
  });
});
